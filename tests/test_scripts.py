import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from studio.corpus import CATEGORIES,DEFAULT_CATEGORIES,builtin,validate_segments
from studio.providers import normalize_url
from tests.test_workflow import tone


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update({'X-Studio-Request':'1'})
        yield c


@pytest.fixture
def provider():
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append(dict(path=self.path,body=body,authorization=self.headers.get('Authorization')))
            if self.path.startswith('/denied'):
                self.send_response(401);self.end_headers()
                self.wfile.write(b'{"error":"upstream might echo an unsafe credential"}')
                return
            if body['max_tokens']==256:
                content='{"status":"连接成功"}' if body.get('response_format') and not self.path.startswith('/plain') else '连接成功'
            elif self.path.startswith('/malformed'):
                content='This is not a JSON plan'
            elif self.path.startswith('/duplicate'):
                a=builtin(['common'])[0];content=json.dumps({'segments':[a,a]},ensure_ascii=False)
            else:
                prompt=json.loads(body['messages'][1]['content'])
                rows=[]
                for category,count in prompt['category_allocation'].items():
                    pool=builtin([category])
                    for index in range(count):
                        row=dict(pool[index%len(pool)])
                        while len(''.join(c for c in row['spoken_text'] if c.isalnum()))<60:
                            row['spoken_text']+='我们先记录输入条件，再检查输出结果。'
                        if index>=len(pool):row['spoken_text']+='接下来我们用另一种情况核对这个练习。'
                        rows.append(row)
                content=json.dumps({'title':'模拟接口职业稿','segments':rows},ensure_ascii=False)
            data=json.dumps({'choices':[{'message':{'content':content}}], 'usage':None},ensure_ascii=False).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(data)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield 'http://127.0.0.1:'+str(server.server_port),calls
    server.shutdown();server.server_close();thread.join()


def add_profile(client,url):
    r=client.post('/api/api-profiles',json=dict(name='Local mock',base_url=url,model='mock-text-model',
        api_key='test-key-synthetic-not-real',json_mode=True,timeout=5))
    assert r.status_code==200,r.text
    return r.json()


def request(profile=None):
    return dict(profession='中文讲解创作者',purpose='解释工具使用方法',weak_points='数字和转折',terms='神经网络',
        include_english=False,profile_id=profile)


def test_builtin_material_and_english_opt_out(client):
    assert sum(len(validate_segments(builtin([category]),[category],False)) for category in DEFAULT_CATEGORIES)==32
    assert sum(len(validate_segments(builtin([category]),[category],True)) for category in CATEGORIES)==36
    r=client.post('/api/script-plans/builtin',json=request())
    assert r.status_code==200,r.text
    plan=r.json()
    assert plan['source']=='builtin' and plan['provider_snapshot'] is None
    assert plan['coverage']==plan['planning']['category_allocation']
    assert len(plan['segments'])==12 and 'english' not in plan['coverage']
    assert plan['request']['dataset_id']
    assert all(s['review_status']=='pending' for s in plan['segments'])
    assert '【不读出】' in client.get('/api/script-plans/'+plan['id']+'/export?format=txt').text
    bad=request();bad['categories']=['english']
    assert client.post('/api/script-plans/builtin',json=bad).status_code==422


def test_actual_local_http_test_and_generation_no_key_on_disk(client,provider,tmp_path):
    url,calls=provider
    profile=add_profile(client,url+'/v1/chat/completions')
    ident=profile['id']
    assert profile['base_url']==url+'/v1'
    assert 'api_key' not in profile
    assert client.post('/api/script-plans/generate',json=request(ident)).status_code==409
    test=client.post('/api/api-profiles/'+ident+'/test')
    assert test.status_code==200,test.text
    assert test.json()['status']=='passed' and test.json()['latency_ms']>=0
    assert calls[0]['path']=='/v1/chat/completions'
    assert calls[0]['body']['response_format']=={'type':'json_object'}
    r=client.post('/api/script-plans/generate',json=request())
    assert r.status_code==200,r.text
    assert r.json()['source']=='api' and r.json()['coverage']==r.json()['planning']['category_allocation']
    assert r.json()['provider_snapshot']['model']=='mock-text-model'
    assert calls[-1]['authorization']=='Bearer test-key-synthetic-not-real'
    assert calls[-1]['body']['response_format']=={'type':'json_object'}
    assert 'json' in calls[-1]['body']['messages'][0]['content'].lower()
    assert 'test-key-synthetic-not-real' not in json.dumps(client.get('/api/api-profiles').json())
    root=client.app.state.store.root
    for path in root.rglob('*'):
        if path.is_file():assert b'test-key-synthetic-not-real' not in path.read_bytes()
    with TestClient(create_app(root)) as restarted:
        rows=restarted.get('/api/api-profiles').json()
        assert rows[0]['has_key'] is False and rows[0]['test_status']=='not_tested'
    client.post('/api/api-profiles/'+ident+'/disconnect')
    assert client.post('/api/script-plans/generate',json=request(ident)).status_code==409


