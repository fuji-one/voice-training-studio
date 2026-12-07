import io
import json
import math
import struct
import wave
import zipfile

import pytest
from fastapi.testclient import TestClient
from studio.app import create_app
from studio.metrics import parse_metrics, summarize
from studio.app import fingerprint
import paramiko

HEADERS={'X-Studio-Request':'1'}


def tone(hz=220):
    buf=io.BytesIO()
    with wave.open(buf,'wb') as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000)
        w.writeframes(b''.join(struct.pack('<h',int(1000*math.sin(2*math.pi*hz*i/16000))) for i in range(48000)))
    return buf.getvalue()


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        yield c


def clip(client,dataset,text,frequency,group,split):
    r=client.post(f'/api/datasets/{dataset}/clips',files={'audio':('test.wav',tone(frequency),'audio/wav')},
        data={'text':text,'source_group':group})
    assert r.status_code==200,r.text
    row=r.json()
    r=client.patch('/api/clips/'+row['id'],json=dict(text=text,source_group=group,split=split,status='approved'))
    assert r.status_code==200,r.text
    return row


def test_frozen_text_and_source_isolation(client):
    ds=client.post('/api/datasets',json={'name':'Synthetic test'}).json()['id']
    a=clip(client,ds,'First transcript',220,'recording-1','train')
    b=clip(client,ds,'Validation transcript',330,'recording-1','val')
    assert client.post(f'/api/datasets/{ds}/snapshots').status_code==422
    client.patch('/api/clips/'+b['id'],json=dict(text='Validation transcript',source_group='recording-2',split='val',status='approved'))
    snapshot=client.post(f'/api/datasets/{ds}/snapshots').json()
    client.patch('/api/clips/'+a['id'],json=dict(text='Changed transcript',source_group='recording-1',split='train',status='approved'))
    archive=client.get('/api/snapshots/'+snapshot['id']+'/export')
    assert archive.status_code==200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        row=json.loads(z.read('train.jsonl'))
        assert row['text']=='First transcript'
        assert row['audio'] in z.namelist()


def test_audio_generation_progress_is_not_training_progress():
    log='''[train] step 35: loss/diff: 0.9, loss/stop: 0.01, lr: 0.00003
[val] step 35: loss/total: 0.94, loss/diff: 0.93, loss/stop: 0.01
 21%|██| 101/490 [00:19<01:13, 5.27it/s]
{"completed_updates": 45, "mean_seeded_loss": 0.96}
{"completed_updates": 60, "mean_seeded_loss": 0.95}
'''
    points=parse_metrics(log)
    summary=summarize(points,90)
    assert summary['last_observed_step']==60
    assert summary['best_validation']['step']==60  # Do not mix fixed-seed and ordinary validation metrics.
    assert summary['progress']==pytest.approx(2/3)


def test_observed_logs_and_manual_selection(client):
    run=client.post('/api/runs',json={'name':'Test run','total_steps':100,'config':{'seed':42}}).json()
    log=b'[val] step 20: loss/total: 0.8\n[val] step 40: loss/total: 0.9\n'
    r=client.post('/api/runs/'+run['id']+'/logs',files={'log':('test.log',log)})
    assert r.json()['summary']['best_validation']['step']==20
    comp=client.post('/api/comparisons',json={'name':'Listen','text':'Same text'}).json()
    variants=[]
    for n in [20,40]:
        r=client.post('/api/comparisons/'+comp['id']+'/variants',data={'label':str(n),'checkpoint':str(n),'run_id':run['id']},
            files={'audio':('take.wav',tone(n+200),'audio/wav')})
        assert r.status_code==200,r.text
        variants.append(r.json())
    selected=client.post('/api/comparisons/'+comp['id']+'/select',json={'variant_id':variants[1]['id']}).json()
    assert selected['preferred_variant_id']==variants[1]['id']
    assert client.get('/api/runs/'+run['id']).json()['summary']['best_validation']['step']==20
    other=client.post('/api/comparisons',json={'name':'Other','text':'Different text'}).json()
    assert client.post('/api/comparisons/'+other['id']+'/select',json={'variant_id':variants[1]['id']}).status_code==422


def test_write_boundary_and_duplicate_audio(client):
    assert client.post('/api/datasets',json={'name':'Cross origin'},headers={'X-Studio-Request':'0'}).status_code==403
    ds=client.post('/api/datasets',json={'name':'Test'}).json()['id']
    for expected in [200,409]:
        r=client.post(f'/api/datasets/{ds}/clips',files={'audio':('same.wav',tone())})
        assert r.status_code==expected
    assert client.get('/api/audio/clips/missing').status_code==404
    r=client.post('/api/runs',json={'name':'No credentials','config':{'password':'do-not-save'}})
    assert r.status_code==422


def test_disconnect_does_not_claim_power_off(client):
    row=client.post('/api/runs',json={'name':'Observation only'}).json()
    result=client.post('/api/runs/'+row['id']+'/disconnect').json()
    assert result==dict(connected=False,training_stopped=False,instance_powered_off=False)


def test_ssh_pinning_refresh_and_no_password_storage(client,monkeypatch):
    class Key:
        def asbytes(self):return b'synthetic-host-key'
    class Channel:
        def recv_exit_status(self):return 0
    class Stream:
        channel=Channel()
        def read(self,n):return b'[val] step 35: loss/total: 0.91\n'
    class Transport:
        def set_keepalive(self,n):pass
    class FakeClient:
        last_command=None
        def set_missing_host_key_policy(self,policy):self.policy=policy
        def connect(self,host,**kwargs):self.policy.missing_host_key(self,host,Key())
        def get_transport(self):return Transport()
        def close(self):pass
        def exec_command(self,command,timeout):
            FakeClient.last_command=command
            return None,Stream(),Stream()
    monkeypatch.setattr(paramiko,'SSHClient',FakeClient)
    run=client.post('/api/runs',json={'name':'Mock observer'}).json()
    body=dict(host='example.invalid',port=22,username='test',password='synthetic-password',
              fingerprint='SHA256:incorrect-but-long-enough',log_path="/tmp/run;not-a-command.log")
    assert client.post('/api/runs/'+run['id']+'/connect',json=body).status_code==502
    body['fingerprint']=fingerprint(Key())
    assert client.post('/api/runs/'+run['id']+'/connect',json=body).status_code==200
    result=client.post('/api/runs/'+run['id']+'/refresh').json()
    assert result['summary']['best_validation']['step']==35
    assert FakeClient.last_command=="tail -c 200000 -- '/tmp/run;not-a-command.log'"
    assert 'synthetic-password' not in json.dumps(client.get('/api/state').json())
    assert 'synthetic-password' not in client.app.state.store.root.joinpath('studio.sqlite3').read_bytes().decode('latin1')
    client.post('/api/runs/'+run['id']+'/disconnect')
    assert client.post('/api/runs/'+run['id']+'/refresh').status_code==409
