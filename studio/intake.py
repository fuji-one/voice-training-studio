"""Original recording intake, lossless provenance and explicit context slicing."""
import array
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import wave
from .workflow_lifecycle import require_active_dataset

from fastapi import File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

MAX_BYTES = 64 * 1024 * 1024
MAX_SECONDS = 3600
EXTENSIONS = {'.wav', '.m4a', '.mp3', '.webm', '.ogg', '.mp4', '.flac'}


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Mapping(Input):
    plan_id: str = ''
    segment_id: str = ''


class Candidate(Input):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(default='', max_length=4000)
    plan_id: str = ''
    segment_id: str = ''


def ffmpeg_binary():
    configured = os.environ.get('VOICE_STUDIO_FFMPEG')
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which('ffmpeg')
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def pcm_info(path):
    try:
        with wave.open(str(path), 'rb') as w:
            size = w.getnframes() * w.getnchannels() * w.getsampwidth()
            if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype()) != (1, 2, 16000, 'NONE'):
                return None
            if not 0 < w.getnframes() / 16000 <= MAX_SECONDS or len(w.readframes(w.getnframes())) != size:
                return None
            return dict(sample_rate=16000, channels=1, sample_width=2, seconds=w.getnframes()/16000)
    except (wave.Error, EOFError, ValueError, OSError):
        return None


def quality(path):
    with wave.open(str(path), 'rb') as w:
        values = array.array('h', w.readframes(w.getnframes()))
    if sys.byteorder != 'little':
        values.byteswap()
    # Signal flags are review hints, never a claim that noise has been identified.
    warnings = []
    if not values or max(map(abs, values), default=0) < 100:
        warnings.append('录音音量很低或接近静音，请试听确认。')
    if values and sum(abs(v) >= 32760 for v in values)/len(values) > .001:
        warnings.append('检测到可能的削波，请试听是否失真。')
    return warnings