def test_provider_failures_are_not_reported_as_success_or_builtin_fallback(client,provider):
    url,calls=provider
    denied=add_profile(client,url+'/denied')
    r=client.post('/api/api-profiles/'+denied['id']+'/test')
    assert r.status_code==502 and '认证失败' in r.text and 'upstream' not in r.text
    assert client.get('/api/api-profiles').json()[0]['test_status']=='failed'
    plain=add_profile(client,url+'/plain')
    assert client.post('/api/api-profiles/'+plain['id']+'/test').status_code==502
    malformed=add_profile(client,url+'/malformed')
    client.post('/api/api-profiles/'+malformed['id']+'/test')
    assert client.post('/api/script-plans/generate',json=request(malformed['id'])).status_code==502
    duplicated=add_profile(client,url+'/duplicate')
    client.post('/api/api-profiles/'+duplicated['id']+'/test')
    assert client.post('/api/script-plans/generate',json=request(duplicated['id'])).status_code==422
    assert client.get('/api/script-plans').json()==[]


def test_confirmed_recording_keeps_expected_and_actual_text_separate(client):
    plan=client.post('/api/script-plans/builtin',json=request()).json()
    segment=plan['segments'][0]
    dataset={'id':plan['request']['dataset_id']}
    fields=dict(text='这是用户实际读出的文字，与原计划允许不同。',plan_id=plan['id'],segment_id=segment['id'])
    path='/api/datasets/'+dataset['id']+'/clips'
    assert client.post(path,data=fields,files={'audio':('test.wav',tone())}).status_code==422
    edit=dict(spoken_text=segment['spoken_text'],direction=segment['direction'],review_status='confirmed')
    assert client.patch('/api/script-plans/'+plan['id']+'/segments/'+segment['id'],json=edit).status_code==200
    row=client.post(path,data=fields,files={'audio':('test.wav',tone())}).json()
    assert row['status']=='review' and row['text']==fields['text']
    assert row['planned_spoken_text']==segment['spoken_text'] and row['planned_text_sha256']==segment['text_sha256']


def test_profile_validation_and_changed_settings_reset_test(client,provider):
    url,calls=provider
    profile=add_profile(client,url)
    client.post('/api/api-profiles/'+profile['id']+'/test')
    edited=dict(name='Changed',base_url=url,model='other-model',api_key='',json_mode=False,timeout=5)
    row=client.put('/api/api-profiles/'+profile['id'],json=edited).json()
    assert row['has_key'] and row['test_status']=='not_tested'
    assert client.post('/api/script-plans/generate',json=request(profile['id'])).status_code==409
    for bad in ['https://user:password@example.invalid/v1','https://example.invalid/v1?key=secret','http://example.invalid/v1']:
        with pytest.raises(ValueError):normalize_url(bad)
    samples=builtin(['numbers'])[:1];samples[0]['spoken_text']='这里保留了2026年这样的数字，没有展开建议读法。'
    with pytest.raises(ValueError):validate_segments(samples,['numbers'],False)


def test_latest_tested_api_is_selected_without_user_choice(client,provider):
    url,calls=provider
    first=add_profile(client,url)
    client.post('/api/api-profiles/'+first['id']+'/test')
    second=add_profile(client,url+'/v1')
    edited=dict(name='Second provider',base_url=url+'/v1',model='second-model',api_key='',json_mode=True,timeout=5)
    client.put('/api/api-profiles/'+second['id'],json=edited)
    client.post('/api/api-profiles/'+second['id']+'/test')
    profiles=client.get('/api/api-profiles').json()
    assert next(p for p in profiles if p['is_default'])['id']==second['id']
    result=client.post('/api/script-plans/generate',json=request())
    assert result.status_code==200,result.text
    assert calls[-1]['body']['model']=='second-model'
    client.post('/api/api-profiles/'+second['id']+'/disconnect')
    profiles=client.get('/api/api-profiles').json()
    assert next(p for p in profiles if p['is_default'])['id']==first['id']
