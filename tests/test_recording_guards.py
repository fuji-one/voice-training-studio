from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from studio.body_limit import BodyLimit
from tests.test_audio_review import setup, ready_profile, candidate
from tests.test_intake import dataset
from tests.test_workflow import clip


def test_actual_byte_limit_applies_to_chunked_request_before_multipart_parser():
    app = FastAPI()
    app.add_middleware(BodyLimit, max_bytes=100)
    reached = []
    @app.post('/upload')
    async def receive(request: Request):
        reached.append(True)
        return {'size': len(await request.body())}
    with TestClient(app) as c:
        assert c.post('/upload', content=iter([b'a'*40, b'b'*61])).status_code == 413
        assert reached == []
        assert c.post('/upload', content=iter([b'a'*40, b'b'*60])).json() == {'size': 100}


def test_freeze_requires_pending_candidates_to_be_resolved_or_excluded(setup):
    c, _, _ = setup
    pending = candidate(c, '这段还没有核对，请不要计入训练。')
    ds = pending['dataset_id']
    clip(c, ds, 'Training transcript', 330, 'train-source', 'train')
    clip(c, ds, 'Validation transcript', 440, 'val-source', 'val')
    response = c.post('/api/datasets/'+ds+'/snapshots')
    assert response.status_code == 409 and '待核对' in response.text
    c.patch('/api/clips/'+pending['id'], json=dict(text=pending['text'], source_group=pending['source_group'],
        split='train', status='excluded'))
    assert c.post('/api/datasets/'+ds+'/snapshots').status_code == 200


def test_source_group_cannot_be_changed_to_bypass_source_isolation(setup):
    c, _, _ = setup
    row = candidate(c, '这是一段测试录音。')
    r = c.patch('/api/clips/'+row['id'], json=dict(text=row['text'], source_group='invented-new-source',
        split='val', status='review'))
    assert r.status_code == 409


def test_manually_changed_text_requires_new_check_before_freeze(setup):
    c, text, _ = setup
    ready_profile(c)
    row = candidate(c, text['text'])
    review = c.post('/api/clips/'+row['id']+'/check').json()
    assert c.post('/api/clips/'+row['id']+'/resolve', json={'decision':'keep_expected','review_id':review['id']}).status_code == 200
    c.patch('/api/clips/'+row['id'], json=dict(text='换了正文但没重新检查。', source_group=row['source_group'],
        split='train', status='review'))
    r = c.post('/api/clips/'+row['id']+'/resolve', json={'decision':'keep_expected','review_id':review['id']})
    assert r.status_code == 409
