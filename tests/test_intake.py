import hashlib
import io
import wave

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from tests.test_workflow import HEADERS, tone


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        yield c


def dataset(client):
    return client.post('/api/datasets', json={'name': 'Synthetic intake'}).json()['id']


def upload(client, ds, data=None, name='take.wav', **fields):
    return client.post(f'/api/datasets/{ds}/sources', data=fields,
                       files={'audio': (name, data if data is not None else tone(), 'application/octet-stream')})


def test_raw_source_is_preserved_and_never_automatically_approved(client):
    ds = dataset(client)
    r = upload(client, ds, name='../folder/take.wav')
    assert r.status_code == 200, r.text
    source = r.json()
    assert source['status'] == 'ready' and source['name'] == 'take.wav'
    assert source['sha256'] == hashlib.sha256(tone()).hexdigest()
    assert client.get(f"/api/sources/{source['id']}/audio?original=true").content == tone()
    assert client.get('/api/state').json()['clips'] == []
    assert client.get(f'/api/datasets/{ds}/sources').json()[0]['id'] == source['id']
    duplicate = upload(client, ds, name='another-name.wav')
    assert duplicate.status_code == 409
    assert len(client.get(f'/api/datasets/{ds}/sources').json()) == 1


def test_bad_conversion_preserves_original_and_can_retry(client, monkeypatch):
    from studio import intake
    ds = dataset(client)
    monkeypatch.setattr(intake, 'ffmpeg_binary', lambda: None)
    r = upload(client, ds, b'not-a-valid-m4a', name='sample.m4a')
    assert r.status_code == 200, r.text
    row = r.json()
    assert row['status'] == 'conversion_failed' and 'FFmpeg' in row['error']
    assert client.get(f"/api/sources/{row['id']}/audio?original=true").content == b'not-a-valid-m4a'
    assert client.post(f"/api/sources/{row['id']}/retry").json()['status'] == 'conversion_failed'
    assert upload(client, ds, name='unsafe.exe').status_code == 422


def test_long_recording_kept_and_context_range_becomes_candidate(client):
    ds = dataset(client)
    with wave.open(io.BytesIO(tone()), 'rb') as w:
        frames = w.readframes(w.getnframes())
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        w.writeframes(frames * 12)
    source = upload(client, ds, buf.getvalue()).json()
    assert source['seconds'] == 36
    path = f"/api/sources/{source['id']}/candidates"
    assert client.post(path, json={'start': 0, 'end': 36, 'text': '整篇不能直接作为片段。'}).status_code == 422
    r = client.post(path, json={'start': 1, 'end': 10, 'text': '按完整语句保留上下文。'})
    assert r.status_code == 200, r.text
    clip = r.json()
    assert clip['seconds'] == 9 and clip['status'] == 'review'
    assert clip['source_id'] == source['id'] and clip['source_group'] == source['sha256']
    assert clip['source_start'] == 1 and clip['source_end'] == 10
    assert client.post(path, json={'start': 1, 'end': 10, 'text': '重复区间'}).status_code == 409
    assert client.post(path, json={'start': 32, 'end': 40, 'text': '越界'}).status_code == 422


def test_mapping_is_not_filename_guess_and_cross_dataset_rejected(client):
    from tests.test_scripts import request
    plan = client.post('/api/script-plans/builtin', json=request()).json()
    seg = plan['segments'][0]
    ds = plan['request']['dataset_id']
    source = upload(client, ds, name=seg['title']+'.wav').json()
    assert source['plan_id'] is None
    mapping = {'plan_id': plan['id'], 'segment_id': seg['id']}
    assert client.patch('/api/sources/'+source['id']+'/mapping', json=mapping).status_code == 422
    client.patch(f"/api/script-plans/{plan['id']}/segments/{seg['id']}", json={
        'spoken_text': seg['spoken_text'], 'direction': seg['direction'], 'review_status': 'confirmed'})
    assert client.patch('/api/sources/'+source['id']+'/mapping', json=mapping).status_code == 200
    other = upload(client, dataset(client), tone(330)).json()
    assert client.patch('/api/sources/'+other['id']+'/mapping', json=mapping).status_code == 422


def test_pcm_fingerprint_detects_same_recording_with_different_container_metadata(client):
    import struct
    ds=dataset(client)
    first=upload(client,ds).json()
    raw=tone()
    altered=raw[:12]+b'JUNK'+struct.pack('<I',0)+raw[12:]
    altered=altered[:4]+struct.pack('<I',len(altered)-8)+altered[8:]
    second=upload(client,ds,altered,'with-metadata.wav').json()
    assert second['status']=='ready' and second['duplicate_of']==first['id']
    assert client.post('/api/sources/'+second['id']+'/candidates',json={'start':0,'end':3}).status_code==409
