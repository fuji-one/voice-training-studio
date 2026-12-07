"""Short-lived upload-only LAN receiver, separate from the localhost admin app."""
import hashlib
import io
import ipaddress
import secrets
import socket
import threading
import time

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import Field
import qrcode
import qrcode.image.svg
import uvicorn
from starlette.concurrency import run_in_threadpool

from .intake import Input, MAX_BYTES
from .body_limit import BodyLimit


class PairRequest(Input):
    dataset_id: str
    advertised_host: str = Field(default='', max_length=100)


def local_addresses():
    addresses = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = ipaddress.ip_address(info[4][0])
            if addr.is_private and not addr.is_loopback and not addr.is_link_local:
                addresses.add(str(addr))
    except OSError:
        pass
    return sorted(addresses)


PHONE_HTML = '''<!doctype html><html lang="zh-CN"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>上传录音 · Voice Studio</title><style>body{max-width:600px;margin:35px auto;padding:20px;font:17px/1.7 system-ui;background:#101720;color:#e8eff6}button,input{font:inherit;margin:15px 0;padding:12px}button{background:#71e6bc;border:0;border-radius:8px}li{overflow-wrap:anywhere}</style>
<h1>上传手机录音</h1><p>选择已录好的文件。每个最多64MB；本次配对十五分钟后到期。请保持手机和电脑在同一Wi-Fi。</p>
<input id="files" type="file" multiple accept="audio/*,.m4a,.wav,.mp3"><button id="send">上传所选文件</button><ul id="progress" aria-live="polite"></ul>
<script>const token=location.hash.slice(1);history.replaceState(null,'',location.pathname);document.querySelector('#send').onclick=async()=>{const b=document.querySelector('#send');b.disabled=true;try{for(const file of document.querySelector('#files').files){const li=document.createElement('li');document.querySelector('#progress').append(li);li.textContent=file.name+'：正在上传';try{if(file.size>64*1024*1024)throw Error('超过64MB');const form=new FormData();form.set('audio',file);const r=await fetch('/upload',{method:'POST',headers:{Authorization:'Bearer '+token},body:form});const data=await r.json();if(!r.ok)throw Error(data.detail||'上传失败');li.textContent=file.name+'：已收到，回电脑继续核对';}catch(e){li.textContent=file.name+'：'+e.message;}}}finally{b.disabled=false;}};</script></html>'''


