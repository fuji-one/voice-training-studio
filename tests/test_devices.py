from types import SimpleNamespace
import time

import pytest
from fastapi.testclient import TestClient
from studio.app import create_app
from studio.engine_host import HostKeyMismatch
from tests.test_device_assessment import inventory
from tests.test_workflow import HEADERS


@pytest.fixture
def device_client(tmp_path,monkeypatch):
    calls=[]
    class Host:
        expected='SHA256:synthetic-device-key';fail_probe=False
        def __init__(self,cfg,password=''):
            if cfg['fingerprint']!=Host.expected:raise HostKeyMismatch('changed')
            if password!='synthetic-device-password':raise ValueError('authentication')
            self.settings=cfg;self.remote=True;self.active=True;self.last_used=time.monotonic()
            self.client=SimpleNamespace(get_transport=lambda:SimpleNamespace(is_active=lambda:self.active))
        def inspect_machine(self,source,context):
            calls.append(('remote',context));assert 'nvidia-smi' in source
            if Host.fail_probe:raise ValueError('synthetic probe failure')
            data=inventory();data['gpus'][0]['name']='Remote synthetic GPU';return data
        def close(self):self.active=False
    def local(context):calls.append(('local',context));return inventory()
    monkeypatch.setattr('studio.devices.EngineHost',Host)
    monkeypatch.setattr('studio.devices.read_host_fingerprint',lambda c:Host.expected)
    monkeypatch.setattr('studio.devices.collect_inventory',local)
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS);yield c,calls,Host


def connect(c,**updates):
    return c.post('/api/devices/connect',json=dict(ssh_command='ssh -p 12345 root@example.invalid',
        password='synthetic-device-password',**updates))


def test_no_connection_assesses_local_and_does_not_prepare_or_start_jobs(device_client):
    c,calls,_=device_client
    assert c.get('/api/devices').json()['target']=='local'
    result=c.post('/api/devices/assess',json={'model_id':'voxcpm2'})
    assert result.status_code==200,result.text
    assert result.json()['target']=='local' and calls[-1][0]=='local'
    assert c.app.state.store.all('engine_preparations')==[] and c.app.state.store.all('campaigns')==[]


def test_valid_ssh_selects_remote_for_assessment_and_training_without_saving_password(device_client):
    c,calls,_=device_client;result=connect(c)
    assert result.status_code==200,result.text
    body=result.json();assert body['connection']['connected'] is True and body['assessment']['target']=='autodl'
    assert calls[-1][0]=='remote' and c.get('/api/engine').json()['kind']=='ssh'
    assert c.post('/api/devices/assess',json={'model_id':'gpt-sovits-v2pro'}).json()['target']=='autodl'
    assert calls[-1][1]['model_id']=='gpt-sovits-v2pro'
    assert 'synthetic-device-password' not in result.text
    for path in c.app.state.store.root.rglob('*'):
        if path.is_file():assert b'synthetic-device-password' not in path.read_bytes()


def test_bad_new_connection_keeps_existing_valid_connection(device_client):
    c,calls,_=device_client;assert connect(c).status_code==200
    failed=c.post('/api/devices/connect',json={'ssh_command':'ssh -p 23456 root@other.invalid','password':'wrong'})
    assert failed.status_code==409
    assert c.get('/api/devices').json()['endpoint']=='example.invalid:12345'
    assert c.post('/api/devices/assess',json={}).json()['target']=='autodl'
    assert calls[-1][0]=='remote'


def test_remote_probe_failure_does_not_substitute_local_result(device_client):
    c,calls,Host=device_client;Host.fail_probe=True
    result=connect(c).json()
    assert result['connection']['connected'] is True
    assert result['assessment']['target']=='autodl' and result['assessment']['status']=='probe_failed'
    assert all(call[0]!='local' for call in calls)


def test_disconnect_restores_local_target_and_does_not_stop_instance(device_client):
    c,calls,_=device_client;assert connect(c).status_code==200
    result=c.post('/api/devices/disconnect',json={}).json()
    assert result['instance_powered_off'] is False
    assert result['assessment']['target']=='local' and result['connection']['connected'] is False
    assert c.get('/api/engine').json()['kind']=='local' and calls[-1][0]=='local'


def test_saved_ssh_without_active_session_uses_local_even_for_training_settings(device_client):
    c,calls,_=device_client
    c.put('/api/engine',json={'kind':'ssh','ssh_command':'ssh -p 12345 root@example.invalid','fingerprint':'SHA256:synthetic-device-key'})
    assert c.post('/api/devices/assess',json={}).json()['target']=='local'
    assert calls[-1][0]=='local'
    assert calls[-1][1]['work_root']==str(c.app.state.store.root/'engine')
    assert c.get('/api/engine').json()['kind']=='local'


def test_host_key_change_blocks_reconnection_until_explicit_new_instance_action(device_client):
    c,_,Host=device_client;assert connect(c).status_code==200
    Host.expected='SHA256:synthetic-new-device-key'
    changed=connect(c);assert changed.status_code==409 and '主机指纹' in changed.text
    assert c.get('/api/devices').json()['fingerprint']=='SHA256:synthetic-device-key'
    result=connect(c,replace_host_key=True)
    assert result.status_code==200 and result.json()['connection']['fingerprint']==Host.expected


def test_disconnect_preserves_previously_configured_local_environment(device_client,tmp_path):
    c,_,_=device_client;local=str(tmp_path/'custom-local-engine')
    assert c.put('/api/engine',json={'kind':'local','work_root':local}).status_code==200
    assert connect(c).status_code==200
    assert c.post('/api/devices/disconnect',json={}).status_code==200
    assert c.get('/api/engine').json()['work_root']==local


def test_legacy_advanced_ssh_settings_do_not_erase_local_environment(device_client,tmp_path):
    c,_,_=device_client;local=str(tmp_path/'advanced-local-engine')
    c.put('/api/engine',json={'kind':'local','work_root':local})
    c.put('/api/engine',json={'kind':'ssh','ssh_command':'ssh -p 12345 root@example.invalid'})
    assert c.get('/api/engine').json()['work_root']==local
