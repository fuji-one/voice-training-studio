import time

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from tests.test_workflow import HEADERS,tone


@pytest.fixture
def client(tmp_path,monkeypatch):
    spoken={'text':'二零二六年，我们先检查输入，再确认输出结果。'}
    monkeypatch.setattr('studio.audio_review.transcribe',lambda *args:{'text':spoken['text'],'segments':[],'latency_ms':1})
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        yield c,spoken


def project(c):
    r=c.post('/api/workflows',json={'industry':'人工智能讲解','purpose':'制作自然的短视频口播','include_english':False},
        headers={'Idempotency-Key':'synthetic-guided-project'})
    assert r.status_code==200,r.text
    return r.json()


def ready_audio(c,text):
    p=c.post('/api/audio-profiles',json={'name':'synthetic','base_url':'http://localhost/v1',
        'model':'mock','api_key':'synthetic-audio-key','timeout':5}).json()
    assert c.post('/api/audio-profiles/'+p['id']+'/test',data={'expected_text':text},files={'audio':('test.wav',tone())}).json()['matched']


def source(c,workflow,text,hz=220,index=0):
    # A built-in task in the workflow's isolated dataset stands in for a generated task.
    builtin=c.get('/api/corpus').json()['segments'][index]
    task=c.post('/api/script-plans/builtin/segment',json={'builtin_id':builtin['builtin_id'],'dataset_id':workflow['dataset_id']}).json()
    seg=task['segment']
    saved=c.patch(f"/api/script-plans/{task['plan_id']}/segments/{seg['id']}",json={
        'spoken_text':text,'direction':'自然朗读','review_status':'confirmed'}).json()
    seg=next(s for s in saved['segments'] if s['id']==seg['id'])
    r=c.post(f"/api/datasets/{workflow['dataset_id']}/sources",data={'plan_id':task['plan_id'],'segment_id':seg['id'],
        'origin':'recorder','expected_text_sha256':seg['text_sha256']},files={'audio':('recording.wav',tone(hz))})
    assert r.status_code==200,r.text
    return r.json(),task


def wait_check(c,ident):
    for _ in range(200):
        row=c.get('/api/auto-checks/'+ident).json()
        if row['status'] not in ['queued','running']:return row
        time.sleep(.01)
    pytest.fail('automatic check did not settle')


def test_create_project_keeps_draft_without_api_and_no_technical_configuration(client):
    c,_=client
    w=project(c)
    assert w['stage']=='needs_text_api' and w['dataset_id']
    assert project(c)['id']==w['id']
    assert c.get('/api/courses').json()==[]
    assert c.get('/api/workflows/'+w['id']).json()['industry']=='人工智能讲解'


def test_matching_audio_is_automatically_approved_and_retries_do_not_repeat_asr(client,monkeypatch):
    c,text=client;w=project(c);ready_audio(c,text['text'])
    s,_=source(c,w,text['text'])
    r=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']})
    assert r.status_code==202,r.text
    check=wait_check(c,r.json()['id'])
    assert check['status']=='accepted' and check['clip_id'] and check['review_id']
    clip=next(x for x in c.get('/api/state').json()['clips'] if x['id']==check['clip_id'])
    assert clip['status']=='approved'
    again=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']}).json()
    assert again['id']==check['id']
    assert len(c.get('/api/datasets/'+w['dataset_id']+'/reviews').json())==1


def test_only_ambiguous_reading_needs_human_confirmation(client):
    c,text=client;w=project(c);ready_audio(c,text['text'])
    s,_=source(c,w,'二零二六年，我们先检查输入，再确认当前的设置。')
    r=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']})
    check=wait_check(c,r.json()['id'])
    assert check['status']=='needs_confirmation'
    r=c.post('/api/auto-checks/'+check['id']+'/resolve',json={'decision':'use_transcript'})
    assert r.status_code==200,r.text
    assert r.json()['status']=='accepted'
    w=c.get('/api/workflows/'+w['id']).json()
    assert w['accepted_count']==1 and w['pending_confirmation_count']==0


def test_unconnected_audio_keeps_recording_and_prompts_instead_of_failing(client):
    c,text=client;w=project(c);s,_=source(c,w,text['text'])
    r=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']})
    check=wait_check(c,r.json()['id'])
    assert check['status']=='needs_audio_api' and '音频' in check['message']
    assert c.get('/api/sources/'+s['id']+'/audio?original=true').status_code==200
    assert c.get('/api/state').json()['clips']==[]
    ready_audio(c,text['text'])
    assert c.post('/api/auto-checks/'+check['id']+'/resume').status_code==202
    assert wait_check(c,check['id'])['status']=='accepted'


def test_two_sources_are_partitioned_and_frozen_without_manual_split_configuration(client):
    c,text=client;w=project(c);ready_audio(c,text['text'])
    for index,hz in enumerate([220,330]):
        s,_=source(c,w,text['text'],hz=hz,index=index)
        job=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']}).json()
        assert wait_check(c,job['id'])['status']=='accepted'
    # Course-generation mechanics are covered separately; this test exercises data readiness.
    course=c.app.state.store.new('courses',status='completed')
    stored=c.app.state.store.get('workflows',w['id']);stored['course_id']=course['id'];c.app.state.store.put('workflows',stored)
    result=c.get('/api/workflows/'+w['id']).json()
    assert result['stage']=='ready_to_train' and result['accepted_count']==2
    approved=[x for x in c.get('/api/state').json()['clips'] if x['status']=='approved']
    assert {x['split'] for x in approved}=={'train','val'}
    train={x['source_group'] for x in approved if x['split']=='train'}
    val={x['source_group'] for x in approved if x['split']=='val'}
    assert not train&val
    first=c.post('/api/workflows/'+w['id']+'/freeze')
    assert first.status_code==200,first.text
    second=c.post('/api/workflows/'+w['id']+'/freeze')
    assert first.json()['snapshot_id']==second.json()['snapshot_id']


def test_new_take_supersedes_old_ambiguity_and_old_result_cannot_be_adopted(client):
    c,text=client;w=project(c);ready_audio(c,text['text'])
    s,_=source(c,w,'二零二六年，我们检查另一段正文。')
    old=wait_check(c,c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']}).json()['id'])
    assert old['status']=='needs_confirmation'
    new_source,_=source(c,w,text['text'],hz=330)
    newer=wait_check(c,c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':new_source['id']}).json()['id'])
    assert newer['status']=='accepted'
    assert c.get('/api/auto-checks/'+old['id']).json()['status']=='superseded'
    assert c.post('/api/auto-checks/'+old['id']+'/resolve',json={'decision':'use_transcript'}).status_code==409


def test_inflight_old_asr_result_cannot_reapprove_a_replaced_take(client,monkeypatch):
    import threading
    c,text=client;w=project(c);ready_audio(c,text['text'])
    entered=threading.Event();release=threading.Event();count=0
    def delayed(*args):
        nonlocal count
        count+=1
        if count==1:
            entered.set();assert release.wait(5)
        return {'text':text['text'],'segments':[],'latency_ms':1}
    monkeypatch.setattr('studio.audio_review.transcribe',delayed)
    s,_=source(c,w,text['text']);old=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']}).json()
    assert entered.wait(5)
    try:
        newer,_=source(c,w,text['text'],hz=330)
        new=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':newer['id']}).json()
    finally:release.set()
    assert wait_check(c,new['id'])['status']=='accepted'
    assert c.get('/api/auto-checks/'+old['id']).json()['status']=='superseded'
    approved=[x for x in c.get('/api/state').json()['clips'] if x['status']=='approved']
    assert len(approved)==1 and approved[0]['source_id']==newer['id']
