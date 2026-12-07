import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from tests.test_workflow import HEADERS,tone


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        yield c


def test_start_specific_builtin_is_idempotent_and_english_is_explicit(client):
    library=client.get('/api/corpus').json()['segments']
    chinese=next(s for s in library if s['category']!='english')
    english=next(s for s in library if s['category']=='english')
    request={'builtin_id':chinese['builtin_id']}
    first=client.post('/api/script-plans/builtin/segment',json=request)
    assert first.status_code==200,first.text
    task=first.json()
    assert task['segment']['spoken_text']==chinese['spoken_text']
    assert task['dataset_id'] and task['plan_id'] and task['segment']['id']
    again=client.post('/api/script-plans/builtin/segment',json={**request,'dataset_id':task['dataset_id']}).json()
    assert again['plan_id']==task['plan_id'] and again['segment']['id']==task['segment']['id']
    assert len(client.get('/api/script-plans').json())==1
    assert client.post('/api/script-plans/builtin/segment',json={'builtin_id':english['builtin_id'],
        'dataset_id':task['dataset_id']}).status_code==422
    assert client.post('/api/script-plans/builtin/segment',json={'builtin_id':english['builtin_id'],
        'dataset_id':task['dataset_id'],'include_english':True}).status_code==200


def test_inline_upload_rejects_changed_text_and_keeps_task_provenance(client):
    segment=client.get('/api/corpus').json()['segments'][0]
    task=client.post('/api/script-plans/builtin/segment',json={'builtin_id':segment['builtin_id']}).json()
    seg=task['segment']
    path=f"/api/script-plans/{task['plan_id']}/segments/{seg['id']}"
    client.patch(path,json={'spoken_text':seg['spoken_text'],'direction':seg['direction'],'review_status':'confirmed'})
    body={'plan_id':task['plan_id'],'segment_id':seg['id'],'origin':'recorder','expected_text_sha256':seg['text_sha256']}
    client.patch(path,json={'spoken_text':'这是一段已经修改过的新正文，请不要匹配旧录音。','direction':seg['direction'],'review_status':'confirmed'})
    upload=f"/api/datasets/{task['dataset_id']}/sources"
    assert client.post(upload,data=body,files={'audio':('test.wav',tone())}).status_code==409
    assert client.get(f"/api/datasets/{task['dataset_id']}/sources").json()==[]
    restored=client.patch(path,json={'spoken_text':seg['spoken_text'],'direction':seg['direction'],'review_status':'confirmed'})
    assert restored.status_code==200
    result=client.post(upload,data=body,files={'audio':('test.wav',tone())})
    assert result.status_code==200,result.text
    source=result.json()
    assert source['plan_id']==task['plan_id'] and source['segment_id']==seg['id']
    assert source['recorded_text_sha256']==seg['text_sha256']
    assert source['status']=='ready' and client.get('/api/state').json()['clips']==[]
