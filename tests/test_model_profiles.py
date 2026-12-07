import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from studio.app import Store,create_app
from studio.corpus import build_messages
from studio.planner import build_blueprint
from studio.script_api import PlanRequest
from tests.test_workflow import HEADERS


def test_catalog_distinguishes_planning_from_engine_execution(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        rows=c.get('/api/models').json()
        assert {r['id'] for r in rows}=={'voxcpm2','gpt-sovits-v2pro','cosyvoice3'}
        assert all(r['experiment_count']==3 for r in rows)
        assert all(r['gpu_verified'] is False for r in rows)
        assert next(r for r in rows if r['id']=='voxcpm2')['execution_available']
        assert not next(r for r in rows if r['id']=='cosyvoice3')['execution_available']


def test_one_project_freezes_one_selected_model_and_legacy_defaults(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        body={'industry':'教育','purpose':'中文讲解','model_id':'gpt-sovits-v2pro'}
        w=c.post('/api/workflows',json=body,headers={'Idempotency-Key':'synthetic-model-project'})
        assert w.status_code==200,w.text
        assert w.json()['model_profile']['family']=='gpt-sovits'
        assert c.get('/api/workflows/'+w.json()['id']).json()['model_id']=='gpt-sovits-v2pro'
        assert c.post('/api/workflows',json={**body,'model_id':['voxcpm2','cosyvoice3']},headers={'Idempotency-Key':'synthetic-wrong-models'}).status_code==422
        assert c.post('/api/workflows',json={**body,'model_id':'unknown'},headers={'Idempotency-Key':'synthetic-unknown-model'}).status_code==422
        stored=c.app.state.store.get('workflows',w.json()['id']);stored.pop('model_id');stored.pop('model_profile')
        c.app.state.store.put('workflows',stored)
        assert c.get('/api/workflows/'+stored['id']).json()['model_profile']['id']=='voxcpm2'


@pytest.mark.parametrize('ident,rate',[('voxcpm2',16000),('gpt-sovits-v2pro',32000),('cosyvoice3',24000)])
def test_model_recording_rules_reach_prompt_without_technical_tokens_in_spoken_text(tmp_path,ident,rate):
    request=PlanRequest(profession='AI讲解员',purpose='短视频口播',model_id=ident)
    bp=build_blueprint(request,Store(tmp_path))
    assert bp['model_profile']['training_sample_rate']==rate
    assert bp['model_profile']['id']==ident
    prepared=SimpleNamespace(**request.model_dump(),categories=list(bp['category_allocation']),count=bp['batch_count'],
        category_allocation=bp['category_allocation'],batch_index=bp['batch_index'],model_rules=bp['model_rules'])
    prompt=json.loads(build_messages(prepared)[1]['content'])
    assert prompt['model_rules']['model_id']==ident
    assert prompt['model_rules']['recommended_characters']==bp['recommended_characters']
    assert '未经实测' in prompt['model_rules']['limitations']


def test_project_model_rules_are_pinned_and_other_models_cannot_be_injected(tmp_path,monkeypatch):
    from studio.model_profiles import PROFILES
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        w=c.post('/api/workflows',json={'industry':'教育','purpose':'讲解','model_id':'gpt-sovits-v2pro'},headers={'Idempotency-Key':'synthetic-pinned-rules'}).json()
        monkeypatch.setitem(PROFILES['gpt-sovits-v2pro'],'recommended_characters',[99,150])
        body={'profession':'教育','purpose':'讲解','dataset_id':w['dataset_id'],'model_id':'gpt-sovits-v2pro'}
        preview=c.post('/api/script-plans/preview',json=body)
        assert preview.status_code==200,preview.text
        assert preview.json()['recommended_characters']==[45,75]
        assert c.post('/api/script-plans/preview',json={**body,'model_id':'voxcpm2'}).status_code==409


def test_legacy_voxcpm_intent_identity_is_unchanged_by_model_catalog():
    import hashlib
    from studio.planner import intent_id
    request=PlanRequest(profession='讲解员',purpose='口播')
    legacy=request.model_dump(exclude={'model_id','profile_id'});legacy['dataset_id']='synthetic-dataset'
    assert intent_id(request,'synthetic-dataset')==hashlib.sha256(json.dumps(legacy,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
