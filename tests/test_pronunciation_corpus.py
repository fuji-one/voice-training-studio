import hashlib,json,re
from types import SimpleNamespace

from fastapi.testclient import TestClient
from studio.app import Store,create_app
from studio.corpus import CATEGORIES,DEFAULT_CATEGORIES,builtin,builtin_identifier,validate_segments,build_messages
from studio.planner import build_blueprint
from studio.script_api import PlanRequest


def test_pronunciation_material_has_context_and_separate_reading_hints():
    assert CATEGORIES.get('pronunciation')=='读音与语境'
    assert 'pronunciation' in DEFAULT_CATEGORIES
    rows=builtin(['pronunciation'])
    assert len(rows)==12
    parsed=validate_segments(rows,['pronunciation'],False)
    assert len({r['text_sha256'] for r in parsed})==12
    for row in rows:
        assert row['readings'] and len(row['spoken_text'])>=45
        assert not re.search(r'[A-Za-z0-9{}]',row['spoken_text'])
        assert '回听' in row['direction'] and '拼音' in row['direction']
    joined=''.join(row['spoken_text'] for row in rows)
    for pair in [('银行','行走'),('重新','重要'),('调整','语调'),('音乐','快乐'),('长大','长度'),('归还','还有'),('权利','权力'),('公式','公示')]:
        assert all(word in joined for word in pair)


def test_new_category_is_planned_without_asking_user_for_configuration(tmp_path):
    request=PlanRequest(profession='中文讲解员',purpose='讲解工具使用方法')
    store=Store(tmp_path);normal=build_blueprint(request,store)
    assert normal['category_allocation'].get('pronunciation',0)>=1
    weak=build_blueprint(request.model_copy(update={'weak_points':'多音字和同音字发音容易混淆'}),store)
    assert weak['category_allocation']['pronunciation']>normal['category_allocation']['pronunciation']
    assert weak['target_total_seconds']==normal['target_total_seconds']
    prepared=SimpleNamespace(**request.model_dump(),categories=list(normal['category_allocation']),count=normal['batch_count'],
        category_allocation=normal['category_allocation'],batch_index=normal['batch_index'],model_rules=normal['model_rules'])
    messages=build_messages(prepared)
    assert '多音字' in messages[0]['content'] and '拼音' in messages[0]['content']
    prompt=json.loads(messages[1]['content'])
    assert prompt['category_allocation']['pronunciation']>=1
    assert any(s['category']=='pronunciation' for s in prompt['reference_examples'])


def test_corpus_exposes_hints_without_changing_existing_identifiers(tmp_path):
    old=builtin(['numbers'])[0]
    expected=hashlib.sha256(json.dumps(['numbers',old['title'],old['original_text'],old['spoken_text']],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    assert builtin_identifier(old)==expected
    assert expected=='637033a0c5c16506d55c9ea30cac1ececd0e985d42c231520caeb7ebc4532c3f'
    with TestClient(create_app(tmp_path)) as client:
        client.headers['X-Studio-Request']='1'
        corpus=client.get('/api/corpus').json()
        assert len(corpus['segments'])==36
        assert len([s for s in corpus['segments'] if s['category']!='english'])==32
        segment=next(s for s in corpus['segments'] if s['category']=='pronunciation')
        task=client.post('/api/script-plans/builtin/segment',json={'builtin_id':segment['builtin_id']})
        assert task.status_code==200,task.text
        assert task.json()['segment']['readings']==segment['readings']
        assert task.json()['segment']['spoken_text']==segment['spoken_text']


def test_homophones_are_not_automatically_equated_and_readings_are_exported(tmp_path):
    from studio.audio_review import normalize_spoken
    assert normalize_spoken('权利')!=normalize_spoken('权力')
    assert normalize_spoken('公式')!=normalize_spoken('公示')
    with TestClient(create_app(tmp_path)) as client:
        client.headers['X-Studio-Request']='1'
        row=next(s for s in client.get('/api/corpus').json()['segments'] if s['title']=='银行与行走')
        task=client.post('/api/script-plans/builtin/segment',json={'builtin_id':row['builtin_id']}).json()
        text=client.get('/api/script-plans/'+task['plan_id']+'/export?format=txt').text
        assert 'háng' in text and 'xíng' in text and row['spoken_text'] in text