def register_mobile(app, store):
    pairings = {}; lock = threading.RLock(); stopped = threading.Event()

    def valid(entry):
        return not entry['revoked'] and entry['expires'] > time.time()

    def stop(entry):
        entry['revoked'] = True
        entry['server'].should_exit = True
        entry['thread'].join(timeout=3)
        entry['socket'].close()

    def close():
        stopped.set()
        for entry in list(pairings.values()):
            stop(entry)
    app.state.close_mobile = close

    def reap():
        while not stopped.wait(1):
            for entry in list(pairings.values()):
                if not valid(entry) and not entry['revoked']:
                    stop(entry)
    threading.Thread(target=reap, name='mobile-expiry', daemon=True).start()

    def public(entry):
        return dict(id=entry['id'], dataset_id=entry['dataset_id'], url=entry['url'],
                    expires_at=entry['expires'], received_count=entry['count'], active=valid(entry))

    @app.get('/api/mobile/addresses')
    def addresses():
        return dict(addresses=local_addresses())

    @app.post('/api/mobile/pairings')
    def create(value: PairRequest):
        store.get('datasets', value.dataset_id)
        hosts = local_addresses()
        host = value.advertised_host or (hosts[0] if hosts else '')
        try:
            addr = ipaddress.ip_address(host)
            if addr.version != 4 or not addr.is_private or addr.is_unspecified or addr.is_multicast:
                raise ValueError()
        except ValueError:
            raise HTTPException(422, '未找到可用局域网IPv4地址，请连接Wi-Fi或在高级设置填写本机局域网IP。')
        with lock:
            # Keep one active receiver. Never reuse the main admin server's listener.
            for previous in pairings.values():
                if valid(previous):
                    stop(previous)
            token = secrets.token_urlsafe(32)
            ident = secrets.token_hex(16)
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(('127.0.0.1' if addr.is_loopback else '0.0.0.0', 0))
            sock.listen(16)
            base = f'http://{host}:{sock.getsockname()[1]}'
            entry = dict(id=ident, dataset_id=value.dataset_id, token_hash=hashlib.sha256(token.encode()).digest(),
                url=base+'/#'+token, expires=time.time()+900, revoked=False, count=0, bytes=0, socket=sock)
            receiver = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
            receiver.add_middleware(BodyLimit,max_bytes=MAX_BYTES+1024*1024)

            @receiver.middleware('http')
            async def boundary(request: Request, call_next):
                headers = {'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store',
                           'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY'}
                if request.headers.get('origin') and request.headers['origin'] != base:
                    return JSONResponse({'detail': '上传来源不匹配。'}, status_code=403, headers=headers)
                if request.url.netloc != base.split('://')[1]:
                    return JSONResponse({'detail': '上传地址不匹配。'}, status_code=403, headers=headers)
                if request.method == 'POST':
                    supplied = request.headers.get('authorization', '').removeprefix('Bearer ')
                    if not valid(entry) or not secrets.compare_digest(hashlib.sha256(supplied.encode()).digest(), entry['token_hash']):
                        return JSONResponse({'detail': '二维码已失效或未授权，请在电脑重新配对。'}, status_code=401, headers=headers)
                    try:
                        length = int(request.headers.get('content-length', '0'))
                    except ValueError:
                        length = 0
                    if not 0 < length <= MAX_BYTES+1024*1024:
                        return JSONResponse({'detail': '文件为空或超过64MB。'}, status_code=413, headers=headers)
                response = await call_next(request)
                response.headers.update(headers)
                return response

            @receiver.get('/', response_class=HTMLResponse)
            def page():
                return PHONE_HTML

            @receiver.post('/upload')
            async def receive(audio: UploadFile = File(...)):
                data = await audio.read(MAX_BYTES+1)
                with lock:
                    if not valid(entry):
                        raise HTTPException(401, '配对已结束。')
                    if entry['count'] >= 50 or entry['bytes']+len(data) > 512*1024*1024 or len(data) > MAX_BYTES:
                        raise HTTPException(413, '本次配对上传已达限制，请回电脑检查。')
                    entry['count'] += 1; entry['bytes'] += len(data)
                row = await run_in_threadpool(app.state.intake.receive, value.dataset_id, data,
                                              audio.filename, '', '', 'phone')
                return dict(received=True, status=row['status'])

            config = uvicorn.Config(receiver, log_level='error', access_log=False, lifespan='off')
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, name='mobile-upload', daemon=True)
            entry.update(server=server, thread=thread)
            pairings[ident] = entry
            thread.start()
        for _ in range(100):
            if server.started:
                return public(entry)
            if not thread.is_alive():
                break
            time.sleep(.01)
        stop(entry)
        raise HTTPException(503, '手机接收服务启动失败，请检查网络设置后重试。')

    def current(ident):
        entry = pairings.get(ident)
        if not entry or not valid(entry):
            raise HTTPException(410, '手机配对已结束。')
        return entry

    @app.get('/api/mobile/pairings/{ident}')
    def status(ident: str):
        return public(current(ident))

    @app.get('/api/mobile/pairings/{ident}/qr')
    def qr(ident: str):
        entry = current(ident)
        img = qrcode.make(entry['url'], image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO(); img.save(buf)
        return Response(buf.getvalue(), media_type='image/svg+xml', headers={'Cache-Control': 'no-store'})

    @app.post('/api/mobile/pairings/{ident}/stop')
    def revoke(ident: str):
        entry = pairings.get(ident)
        if entry:
            stop(entry)
        return dict(active=False)
