from fastapi.testclient import TestClient

from studio.app import Store,create_app
from studio.planner import build_blueprint,VERSION
from studio.script_api import PlanRequest


def test_model_policy_is_server_owned_and_responds_to_use_and_weakness(tmp_path):
    store=Store(tmp_path)
    normal=PlanRequest(profession='社区讲解员',purpose='日常生活介绍')
    baseline=build_blueprint(normal,store)
    assert baseline['model']=='VoxCPM2' and baseline['training_method']=='LoRA声音微调'
    assert baseline['version']==VERSION and baseline['batch_count']==12
    assert baseline['target_total_seconds']==1200
    assert 'english' not in baseline['category_allocation']
    weak=normal.model_copy(update={'weak_points':'年份、金额和百分比读得不好'})
    assert build_blueprint(weak,store)['category_allocation']['numbers']>baseline['category_allocation']['numbers']
    english=normal.model_copy(update={'include_english':True})
    assert build_blueprint(english,store)['category_allocation']['english']>=1
    with TestClient(create_app(tmp_path)) as client:
        client.headers['X-Studio-Request']='1'
        r=client.post('/api/script-plans/preview',json=normal.model_dump())
        assert r.status_code==200 and '_offline_candidates' not in r.json()
        assert client.post('/api/script-plans/preview',json={**normal.model_dump(),'count':999}).status_code==422
        assert client.post('/api/script-plans/preview',json={**normal.model_dump(),'categories':['numbers']}).status_code==422


def test_existing_audio_reduces_work_and_supplement_target_does_not_move(tmp_path):
    store=Store(tmp_path)
    dataset=store.new('datasets',name='My voice')
    store.new('clips',dataset_id=dataset['id'],status='approved',seconds=1190)
    request=PlanRequest(profession='讲解员',purpose='说明使用方法',dataset_id=dataset['id'])
    assert build_blueprint(request,store)['batch_count']==1
    store.new('clips',dataset_id=dataset['id'],status='approved',seconds=20)
    assert build_blueprint(request,store)['status']=='ready_for_evaluation'
    supplement=request.model_copy(update={'weak_points':'年份需要补充'})
    first=build_blueprint(supplement,store)
    assert first['target_total_seconds']==1510
    store.new('script_plans',request=supplement.model_dump(),segments=[],planning={k:v for k,v in first.items() if not k.startswith('_')})
    store.new('clips',dataset_id=dataset['id'],status='approved',seconds=100)
    next_plan=build_blueprint(supplement,store)
    assert next_plan['target_total_seconds']==1510
    assert next_plan['remaining_unplanned_seconds']==200


def test_offline_batches_are_unique_and_exhaustion_is_explicit(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        client.headers['X-Studio-Request']='1'
        request=dict(profession='讲解员',purpose='说明使用方法')
        batches=[]
        for _ in range(5):
            response=client.post('/api/script-plans/builtin',json=request)
            if response.status_code==409:break
            assert response.status_code==200,response.text
            batches.append(response.json())
        assert response.status_code==409 and '内置稿' in response.text
        texts=[s['spoken_text'] for p in batches for s in p['segments']]
        assert len(texts)==len(set(texts))==32
        assert len({p['request']['dataset_id'] for p in batches})==1


def test_pending_recording_tasks_reserve_budget(tmp_path):
    store=Store(tmp_path)
    dataset=store.new('datasets',name='Voice')
    request=PlanRequest(profession='讲解员',purpose='说明使用方法',dataset_id=dataset['id'])
    initial=build_blueprint(request,store)
    store.new('script_plans',request=request.model_dump(),planning={k:v for k,v in initial.items() if not k.startswith('_')},segments=[dict(id='task',category='common',
        spoken_text='这是一段等待用户录制并校对的练习内容。',review_status='pending',estimated_seconds=1200)])
    blueprint=build_blueprint(request,store)
    assert blueprint['status']=='record_pending' and blueprint['batch_count']==0
