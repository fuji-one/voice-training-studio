import pytest
from fastapi.testclient import TestClient
from studio.app import create_app
from tests.test_workflow import HEADERS,clip


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        yield c


def prepared_project(c):
    w=c.post('/api/workflows',json={'industry':'讲解','purpose':'中文口播'},headers={'Idempotency-Key':'synthetic-engine-project'}).json()
    clip(c,w['dataset_id'],'训练文字',220,'source-one','train')
    clip(c,w['dataset_id'],'验证文字',330,'source-two','val')
    snapshot=c.post('/api/datasets/'+w['dataset_id']+'/snapshots').json()
    row=c.app.state.store.get('workflows',w['id']);row['snapshot_id']=snapshot['id'];c.app.state.store.put('workflows',row)
    return w


def test_missing_engine_gives_setup_action_and_cannot_fake_start_training(client):
    w=prepared_project(client)
    r=client.post('/api/workflows/'+w['id']+'/preflight')
    assert r.status_code==200,r.text
    assert r.json()['status']=='needs_setup' and '组件' in r.json()['message']
    assert client.post('/api/workflows/'+w['id']+'/train').status_code==409
    assert client.get('/api/campaigns').json()==[]


def test_environment_settings_never_persist_password_or_execute_ssh_text(client):
    body={'kind':'ssh','ssh_command':'ssh -p 12345 root@example.invalid','password':'synthetic-private-password',
          'fingerprint':'SHA256:synthetic-fingerprint-value'}
    response=client.put('/api/engine',json=body)
    assert response.status_code==200,response.text
    assert 'password' not in response.json()
    root=client.app.state.store.root
    assert b'synthetic-private-password' not in (root/'studio.sqlite3').read_bytes()
    assert client.put('/api/engine',json={**body,'ssh_command':'ssh root@example.invalid; whoami'}).status_code==422


def test_another_project_cannot_start_a_competing_gpu_workload(client):
    from fastapi import HTTPException
    service=client.app.state.training_service;cfg=service['settings']();host=service['host_for'](cfg)
    row=client.app.state.store.new('campaigns',environment=cfg,status='running',token='synthetic-token')
    host.write_json(host.join('jobs',row['id'],'status.json'),dict(id=row['id'],token=row['token'],status='running'))
    with pytest.raises(HTTPException,match='还有任务'):service['assert_idle'](cfg)
    host.write_json(host.join('jobs',row['id'],'status.json'),dict(id=row['id'],token=row['token'],status='completed'))
    service['assert_idle'](cfg)


def test_api_gates_three_trial_launch_on_dry_run_and_archives_frozen_requests(client,monkeypatch):
    import json,sys
    from pathlib import Path
    w=prepared_project(client);service=client.app.state.training_service;cfg=service['settings']()
    trainer=Path(cfg['engine_root'])/'scripts/train_voxcpm_finetune.py';trainer.parent.mkdir(parents=True);trainer.write_text('# synthetic probe fixture')
    cfg['python']=sys.executable;client.app.state.store.put('engine_settings',cfg)
    monkeypatch.setattr(client.app.state,'workflow_detail',lambda ident:{'stage':'ready_to_train'})
    host=service['host_for'](cfg);launched=[]
    def simulated_engine(python,script,request,log,**options):
        payload=host.read_json(request)
        if options.get('mode')=='probe':
            host.write_json(payload['response_path'],dict(dependencies_ready=True,base_ready=True,engine_ready=True,
                cuda_available=True,bf16_supported=True,engine_sha256='synthetic-engine',base_files={}))
            return 0
        launched.append(payload)
        host.write_json(host.join('jobs',payload['id'],'status.json'),dict(id=payload['id'],token=payload['token'],status='running',trials=[]))
        return 12345
    monkeypatch.setattr(host,'launch',simulated_engine)
    assert client.post('/api/workflows/'+w['id']+'/train').status_code==409
    dry=client.post('/api/workflows/'+w['id']+'/dry-run');assert dry.status_code==202,dry.text
    assert len(launched)==1 and len(launched[0]['trials'])==1 and launched[0]['trials'][0]['config']['num_iters']==1
    request=launched[0]
    host.write_json(host.join('jobs',request['id'],'status.json'),dict(id=request['id'],token=request['token'],status='completed',trials=[]))
    formal=client.post('/api/workflows/'+w['id']+'/train');assert formal.status_code==202,formal.text
    request=launched[-1];steps=[trial['config']['num_iters'] for trial in request['trials']]
    assert len(launched)==2 and len(steps)==3 and steps[0]<steps[1]<steps[2]
    assert all(t['config']['max_steps']==t['config']['num_iters'] for t in request['trials'])
    assert Path(host.join('jobs',request['id'],'code','voxcpm_bridge.py')).is_file()
    assert Path(host.join('jobs',request['id'],'code','recovery.py')).is_file()
    assert request['recovery']['enabled'] is True and request['recovery']['max_total_retries']==3
    assert request['engine_environment_root']==cfg['work_root']
    for split in ['train','val']:
        manifest=Path(host.join('jobs',request['id'],'data',split+'.jsonl'))
        rows=[json.loads(line) for line in manifest.read_text(encoding='utf-8').splitlines()]
        assert rows and all(Path(row['audio']).is_file() and row['text'] for row in rows)
    again=client.post('/api/workflows/'+w['id']+'/train');assert again.json()['id']==formal.json()['id'] and len(launched)==2


def test_resume_marks_starting_before_launch_and_prevents_duplicate_clicks(client,monkeypatch):
    service=client.app.state.training_service;cfg=service['settings']();host=service['host_for'](cfg)
    row=client.app.state.store.new('campaigns',environment=cfg,status='needs_attention',token='synthetic-token')
    path=host.join('jobs',row['id'],'status.json')
    host.write_json(path,dict(id=row['id'],token=row['token'],status='needs_attention',recovery={'total_used':2}))
    calls=[]
    def launch(*args):
        calls.append(args)
        assert host.read_json(path)['status']=='starting'
        return 12345
    monkeypatch.setattr(host,'launch',launch)
    result=client.post('/api/campaigns/'+row['id']+'/resume')
    assert result.status_code==202 and result.json()['status']=='starting'
    assert result.json()['progress']['recovery']['total_used']==2
    client.post('/api/campaigns/'+row['id']+'/resume')
    assert len(calls)==1
