"""Bound actual incoming bytes before multipart parsing, even without Content-Length."""
from tempfile import SpooledTemporaryFile

from starlette.responses import JSONResponse


class BodyLimit:
    def __init__(self, app, max_bytes):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] in {'GET', 'HEAD', 'OPTIONS'}:
            return await self.app(scope, receive, send)
        with SpooledTemporaryFile(max_size=1024*1024) as body:
            size = 0
            while True:
                message = await receive()
                if message['type'] == 'http.disconnect':
                    return
                block = message.get('body', b'')
                size += len(block)
                if size > self.max_bytes:
                    return await JSONResponse({'detail': '请求内容超过大小限制。'}, status_code=413)(scope, receive, send)
                body.write(block)
                if not message.get('more_body', False):
                    break
            body.seek(0)
            finished = False
            async def replay():
                nonlocal finished
                if finished:
                    return await receive()
                block = body.read(65536)
                finished = body.tell() == size
                return {'type': 'http.request', 'body': block, 'more_body': not finished}
            await self.app(scope, replay, send)
