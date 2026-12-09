import pytest
import httpx
import json
import base64
from studio.audio_review import transcribe as real_transcribe
from fastapi.testclient import TestClient
from studio.app import create_app
from studio.providers import ProviderError
from tests.test_guided_workflow import project,source,wait_check
from tests.test_workflow import HEADERS

MODEL='doubao-seed-2-1-lite-260915'
BASE='https://ark.cn-beijing.volces.com/api/v3'
TEXT='今天我们先检查输入，再确认输出结果。'

@pytest.fixture
def setup(tmp_path,monkeypatch):
    calls=[];response={'text':TEXT}
    monkeypatch.setattr('studio.providers.chat',lambda *a,**kw:{'content':'连接成功','latency_ms':1,'usage':{}})
    def transcribe(profile,key,audio):
        calls.append(profile)
        if response.get('error'):raise ProviderError(response['error'])
        return {'text':response['text'],'latency_ms':1,'segments':[]}
    monkeypatch.setattr('studio.audio_review.transcribe',transcribe)
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS);w=project(c)
        yield c,w,calls,response,tmp_path

def connect(c,model=MODEL,base=BASE):
    p=c.post('/api/api-profiles',json={'name':'Synthetic connected service','base_url':base,'model':model,'api_key':'synthetic-integration-key'}).json()
    r=c.post('/api/api-profiles/'+p['id']+'/test');assert r.status_code==200,r.text
    return p

def adopt(c,w):
    s,_=source(c,w,TEXT)
    job=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']}).json()
    return s,wait_check(c,job['id'])

def test_connect_prepares_audio_without_request_or_persisting_key(setup):
    c,w,calls,response,path=setup;p=connect(c)
    audio=c.get('/api/audio-profiles').json()
    assert len(audio)==1 and audio[0]['protocol']=='chat_audio' and audio[0]['model']==MODEL
    assert audio[0]['has_key'] and audio[0]['test_status']=='not_tested' and audio[0]['source_text_profile_id']==p['id']
    assert calls==[]
    assert b'synthetic-integration-key' not in (path/'studio.sqlite3').read_bytes()

def test_first_adopted_recording_verifies_and_repeated_adoption_reuses_evidence(setup):
    c,w,calls,_,_=setup;p=connect(c);s,job=adopt(c,w)
    assert job['status']=='accepted' and len(calls)==1
    assert c.get('/api/audio-profiles').json()[0]['test_status']=='passed'
    again=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':s['id']}).json()
    assert again['id']==job['id'] and len(calls)==1
    c.post('/api/api-profiles/'+p['id']+'/test')
    assert len(c.get('/api/audio-profiles').json())==1
    assert c.get('/api/audio-profiles').json()[0]['test_status']=='passed'

@pytest.mark.parametrize('base,model',[(BASE,'doubao-unknown'),('https://other.invalid/api/v3',MODEL)])
def test_unknown_model_or_host_does_not_copy_credentials(setup,base,model):
    c,_,calls,_,_=setup;connect(c,model,base)
    assert c.get('/api/audio-profiles').json()==[] and calls==[]

@pytest.mark.parametrize('change',['model','base_url','api_key','disconnect'])
def test_changes_revoke_only_linked_audio_session(setup,change):
    c,_,_,_,_=setup;p=connect(c)
    manual=c.post('/api/audio-profiles',json={'name':'Independent service','base_url':BASE,'model':MODEL,'protocol':'chat_audio','api_key':'synthetic-independent-key'}).json()
    if change=='disconnect':c.post('/api/api-profiles/'+p['id']+'/disconnect')
    else:
        body={'name':'Synthetic service','base_url':BASE,'model':MODEL,'api_key':''}
        body[change]={'model':'unknown','base_url':'https://other.invalid/v1','api_key':'synthetic-new-key'}[change]
        assert c.put('/api/api-profiles/'+p['id'],json=body).status_code==200
    rows=c.get('/api/audio-profiles').json()
    assert not next(r for r in rows if r.get('source_text_profile_id')==p['id'])['has_key']
    assert next(r for r in rows if r['id']==manual['id'])['has_key']

@pytest.mark.parametrize('decision',['use_transcript','keep_expected'])
def test_ambiguous_first_recording_needs_confirmation_before_verification(setup,decision):
    c,w,_,response,_=setup;connect(c);response['text']='今天我们先确认内容，再检查输出结果。'
    _,job=adopt(c,w);assert job['status']=='needs_confirmation'
    assert c.get('/api/audio-profiles').json()[0]['test_status']=='not_tested'
    r=c.post('/api/auto-checks/'+job['id']+'/resolve',json={'decision':decision});assert r.status_code==200
    assert c.get('/api/audio-profiles').json()[0]['test_status']==('passed' if decision=='use_transcript' else 'not_tested')

def test_audio_failure_preserves_source_and_does_not_loop(setup):
    c,w,calls,response,_=setup;connect(c);response['error']='音频接口超时。'
    s,job=adopt(c,w);assert job['status']=='failed' and len(calls)==1
    assert c.get('/api/datasets/'+w['dataset_id']+'/sources').json()[0]['id']==s['id']
    response.pop('error');r=c.post('/api/auto-checks/'+job['id']+'/resume').json()
    assert wait_check(c,r['id'])['status']=='accepted' and len(calls)==2

def test_disconnecting_while_audio_is_inflight_rejects_old_response(setup,monkeypatch):
    c,w,_,_,_=setup;p=connect(c)
    def transcribe(*args):
        c.post('/api/api-profiles/'+p['id']+'/disconnect')
        return {'text':TEXT,'latency_ms':1,'segments':[]}
    monkeypatch.setattr('studio.audio_review.transcribe',transcribe)
    _,job=adopt(c,w);assert job['status']=='failed'
    assert c.get('/api/audio-profiles').json()[0]['test_status']=='not_tested'


def test_clearing_text_sessions_revokes_linked_audio(setup):
    c,w,_,_,_=setup;connect(c);adopt(c,w)
    c.app.state.clear_provider_sessions()
    assert not c.get('/api/audio-profiles').json()[0]['has_key']


def test_an_unverified_manual_profile_is_not_automatically_trusted(setup):
    c,w,calls,_,_=setup
    c.post('/api/audio-profiles',json={'name':'Manual pending','base_url':BASE,'model':MODEL,'api_key':'synthetic-manual-key','protocol':'chat_audio'})
    _,job=adopt(c,w);assert job['status']=='needs_audio_api' and calls==[]


def test_first_recording_uses_actual_chat_audio_wire_format_without_expected_text(setup,monkeypatch):
    c,w,_,_,_=setup;connect(c);requests=[]
    def handler(request):
        payload=json.loads(request.content);requests.append(payload)
        assert str(request.url)==BASE+'/chat/completions'
        assert request.headers['Authorization']=='Bearer synthetic-integration-key'
        assert payload['model']==MODEL
        assert payload['thinking']=={'type':'disabled'}
        content=payload['messages'][0]['content']
        audio=next(item['input_audio'] for item in content if item['type']=='input_audio')
        assert audio['format']=='wav' and base64.b64decode(audio['data']).startswith(b'RIFF')
        assert TEXT not in next(item['text'] for item in content if item['type']=='text')
        return httpx.Response(200,json={'choices':[{'message':{'content':TEXT}}]})
    original=httpx.Client
    monkeypatch.setattr('studio.audio_review.httpx.Client',lambda **kwargs:original(transport=httpx.MockTransport(handler),**kwargs))
    monkeypatch.setattr('studio.audio_review.transcribe',real_transcribe)
    _,job=adopt(c,w);assert job['status']=='accepted' and len(requests)==1
