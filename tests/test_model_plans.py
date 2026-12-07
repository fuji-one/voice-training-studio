from fastapi.testclient import TestClient
from studio.app import create_app
from tests.test_workflow import HEADERS


def test_selection_produces_model_specific_recording_and_environment_plans(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        plans={ident:c.get('/api/models/'+ident+'/plan').json() for ident in ['voxcpm2','gpt-sovits-v2pro','cosyvoice3']}
        for ident,plan in plans.items():
            assert plan['model_id']==ident
            assert plan['experiments']['count']==3 and plan['experiments']['initialization']=='same_pretrained_base'
            assert plan['status']=='planned' and plan['environment_verified'] is False
            assert set(plan['environments'])=={'local','autodl'}
        assert plans['voxcpm2']['recording']['training_sample_rate']==16000
        assert plans['gpt-sovits-v2pro']['recording']['recommended_characters']==[45,75]
        assert plans['gpt-sovits-v2pro']['data']['format']=='gpt-sovits-list'
        assert 'CN-HuBERT' in plans['gpt-sovits-v2pro']['data']['stages']
        assert plans['cosyvoice3']['data']['format']=='cosyvoice-annotations'
        assert plans['cosyvoice3']['environment']['python']=='3.10'
        assert plans['cosyvoice3']['environment']['torch']=='2.3.1'
        assert plans['cosyvoice3']['capabilities']['auto_install'] is False
        assert len({p['environments']['local']['root_hint'] for p in plans.values()})==3
        assert c.get('/api/models/unknown/plan').status_code==422


def test_project_plan_uses_its_fixed_model_and_does_not_install_components(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        w=c.post('/api/workflows',json={'industry':'教育','purpose':'中文讲解','model_id':'gpt-sovits-v2pro'},headers={'Idempotency-Key':'synthetic-model-envplan'}).json()
        plan=c.get('/api/workflows/'+w['id']+'/plan')
        assert plan.status_code==200,plan.text
        assert plan.json()['model_id']=='gpt-sovits-v2pro'
        assert c.get('/api/workflows/'+w['id']).json()['model_plan']['fingerprint']==plan.json()['fingerprint']
        assert c.app.state.store.all('engine_preparations')==[]
        assert c.app.state.store.all('campaigns')==[]
        assert not (tmp_path/'engine').exists() and not (tmp_path/'engines').exists()
