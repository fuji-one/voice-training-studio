from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
import base64
import asyncio
import hashlib
import io
import json
import os
import re
import secrets
import shlex
import socket
import sqlite3
import threading
import time
import uuid
import wave
import zipfile

import paramiko
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .metrics import parse_metrics, summarize
from . import __version__
from .script_api import register_scripts
from .courses import register_courses
from .intake import register_intake
from .audio_review import register_audio_review
from .mobile import register_mobile
from .body_limit import BodyLimit
from .workflow import register_workflow
from .training import register_training
from .auditions import register_auditions
from .model_data import register_model_data
from .devices import register_devices
from .workflow_lifecycle import require_active_dataset

LIMIT = 64*1024*1024
PACKAGE = Path(__file__).resolve().parent


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Name(Input):
    name: str = Field(min_length=1, max_length=100)


class ClipEdit(Input):
    text: str = Field(max_length=4000)
    split: Literal['train', 'val'] = 'train'
    status: Literal['review', 'approved', 'excluded'] = 'review'
    source_group: str = Field(min_length=1, max_length=200)


class RunInput(Name):
    total_steps: int = Field(default=0, ge=0, le=10000000)
    config: dict = Field(default_factory=dict)
    snapshot_id: str | None = None


class ComparisonInput(Name):
    text: str = Field(min_length=1, max_length=10000)
    seed: int = 42
    cfg: float = Field(default=2, gt=0, le=20)
    steps: int = Field(default=10, gt=0, le=200)


class Rating(Input):
    similarity: int = Field(ge=1, le=5)
    expression: int = Field(ge=1, le=5)
    clarity: int = Field(ge=1, le=5)
    note: str = Field(default='', max_length=2000)


class Selection(Input):
    variant_id: str


class Host(Input):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)


class Connection(Host):
    username: str = Field(default='root', min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1000, repr=False)
    fingerprint: str = Field(min_length=20, max_length=100)
    log_path: str = Field(min_length=1, max_length=1000)


def now():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(key):
    return 'SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')


def read_wave(data, training=False):
    try:
        with wave.open(io.BytesIO(data), 'rb') as w:
            info = dict(sample_rate=w.getframerate(), channels=w.getnchannels(),
                        sample_width=w.getsampwidth(), seconds=w.getnframes()/w.getframerate())
            if w.getcomptype() != 'NONE' or len(w.readframes(w.getnframes())) != w.getnframes()*w.getnchannels()*w.getsampwidth():
                raise ValueError()
    except (wave.Error, EOFError, ZeroDivisionError, ValueError):
        raise HTTPException(422, '需要完整的未压缩PCM WAV文件。')
    if not 0 < info['seconds'] <= 600:
        raise HTTPException(422, '录音长度需大于0秒且不超过10分钟。')
    if training and (info['sample_rate'], info['channels'], info['sample_width']) != (16000, 1, 2):
        raise HTTPException(422, '首版训练集仅支持16kHz、单声道、PCM16 WAV；请先转换格式。')
    return info


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root/'audio').mkdir(exist_ok=True)
        self.lock = threading.RLock()
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS objects(kind TEXT,id TEXT PRIMARY KEY,payload TEXT)')

    def db(self):
        return sqlite3.connect(self.root/'studio.sqlite3', timeout=15)

    def put(self, kind, row):
        with self.lock, self.db() as db:
            db.execute('INSERT INTO objects VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,payload=excluded.payload',
                       (kind, row['id'], json.dumps(row, ensure_ascii=False)))
        return row

    def new(self, kind, **values):
        return self.put(kind, dict(id=uuid.uuid4().hex, created_at=now(), **values))

    def all(self, kind):
        with self.lock, self.db() as db:
            rows=[json.loads(p) for p, in db.execute('SELECT payload FROM objects WHERE kind=? ORDER BY rowid', (kind,))]
        # Stable creation order also repairs reads of databases written by older REPLACE upserts.
        return sorted(rows,key=lambda row:row.get('created_at') if isinstance(row.get('created_at'),str) else '')

    def get(self, kind, ident):
        with self.lock, self.db() as db:
            row = db.execute('SELECT payload FROM objects WHERE kind=? AND id=?', (kind, ident)).fetchone()
        if row is None:
            raise HTTPException(404, '记录不存在。')
        return json.loads(row[0])

    def audio(self, row):
        p = (self.root/'audio'/row['file']).resolve()
        if not p.is_relative_to((self.root/'audio').resolve()) or not p.is_file():
            raise HTTPException(404, '音频文件不存在。')
        return p

    def save_audio(self, data):
        name = uuid.uuid4().hex+'.wav'
        (self.root/'audio'/name).write_bytes(data)
        return name


