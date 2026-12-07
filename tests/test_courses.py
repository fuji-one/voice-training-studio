import json
import time

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from studio.corpus import builtin
from tests.test_scripts import add_profile, request
from tests.test_workflow import HEADERS


def wait_course(client, ident):
    for _ in range(200):
        row = client.get('/api/courses/'+ident).json()
        if row['status'] not in {'queued', 'running'}:
            return row
        time.sleep(.01)
    pytest.fail('course did not settle')


@pytest.fixture
def setup(tmp_path, monkeypatch):
    calls = []
    fail = {'batch': None}
    def chat(profile, key, messages, **kwargs):
        if kwargs.get('test'):
            return {'content': '{"status":"连接成功"}', 'latency_ms': 1, 'usage': {}}
        prompt = json.loads(messages[1]['content'])
        calls.append(prompt['batch_index'])
        if fail['batch'] == prompt['batch_index']:
            from studio.providers import ProviderError
            raise ProviderError('模拟超时')
        rows = []
        digits = '零一二三四五六七八九'
        for cat, count in prompt['category_allocation'].items():
            for index in range(count):
                row = dict(builtin([cat])[index % 4])
                row['spoken_text'] += '这次练习是第'+digits[prompt['batch_index']]+digits[index]+'项，我们先核对输入条件，再检查输出结果。'
                rows.append(row)
        return {'content': json.dumps({'segments': rows}, ensure_ascii=False), 'latency_ms': 1,
                'usage': {'total_tokens': 100}}
    monkeypatch.setattr('studio.providers.chat', chat)
    with TestClient(create_app(tmp_path)) as client:
        client.headers.update(HEADERS)
        p = add_profile(client, 'http://localhost/v1')
        assert client.post('/api/api-profiles/'+p['id']+'/test').status_code == 200
        yield client, calls, fail


def test_whole_course_runs_all_batches_and_is_idempotent(setup):
    client, calls, _ = setup
    body = request()
    headers = {'Idempotency-Key': 'whole-course-one'}
    first = client.post('/api/courses', json=body, headers=headers)
    assert first.status_code == 202, first.text
    course = wait_course(client, first.json()['id'])
    assert course['status'] == 'completed', course
    assert course['generated_count'] == course['target_count'] == 60
    assert len(course['plan_ids']) == 5
    assert len(calls) == 5 and len(set(calls)) == 5
    assert client.post('/api/courses', json=body, headers=headers).json()['id'] == course['id']
    assert len(calls) == 5
    changed = {**body, 'purpose': '另一个用途'}
    assert client.post('/api/courses', json=changed, headers=headers).status_code == 409
    plans = client.get('/api/script-plans').json()
    all_segments = [s for p in plans for s in p['segments']]
    assert sum(s['recording_role'] == 'val' for s in all_segments) == 6
    assert len({s['text_sha256'] for s in all_segments}) == 60
    exported=client.get('/api/courses/'+course['id']+'/export?format=txt').text
    assert '【读法提示，不读出】' in exported and 'háng' in exported


def test_editing_setup_cancels_future_batches_and_retains_inflight_old_plan(setup,monkeypatch):
    import threading
    from studio import providers
    c,calls,_=setup;original=providers.chat;started=threading.Event();release=threading.Event()
    def delayed(*args,**kwargs):
        if not kwargs.get('test'):
            started.set();assert release.wait(5)
        return original(*args,**kwargs)
    monkeypatch.setattr(providers,'chat',delayed)
    w=c.post('/api/workflows',json={'industry':'讲解员','purpose':'中文口播'},headers={'Idempotency-Key':'synthetic-inflight-edit'}).json()
    try:
        assert started.wait(2)
        changed=c.put('/api/workflows/'+w['id']+'/setup',json={'industry':'讲解员','purpose':'中文口播','model_id':'cosyvoice3','setup_revision':0})
        assert changed.status_code==200,changed.text
        assert changed.json()['dataset_id']!=w['dataset_id']
    finally:release.set()
    for _ in range(200):
        old=c.get('/api/courses/'+w['course_id']).json()
        if old['generated_count']:break
        time.sleep(.01)
    assert old['status']=='cancelled' and old['cancel_requested'] is True
    assert len(calls)==1 and old['generated_count']==12
    assert c.post('/api/courses/'+w['course_id']+'/resume').status_code==409
    old_plans=[p for p in c.get('/api/script-plans').json() if p['request']['dataset_id']==w['dataset_id']]
    assert len(old_plans)==1
    assert c.get('/api/workflows/'+w['id']).json()['segments']==[]


def test_failure_does_not_lose_batches_and_resume_does_not_repeat(setup):
    client, calls, fail = setup
    fail['batch'] = 2
    r = client.post('/api/courses', json=request(), headers={'Idempotency-Key': 'resume-test'})
    assert r.status_code == 202, r.text
    course = wait_course(client, r.json()['id'])
    assert course['status'] == 'failed' and course['generated_count'] == 12
    assert course['generated_count'] < course['target_count']
    fail['batch'] = None
    assert client.post('/api/courses/'+course['id']+'/resume').status_code == 202
    resumed = wait_course(client, course['id'])
    assert resumed['status'] == 'completed' and resumed['generated_count'] == 60
    assert calls.count(1) == 1 and calls.count(2) == 2


def test_no_api_does_not_create_fake_complete_course(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        client.headers.update(HEADERS)
        assert client.post('/api/courses', json=request(), headers={'Idempotency-Key': 'no-api-key'}).status_code == 409


def test_resume_refuses_changed_model_in_same_course(setup):
    client,calls,fail=setup
    fail['batch']=2
    course=wait_course(client,client.post('/api/courses',json=request(),headers={'Idempotency-Key':'model-freeze'}).json()['id'])
    profile=client.get('/api/api-profiles').json()[0]
    client.put('/api/api-profiles/'+profile['id'],json=dict(name=profile['name'],base_url=profile['base_url'],
        model='different-model',json_mode=True,timeout=5,api_key=''))
    client.post('/api/api-profiles/'+profile['id']+'/test')
    fail['batch']=None
    response=client.post('/api/courses/'+course['id']+'/resume')
    if response.status_code==202:
        row=wait_course(client,course['id'])
        assert row['status']=='failed' and '配置' in row['error']
    else:
        assert response.status_code==409
    assert len(calls)==2
