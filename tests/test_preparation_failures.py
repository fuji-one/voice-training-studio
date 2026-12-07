import io
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from studio.audio_review import transcribe
from studio.intake import ffmpeg_binary
from studio.providers import ProviderError
from tests.test_courses import setup, wait_course
from tests.test_intake import dataset, upload
from tests.test_scripts import request
from tests.test_workflow import HEADERS, tone


@pytest.mark.parametrize('extension',['mp3','m4a','webm','flac'])
def test_ffmpeg_real_format_conversion_and_original_bytes(tmp_path,extension):
    binary = ffmpeg_binary()
    assert binary, 'The bundled FFmpeg dependency is required for format acceptance'
    raw = tmp_path/'synthetic.wav'; raw.write_bytes(tone())
    compressed = tmp_path/('synthetic.'+extension)
    subprocess.run([binary, '-nostdin', '-loglevel', 'error', '-i', str(raw), str(compressed)], check=True)
    with TestClient(create_app(tmp_path/'data')) as c:
        c.headers.update(HEADERS)
        ds = dataset(c)
        r = upload(c, ds, compressed.read_bytes(), 'phone-recording.'+extension)
        assert r.status_code == 200, r.text
        source = r.json()
        assert source['status'] == 'ready' and source['sample_rate'] == 16000
        assert source['seconds'] == pytest.approx(3, abs=.1)
        assert c.get('/api/sources/'+source['id']+'/audio?original=true').content == compressed.read_bytes()


def test_audio_transcription_actual_http_transport_both_protocols_and_failure():
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers['content-length']))
            calls.append((self.path, self.headers['content-type'], body))
            if self.path.startswith('/denied'):
                self.send_response(401); self.end_headers(); self.wfile.write(b'private upstream body'); return
            if self.path.endswith('/audio/transcriptions'):
                data = {'text': '测试录音', 'segments': [dict(start=0, end=2, text='测试录音'),
                    dict(start=float('nan'), end=3, text='bad')]}
            else:
                data = {'choices': [{'message': {'content': '测试录音'}}]}
            self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(data).encode())
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        profile = dict(base_url=base, model='mock', protocol='transcriptions', timeout=5)
        result = transcribe(profile, 'synthetic-key', tone())
        assert result['text'] == '测试录音' and len(result['segments']) == 1
        assert calls[0][1].startswith('multipart/form-data') and tone() in calls[0][2]
        result = transcribe({**profile, 'protocol': 'chat_audio'}, 'synthetic-key', tone())
        assert result['segments'] == []
        content = json.loads(calls[1][2])['messages'][0]['content']
        assert content[1]['type'] == 'input_audio' and content[1]['input_audio']['format'] == 'wav'
        with pytest.raises(ProviderError, match='认证失败'):
            transcribe({**profile, 'base_url': base+'/denied'}, 'synthetic-key', tone())
    finally:
        server.shutdown(); server.server_close(); thread.join()


def test_recovery_reconciles_successfully_saved_plan_if_progress_write_was_lost(setup):
    c, calls, fail = setup
    fail['batch'] = 2
    course = wait_course(c, c.post('/api/courses', json=request(), headers={'Idempotency-Key': 'recover-gap'}).json()['id'])
    assert course['generated_count'] == 12
    stored = c.app.state.store.get('courses', course['id'])
    stored.update(status='running', generated_count=0, plan_ids=[])
    c.app.state.store.put('courses', stored)
    with TestClient(create_app(c.app.state.store.root)) as restarted:
        assert restarted.get('/api/courses/'+course['id']).json()['status'] == 'interrupted'
    fail['batch'] = None
    c.post('/api/courses/'+course['id']+'/resume')
    result = wait_course(c, course['id'])
    assert result['generated_count'] == 60 and result['status'] == 'completed'
    assert calls.count(1) == 1


def test_course_export_distinguishes_partial_from_complete(setup):
    c, calls, fail = setup
    fail['batch'] = 2
    course = wait_course(c, c.post('/api/courses', json=request(), headers={'Idempotency-Key': 'export-course'}).json()['id'])
    text = c.get('/api/courses/'+course['id']+'/export').text
    assert '12/60' in text and 'failed' in text
    export = c.get('/api/courses/'+course['id']+'/export?format=json').json()
    assert len(export['plans']) == 1
    assert c.get('/api/courses/'+course['id']+'/export?format=exe').status_code == 422