def create_app(data_dir=None):
    store = Store(data_dir or os.environ.get('VOICE_STUDIO_HOME', '.studio'))
    sessions = {}
    session_lock = threading.RLock()

    def disconnect(ident):
        with session_lock:
            entry = sessions.pop(ident, None)
        if entry:
            entry['client'].close()

    @asynccontextmanager
    async def lifespan(app):
        async def reap_idle():
            while True:
                await asyncio.sleep(15)
                for ident, entry in list(sessions.items()):
                    if time.monotonic()-entry['last_used'] > 900:
                        disconnect(ident)
                if hasattr(app.state,'reap_engine_hosts'):
                    await asyncio.to_thread(app.state.reap_engine_hosts)
        task = asyncio.create_task(reap_idle())
        try:
            yield
        finally:
            if hasattr(app.state, 'close_auto_checks'):
                await asyncio.to_thread(app.state.close_auto_checks)
            if hasattr(app.state, 'close_courses'):
                await asyncio.to_thread(app.state.close_courses)
            if hasattr(app.state, 'close_mobile'):
                await asyncio.to_thread(app.state.close_mobile)
            if hasattr(app.state, 'clear_audio_sessions'):
                app.state.clear_audio_sessions()
            if hasattr(app.state,'close_engine_hosts'):
                app.state.close_engine_hosts()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            for ident in list(sessions):
                disconnect(ident)
            if hasattr(app.state,'clear_provider_sessions'):
                app.state.clear_provider_sessions()

    app = FastAPI(title='Voice Training Studio', version=__version__, lifespan=lifespan)
    app.state.store = store
    app.add_middleware(BodyLimit,max_bytes=LIMIT+1024*1024)

    @app.middleware('http')
    async def local_boundary(request: Request, call_next):
        host = request.url.hostname
        if host not in {'127.0.0.1', 'localhost', 'testserver'}:
            return JSONResponse({'detail': '仅支持本机访问。'}, status_code=403)
        if request.method not in {'GET', 'HEAD', 'OPTIONS'} and request.headers.get('X-Studio-Request') != '1':
            return JSONResponse({'detail': '缺少本地客户端请求标记。'}, status_code=403)
        try:
            size = int(request.headers.get('content-length', '0') or 0)
        except ValueError:
            return JSONResponse({'detail': '无效请求长度。'}, status_code=400)
        if size > LIMIT+1024*1024:
            return JSONResponse({'detail': '文件不能超过64MB。'}, status_code=413)
        return await call_next(request)

    @app.get('/api/state')
    def state():
        result = {kind: store.all(kind) for kind in ['datasets', 'clips', 'snapshots', 'runs', 'comparisons', 'variants']}
        for run in result['runs']:
            run.pop('log_tail', None)
            entry = sessions.get(run['id'])
            if entry and time.monotonic()-entry['last_used'] > 900:
                disconnect(run['id']); entry = None
            run['connected'] = bool(entry)
        return result

    @app.post('/api/datasets')
    def dataset(value: Name):
        return store.new('datasets', name=value.name)

    @app.post('/api/datasets/{ident}/clips')
    async def upload_clip(ident: str, audio: UploadFile=File(...), text: str=Form(''), source_group: str=Form(''),
                          plan_id: str=Form(''), segment_id: str=Form('')):
        store.get('datasets', ident)
        require_active_dataset(store,ident)
        planned_text=None
        if plan_id or segment_id:
            plan=store.get('script_plans',plan_id)
            if plan['request'].get('dataset_id') and plan['request']['dataset_id']!=ident:
                raise HTTPException(422,'这段录音任务属于另一个声音数据集，请在对应数据集中导入。')
            segment=next((s for s in plan['segments'] if s['id']==segment_id),None)
            if segment is None or segment['review_status']!='confirmed':
                raise HTTPException(422,'请先确认对应录音稿的正文和读法，再关联录音。')
            planned_text=segment['spoken_text']
        data = await audio.read(LIMIT+1)
        if len(data) > LIMIT:
            raise HTTPException(413, '文件不能超过64MB。')
        info = read_wave(data, training=True)
        digest = hashlib.sha256(data).hexdigest()
        if any(c['dataset_id'] == ident and c['sha256'] == digest for c in store.all('clips')):
            raise HTTPException(409, '该录音已经导入，不能重复计入训练数据。')
        return store.new('clips', dataset_id=ident, file=store.save_audio(data),
            name=(audio.filename or 'audio.wav')[:200], text=text[:4000], source_group=source_group[:200] or digest,
            sha256=digest, split='train', status='review',plan_id=plan_id or None,segment_id=segment_id or None,
            planned_spoken_text=planned_text,planned_text_sha256=hashlib.sha256(planned_text.encode()).hexdigest() if planned_text else None, **info)

    @app.patch('/api/clips/{ident}')
    def edit_clip(ident: str, value: ClipEdit):
        row = store.get('clips', ident)
        app.state.validate_clip_approval(row, value)
        if value.status == 'approved' and (not value.text.strip() or not 3 <= row['seconds'] <= 30):
            raise HTTPException(422, '确认入集需要准确文本，且每段长度为3—30秒。长录音请先按完整语境切分。')
        row.update(value.model_dump())
        return store.put('clips', row)

    @app.post('/api/datasets/{ident}/snapshots')
    def snapshot(ident: str):
        store.get('datasets', ident)
        with store.lock:
            if any(c['dataset_id']==ident and c.get('source_id') and c['status']=='review' for c in store.all('clips')):
                raise HTTPException(409, '还有待核对的录音候选，请先确认或排除，再冻结训练版本。')
            clips = [c for c in store.all('clips') if c['dataset_id'] == ident and c['status'] == 'approved']
            if not clips or not all(any(c['split'] == split for c in clips) for split in ['train', 'val']):
                raise HTTPException(422, '需要已确认的训练样本和验证样本。')
            for key in ['source_group', 'sha256']:
                train = {c[key] for c in clips if c['split'] == 'train'}
                val = {c[key] for c in clips if c['split'] == 'val'}
                if train & val:
                    raise HTTPException(422, '训练/验证集存在相同来源录音，请按来源分组后重新划分。')
            for clip in clips:
                if clip.get('source_id') and app.state.recording_evidence(clip)[1] != clip.get('accepted_fingerprint'):
                    raise HTTPException(409, '部分稿件已修改，原录音核对失效，请重新核对后冻结。')
            rows = [{k: c[k] for k in ['id', 'file', 'text', 'split', 'source_group', 'sha256', 'seconds']} for c in clips]
            for frozen,clip in zip(rows,clips):
                frozen.update({k:clip.get(k) for k in ['plan_id','segment_id','planned_spoken_text','planned_text_sha256',
                    'source_id','source_start','source_end','accepted_review_id']})
                if clip.get('source_id'):frozen['original_source_sha256']=store.get('sources',clip['source_id'])['sha256']
            revision = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            previous=next((s for s in store.all('snapshots') if s['dataset_id']==ident and s['revision']==revision),None)
            if previous:return previous
            return store.new('snapshots', dataset_id=ident, rows=rows, revision=revision)

    app.state.snapshot_dataset=snapshot

    @app.get('/api/snapshots/{ident}/export')
    def export_snapshot(ident: str):
        frozen = store.get('snapshots', ident)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for split in ['train', 'val']:
                rows = []
                for c in frozen['rows']:
                    if c['split'] != split:
                        continue
                    p = store.audio(c)
                    if hashlib.sha256(p.read_bytes()).hexdigest() != c['sha256']:
                        raise HTTPException(409, '源音频发生变化，不能导出这个数据版本。')
                    rel = 'clips/'+c['file']
                    z.write(p, rel)
                    rows.append(json.dumps(dict(audio=rel, text=c['text'], duration=c['seconds']), ensure_ascii=False))
                z.writestr(split+'.jsonl', '\n'.join(rows)+'\n')
            z.writestr('revision.json', json.dumps(frozen, ensure_ascii=False, indent=2))
        return Response(buf.getvalue(), media_type='application/zip',
                        headers={'Content-Disposition': 'attachment; filename="dataset-'+ident+'.zip"'})

    @app.post('/api/runs')
    def run(value: RunInput):
        if value.snapshot_id:
            store.get('snapshots', value.snapshot_id)
        if re.search(r'password|secret|token|private.key', json.dumps(value.config), re.I):
            raise HTTPException(422, '训练配置中不能保存密码或访问凭据。')
        return store.new('runs', **value.model_dump(), metrics=[], summary=summarize([]), log_tail='', observation='no_log')

    def ingest(ident, text):
        row = store.get('runs', ident)
        points = {(p['series'], p['step']): p for p in row['metrics']}
        points.update({(p['series'], p['step']): p for p in parse_metrics(text)})
        row.update(metrics=sorted(points.values(), key=lambda p: (p['step'], p['series'])),
                   log_tail=text[-200000:], observation='log_observed', observed_at=now())
        row['summary'] = summarize(row['metrics'], row['total_steps'])
        return store.put('runs', row)

    @app.post('/api/runs/{ident}/logs')
    async def import_log(ident: str, log: UploadFile=File(...)):
        data = await log.read(2*1024*1024+1)
        if len(data) > 2*1024*1024:
            raise HTTPException(413, '日志导入上限2MB。')
        return ingest(ident, data.decode('utf-8-sig', errors='replace'))

    @app.get('/api/runs/{ident}')
    def run_detail(ident: str):
        return store.get('runs', ident)

    @app.post('/api/ssh/probe')
    def probe(value: Host):
        transport = None
        try:
            sock = socket.create_connection((value.host, value.port), timeout=10)
            transport = paramiko.Transport(sock)
            transport.start_client(timeout=10)
            key = transport.get_remote_server_key()
            return dict(fingerprint=fingerprint(key), key_type=key.get_name())
        except Exception:
            raise HTTPException(502, '无法读取主机指纹，请检查实例状态、地址和端口。')
        finally:
            if transport:
                transport.close()

    @app.post('/api/runs/{ident}/connect')
    def connect(ident: str, value: Connection):
        store.get('runs', ident)
        if not value.log_path.startswith('/') or any(ord(c) < 32 for c in value.log_path):
            raise HTTPException(422, '请输入Linux日志文件的绝对路径。')
        class Pinned(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client, hostname, key):
                if not secrets.compare_digest(fingerprint(key), value.fingerprint):
                    raise paramiko.SSHException('Host key mismatch')
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(Pinned())
        try:
            client.connect(value.host, port=value.port, username=value.username, password=value.password,
                           allow_agent=False, look_for_keys=False, timeout=12, auth_timeout=12, banner_timeout=12)
            client.get_transport().set_keepalive(30)
        except Exception:
            client.close()
            raise HTTPException(502, 'SSH连接失败，请核对主机指纹和登录信息。')
        disconnect(ident)
        with session_lock:
            sessions[ident] = dict(client=client, path=value.log_path, last_used=time.monotonic(), lock=threading.Lock())
        return dict(connected=True)

    @app.post('/api/runs/{ident}/refresh')
    def refresh(ident: str):
        store.get('runs', ident)
        entry = sessions.get(ident)
        if not entry:
            raise HTTPException(409, '当前没有SSH连接。')
        if time.monotonic()-entry['last_used'] > 900:
            disconnect(ident)
            raise HTTPException(409, '监控会话已超时，请重新连接。')
        try:
            with entry['lock']:
                entry['last_used'] = time.monotonic()
                _, stdout, stderr = entry['client'].exec_command('tail -c 200000 -- '+shlex.quote(entry['path']), timeout=12)
                text = stdout.read(200001).decode('utf-8', errors='replace')
                if stdout.channel.recv_exit_status() != 0:
                    raise ValueError('Cannot read log')
            return ingest(ident, text)
        except Exception:
            disconnect(ident)
            raise HTTPException(502, '日志读取失败，监控连接已断开；请核对日志路径。')

    @app.post('/api/runs/{ident}/disconnect')
    def stop_monitor(ident: str):
        disconnect(ident)
        return dict(connected=False, training_stopped=False, instance_powered_off=False)

    @app.post('/api/comparisons')
    def comparison(value: ComparisonInput):
        return store.new('comparisons', **value.model_dump(),
                         text_sha256=hashlib.sha256(value.text.encode()).hexdigest(), preferred_variant_id=None)

    @app.post('/api/comparisons/{ident}/variants')
    async def variant(ident: str, audio: UploadFile=File(...), label: str=Form(...), checkpoint: str=Form(''), run_id: str=Form('')):
        comp = store.get('comparisons', ident)
        if run_id:
            store.get('runs', run_id)
        existing = [v for v in store.all('variants') if v['comparison_id'] == ident]
        if len(existing) >= 12:
            raise HTTPException(422, '一次比较最多12个版本。')
        data = await audio.read(LIMIT+1)
        if len(data) > LIMIT:
            raise HTTPException(413, '文件不能超过64MB。')
        info = read_wave(data)
        return store.new('variants', comparison_id=ident, file=store.save_audio(data),
            label=label[:200], checkpoint=checkpoint[:100], run_id=run_id or None,
            blind_order=secrets.randbits(32), sha256=hashlib.sha256(data).hexdigest(),
            text_sha256=comp['text_sha256'], provenance='user_declared_same_text_and_settings',
            rating=None, **info)

    @app.patch('/api/variants/{ident}/rating')
    def rate(ident: str, value: Rating):
        row = store.get('variants', ident)
        row['rating'] = value.model_dump()
        return store.put('variants', row)

    @app.post('/api/comparisons/{ident}/select')
    def select(ident: str, value: Selection):
        comp, candidate = store.get('comparisons', ident), store.get('variants', value.variant_id)
        if candidate['comparison_id'] != ident:
            raise HTTPException(422, '选中的版本不属于本次比较。')
        comp['preferred_variant_id'] = candidate['id']
        return store.put('comparisons', comp)

    @app.get('/api/comparisons/{ident}/export')
    def export_comparison(ident: str):
        return dict(comparison=store.get('comparisons', ident),
                    variants=[v for v in store.all('variants') if v['comparison_id'] == ident])

    @app.get('/api/audio/{kind}/{ident}')
    def audio(kind: Literal['clips', 'variants'], ident: str):
        return FileResponse(store.audio(store.get(kind, ident)), media_type='audio/wav', headers={'Cache-Control': 'no-store'})

    register_scripts(app,store)
    register_courses(app,store)
    register_intake(app,store)
    register_audio_review(app,store)
    register_mobile(app,store)
    register_workflow(app,store)
    register_training(app,store)
    register_auditions(app,store)
    register_model_data(app,store)
    register_devices(app,store)
    app.mount('/', StaticFiles(directory=PACKAGE/'static', html=True), name='ui')
    return app


app = create_app()