def register_intake(app, store):
    root = store.root/'sources'
    root.mkdir(exist_ok=True)
    mutation = threading.RLock()

    def path(row, original=False):
        target = (root/row['raw_file'] if original else root/(row.get('pcm_file') or 'missing')).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            raise HTTPException(404, '录音文件暂不可用。')
        return target

    def mapping(dataset_id, plan_id, segment_id):
        if not plan_id and not segment_id:
            return None
        if not plan_id or not segment_id:
            raise HTTPException(422, '请同时选择录音稿和对应段落。')
        plan = store.get('script_plans', plan_id)
        segment = next((s for s in plan['segments'] if s['id'] == segment_id), None)
        if plan['request'].get('dataset_id') != dataset_id or not segment or segment['review_status'] != 'confirmed':
            raise HTTPException(422, '只能关联当前数据集中已经确认正文的录音任务。')
        return segment

    def process(row):
        row.update(status='processing', error=None)
        store.put('sources', row)
        raw = path(row, True)
        output = root/(row['id']+'.wav')
        info = pcm_info(raw)
        try:
            if info:
                shutil.copyfile(raw, output)
            else:
                binary = ffmpeg_binary()
                if not binary:
                    raise ValueError('未找到FFmpeg，原件已保存。请安装依赖或配置VOICE_STUDIO_FFMPEG后重试。')
                tmp = root/(row['id']+'.partial.wav')
                try:
                    demuxer={'.m4a':'mov','.mp4':'mov','.mp3':'mp3','.webm':'matroska',
                             '.ogg':'ogg','.flac':'flac','.wav':'wav'}[raw.suffix.lower()]
                    subprocess.run([binary, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                        '-protocol_whitelist', 'file,pipe', '-f', demuxer, '-i', str(raw), '-vn', '-ac', '1', '-ar', '16000',
                        '-t', str(MAX_SECONDS+1), '-c:a', 'pcm_s16le', str(tmp)],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=120, check=True)
                    info = pcm_info(tmp)
                    if not info:
                        raise ValueError('音频为空、损坏或超过一小时；原件保留，请检查后重试。')
                    tmp.replace(output)
                finally:
                    tmp.unlink(missing_ok=True)
            with wave.open(str(output), 'rb') as w:
                digest = hashlib.sha256(w.readframes(w.getnframes())).hexdigest()
            duplicate = next((s for s in store.all('sources') if s['id'] != row['id'] and
                              s['dataset_id'] == row['dataset_id'] and s.get('pcm_sha256') == digest), None)
            row.update(status='ready', pcm_file=output.name, pcm_sha256=digest,
                       duplicate_of=duplicate['id'] if duplicate else None, **info)
        except (subprocess.SubprocessError, OSError, ValueError):
            row.update(status='conversion_failed', error='转换失败，原件已保存。请确认FFmpeg已安装，且音频完整、未超过一小时。')
        return store.put('sources', row)

    def receive(dataset_id, data, filename, plan_id='', segment_id='', origin='folder',expected_text_sha256=''):
        require_active_dataset(store,dataset_id)
        store.get('datasets', dataset_id)
        segment=mapping(dataset_id, plan_id, segment_id)
        if expected_text_sha256 and (not segment or segment['text_sha256']!=expected_text_sha256):
            raise HTTPException(409,'录音后正文已修改，请恢复录音时的正文或重新录制，再采用这段录音。')
        name = (filename or 'recording.wav').replace('\\', '/').split('/')[-1][:200]
        extension = Path(name).suffix.lower()
        if extension not in EXTENSIONS:
            raise HTTPException(422, '支持WAV、M4A、MP3、WebM、OGG、MP4和FLAC录音。')
        if not data or len(data) > MAX_BYTES:
            raise HTTPException(413, '录音不能为空，单个文件最多64MB。')
        digest = hashlib.sha256(data).hexdigest()
        with mutation:
            if any(s['dataset_id'] == dataset_id and s['sha256'] == digest for s in store.all('sources')):
                raise HTTPException(409, '该原始录音已收到；无需重复上传，可在录音箱继续处理。')
            # Server-chosen names only; no client relative path ever reaches disk operations.
            raw = hashlib.sha256(os.urandom(32)).hexdigest()+extension
            (root/raw).write_bytes(data)
            row = store.new('sources', dataset_id=dataset_id, name=name, raw_file=raw,
                sha256=digest, bytes=len(data), status='received', pcm_file=None, seconds=None,
                plan_id=plan_id or None, segment_id=segment_id or None, origin=origin, error=None,
                recorded_text_sha256=expected_text_sha256 or None)
            return process(row)

    app.state.intake = type('IntakeService', (), {'receive': staticmethod(receive), 'path': staticmethod(path),
                                                 'mapping': staticmethod(mapping)})()
    for row in store.all('sources'):
        if row['status'] in {'received', 'processing'}:
            row.update(status='conversion_failed', error='上次处理被中断，原文件已保留，请重试。')
            store.put('sources', row)

    @app.get('/api/datasets/{ident}/sources')
    def sources(ident: str):
        store.get('datasets', ident)
        return [s for s in store.all('sources') if s['dataset_id'] == ident]

    @app.post('/api/datasets/{ident}/sources')
    async def upload(ident: str, audio: UploadFile = File(...), plan_id: str = Form(''), segment_id: str = Form(''),
                     origin: str = Form('folder'),expected_text_sha256: str = Form('')):
        if origin not in {'folder', 'recorder'}:
            raise HTTPException(422, '无效录音入口。')
        data = await audio.read(MAX_BYTES+1)
        return await run_in_threadpool(receive, ident, data, audio.filename, plan_id, segment_id, origin,expected_text_sha256)

    @app.post('/api/sources/{ident}/retry')
    def retry(ident: str):
        with mutation:
            row = store.get('sources', ident)
            return row if row['status'] == 'ready' else process(row)

    @app.get('/api/sources/{ident}/audio')
    def audio(ident: str, original: bool = False):
        row = store.get('sources', ident)
        return FileResponse(path(row, original), filename=row['name'] if original else 'converted.wav',
                            headers={'Cache-Control': 'no-store'})

    @app.patch('/api/sources/{ident}/mapping')
    def associate(ident: str, value: Mapping):
        with mutation:
            row = store.get('sources', ident)
            segment = mapping(row['dataset_id'], value.plan_id, value.segment_id)
            changed = (row.get('plan_id') or '', row.get('segment_id') or '') != (value.plan_id, value.segment_id)
            row.update(plan_id=value.plan_id or None, segment_id=value.segment_id or None)
            store.put('sources', row)
            if changed:
                for clip in store.all('clips'):
                    if clip.get('source_id') != ident or clip.get('mapping_origin') == 'candidate':
                        continue
                    store.new('mapping_changes', clip_id=clip['id'], previous_plan_id=clip.get('plan_id'),
                              previous_segment_id=clip.get('segment_id'), previous_text=clip['text'])
                    clip.update(plan_id=row['plan_id'], segment_id=row['segment_id'], text='',
                        planned_spoken_text=segment['spoken_text'] if segment else None,
                        planned_text_sha256=segment['text_sha256'] if segment else None,
                        accepted_review_id=None, accepted_fingerprint=None,
                        status='excluded' if clip['status']=='excluded' else 'review',
                        split=segment.get('recording_role','train') if segment else 'train')
                    store.put('clips', clip)
            return row

    @app.post('/api/sources/{ident}/candidates')
    def candidate(ident: str, value: Candidate):
        with mutation:
            row = store.get('sources', ident)
            if row['status'] != 'ready' or row.get('duplicate_of'):
                raise HTTPException(409, '请先完成转换；重复内容请使用原素材。')
            if not 3 <= value.end-value.start <= 30 or value.end > row['seconds']+.00001:
                raise HTTPException(422, '请按完整语境选择3—30秒的有效范围，不得超出原录音。')
            explicit=bool(value.plan_id or value.segment_id)
            plan_id,segment_id=(value.plan_id,value.segment_id) if explicit else (row.get('plan_id'),row.get('segment_id'))
            segment = mapping(row['dataset_id'], plan_id, segment_id)
            frames_start, frames_end = round(value.start*16000), round(value.end*16000)
            if any(c.get('source_id') == ident and c.get('source_start_frame') == frames_start and
                   c.get('source_end_frame') == frames_end for c in store.all('clips')):
                raise HTTPException(409, '此区间已创建候选，请继续核对已有片段。')
            with wave.open(str(path(row)), 'rb') as w:
                w.setpos(frames_start)
                frames = w.readframes(frames_end-frames_start)
            buf = io.BytesIO()
            with wave.open(buf, 'wb') as w:
                w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                w.writeframes(frames)
            data = buf.getvalue()
            return store.new('clips', dataset_id=row['dataset_id'], source_id=ident,
                source_start=value.start, source_end=value.end, source_start_frame=frames_start, source_end_frame=frames_end,
                file=store.save_audio(data), name=row['name']+f' [{value.start:g}–{value.end:g}s]',
                text=value.text, source_group=row['sha256'], sha256=hashlib.sha256(data).hexdigest(),
                seconds=len(frames)/32000, sample_rate=16000, channels=1, sample_width=2,
                plan_id=plan_id or None, segment_id=segment_id or None, mapping_origin='candidate' if explicit else 'source',
                planned_spoken_text=segment['spoken_text'] if segment else None,
                planned_text_sha256=segment['text_sha256'] if segment else None,
                split=segment.get('recording_role', 'train') if segment else 'train', status='review')

    app.state.intake.candidate=candidate
