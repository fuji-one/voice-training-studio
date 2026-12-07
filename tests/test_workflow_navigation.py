import pytest
from fastapi.testclient import TestClient
from studio.app import create_app
from tests.test_workflow import HEADERS


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS);yield c


def project(c):
    return c.post('/api/workflows',json={'industry':'AI讲解','purpose':'制作短视频','model_id':'cosyvoice3'},
        headers={'Idempotency-Key':'synthetic-navigation-project'}).json()


def update(c,w,**changes):
    return c.put('/api/workflows/'+w['id']+'/setup',json={
        'industry':w['industry'],'purpose':w['purpose'],'model_id':w['model_id'],'include_english':w['include_english'],
        'setup_revision':w.get('setup_revision',0),**changes})


def test_step_two_can_change_model_without_deleting_old_material_or_spending_api(client):
    w=project(client);store=client.app.state.store
    assert w['setup_editable'] is True
    old=store.new('script_plans',request={'dataset_id':w['dataset_id'],'model_id':'cosyvoice3'},segments=[])
    result=update(client,w,model_id='voxcpm2')
    assert result.status_code==200,result.text
    revised=result.json()
    assert revised['model_id']=='voxcpm2' and revised['model_profile']['id']=='voxcpm2'
    assert revised['dataset_id']!=w['dataset_id'] and revised['course_id'] is None
    assert revised['industry']==w['industry'] and revised['setup_revision']==1
    assert store.get('script_plans',old['id'])['request']['dataset_id']==w['dataset_id']
    assert store.get('datasets',w['dataset_id'])
    assert client.get('/api/courses').json()==[]
    same=update(client,revised)
    assert same.status_code==200 and same.json()['dataset_id']==revised['dataset_id']
    assert update(client,w,purpose='旧页面提交').status_code==409


@pytest.mark.parametrize('artifact',['course','sources','clips','snapshots','campaigns'])
def test_third_step_and_existing_artifacts_block_setup_changes(client,artifact):
    w=project(client);store=client.app.state.store
    if artifact=='course':
        course=store.new('courses',status='completed');row=store.get('workflows',w['id']);row['course_id']=course['id'];store.put('workflows',row)
    elif artifact=='campaigns':store.new('campaigns',workflow_id=w['id'],status='stopped')
    else:store.new(artifact,dataset_id=w['dataset_id'],status='review')
    assert update(client,w,model_id='voxcpm2').status_code==409
    assert client.get('/api/workflows/'+w['id']).json()['setup_editable'] is False


def test_cancel_preserves_project_and_results_and_blocks_later_actions(client):
    w=project(client);store=client.app.state.store
    result=client.post('/api/workflows/'+w['id']+'/cancel')
    assert result.status_code==200,result.text
    assert result.json()['status']=='cancelled'
    assert store.get('datasets',w['dataset_id'])
    assert client.get('/api/workflows').json()==[]
    assert len(client.get('/api/workflows?include_cancelled=true').json())==1
    assert client.get('/api/workflows/'+w['id']).json()['stage']=='cancelled'
    assert update(client,w).status_code==409
    assert client.post('/api/workflows/'+w['id']+'/generate').status_code==409
    assert client.post('/api/workflows/'+w['id']+'/preflight').status_code==409
    assert client.post('/api/workflows/'+w['id']+'/cancel').json()['status']=='cancelled'


def test_cancel_requests_real_worker_stop_without_claiming_instance_shutdown(client):
    w=project(client);store=client.app.state.store;service=client.app.state.training_service
    environment=service['settings']();host=service['host_for'](environment)
    campaign=store.new('campaigns',workflow_id=w['id'],environment=environment,status='running',token='synthetic-stop-token')
    result=client.post('/api/workflows/'+w['id']+'/cancel')
    assert result.status_code==200,result.text
    control=host.read_json(host.join('jobs',campaign['id'],'control.json'))
    assert control=={'token':'synthetic-stop-token','stop':True}
    assert result.json()['instance_powered_off'] is False
    assert client.post('/api/campaigns/'+campaign['id']+'/resume').status_code==409


def test_disconnected_worker_is_reported_and_cancel_can_retry_the_stop_request(client,monkeypatch):
    w=project(client);store=client.app.state.store;service=client.app.state.training_service
    environment=service['settings']();host=service['host_for'](environment);original=host.write_json
    job=store.new('campaigns',workflow_id=w['id'],environment=environment,status='running',token='synthetic-token')
    monkeypatch.setattr(host,'write_json',lambda *args:(_ for _ in ()).throw(OSError('synthetic disconnect')))
    result=client.post('/api/workflows/'+w['id']+'/cancel').json()
    assert result['jobs'][0]['status']=='needs_connection' and '未送达' in result['message']
    monkeypatch.setattr(host,'write_json',original)
    retry=client.post('/api/workflows/'+w['id']+'/cancel').json()
    assert retry['jobs'][0]['status']=='stop_requested'
    assert host.read_json(host.join('jobs',job['id'],'control.json'))['stop'] is True
