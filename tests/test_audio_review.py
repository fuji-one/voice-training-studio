import json

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app
from tests.test_intake import dataset, upload
from tests.test_workflow import HEADERS, tone


@pytest.fixture
def setup(tmp_path, monkeypatch):
    transcript = {'text': '二零二六年，我们先介绍神经网络。'}
    calls = []
    def transcribe(profile, key, audio):
        calls.append((profile, key, audio))
        return {'text': transcript['text'], 'segments': [], 'latency_ms': 1}
    monkeypatch.setattr('studio.audio_review.transcribe', transcribe)
    with TestClient(create_app(tmp_path)) as client:
        client.headers.update(HEADERS)
        yield client, transcript, calls


def ready_profile(client):
    p = client.post('/api/audio-profiles', json=dict(name='Synthetic audio', base_url='http://localhost/v1',
        model='mock-asr', protocol='transcriptions', api_key='synthetic-audio-key', timeout=5)).json()
    r = client.post('/api/audio-profiles/'+p['id']+'/test', data={'expected_text': '二零二六年，我们先介绍神经网络。'},
        files={'audio': ('known.wav', tone())})
    assert r.status_code == 200, r.text
    assert r.json()['matched'] is True
    return p


def candidate(client, text, hz=220):
    ds = dataset(client)
    s = upload(client, ds, tone(hz)).json()
    r = client.post('/api/sources/'+s['id']+'/candidates', json={'start': 0, 'end': 3, 'text': text})
    assert r.status_code == 200, r.text
    return r.json()


def test_review_display_status_reuses_evidence_and_does_not_keep_changed_text_green(setup):
    c,transcript,calls=setup;ready_profile(c)
    clip=candidate(c,transcript['text']);ident=clip['id']
    review=c.post('/api/clips/'+ident+'/check').json()
    accepted=c.post('/api/clips/'+ident+'/resolve',json={'review_id':review['id'],'decision':'keep_expected'})
    assert accepted.status_code==200,accepted.text
    count=len(calls);path='/api/datasets/'+clip['dataset_id']+'/reviews'
    assert c.get(path).json()[0]['current_recording_state']=='accepted'
    row=c.app.state.store.get('clips',ident);row['text']='这是修改后的正文，需要重新核对。';c.app.state.store.put('clips',row)
    assert c.get(path).json()[0]['current_recording_state']=='stale'
    assert len(calls)==count


def test_audio_test_sends_real_audio_and_keeps_keys_off_disk(setup):
    c, _, calls = setup
    p = ready_profile(c)
    assert calls[0][2] == tone() and calls[0][1] == 'synthetic-audio-key'
    profiles = c.get('/api/audio-profiles').json()
    assert profiles[0]['test_status'] == 'passed' and profiles[0]['has_key']
    assert 'synthetic-audio-key' not in json.dumps(profiles)
    for path in c.app.state.store.root.rglob('*'):
        if path.is_file():
            assert b'synthetic-audio-key' not in path.read_bytes()
    assert c.get('/api/api-profiles').json() == []
    c.post('/api/audio-profiles/'+p['id']+'/disconnect')
    clip = candidate(c, '测试文字。')
    assert c.post('/api/clips/'+clip['id']+'/check').status_code == 409


def test_difference_needs_confirmation_and_real_spoken_text_can_be_adopted(setup):
    c, text, calls = setup
    ready_profile(c)
    text['text'] = '这次我们读取文章，再检查当前的设置。'
    clip = candidate(c, '这次我们读取文案，再检查当时的设置。')
    result = c.post('/api/clips/'+clip['id']+'/check')
    assert result.status_code == 200, result.text
    row = result.json()
    assert row['status'] == 'needs_confirmation' and len(row['differences']) == 2
    assert row['segments'] == [] and row['timestamp_source'] == 'unavailable'
    assert 'expected_text' not in calls[-1][0]  # no answer in ASR input
    edit = dict(text=clip['text'], source_group=clip['source_group'], split='train', status='approved')
    assert c.patch('/api/clips/'+clip['id'], json=edit).status_code == 409
    r = c.post('/api/clips/'+clip['id']+'/resolve', json={'decision': 'use_transcript', 'review_id': row['id']})
    assert r.status_code == 200, r.text
    assert r.json()['text'] == text['text'] and r.json()['status'] == 'approved'
    edit['text'] = '之后又修改了文字。'
    assert c.patch('/api/clips/'+clip['id'], json=edit).status_code == 409


def test_audio_connection_can_be_tested_with_a_previously_recorded_source(setup):
    c,_,calls=setup;ds=dataset(c);s=upload(c,ds,tone()).json()
    p=c.post('/api/audio-profiles',json=dict(name='Existing take',base_url='http://localhost/v1',
        model='mock-asr',api_key='synthetic-audio-key',timeout=5)).json()
    result=c.post('/api/audio-profiles/'+p['id']+'/test',data={'expected_text':'二零二六年，我们先介绍神经网络。','source_id':s['id']})
    assert result.status_code==200,result.text
    assert result.json()['matched'] is True and calls[-1][2]==tone()


def test_normalizes_numbers_without_confusing_year_and_amount():
    from studio.audio_review import normalize_spoken
    assert normalize_spoken('2026年预算2026元，增长15%，等待0.5秒。') == normalize_spoken(
        '二零二六年预算两千零二十六元，增长百分之十五，等待零点五秒。')
    assert normalize_spoken('2026年') != normalize_spoken('两千零二十六年')
    assert normalize_spoken('API') == normalize_spoken('A P I')


def test_match_is_recorded_but_manual_text_change_invalidates_review(setup):
    c, text, _ = setup
    ready_profile(c)
    clip = candidate(c, text['text'])
    review = c.post('/api/clips/'+clip['id']+'/check').json()
    assert review['status'] == 'checked'
    r = c.post('/api/clips/'+clip['id']+'/resolve', json={'decision': 'keep_expected', 'review_id': review['id']})
    assert r.json()['status'] == 'approved'
    edit = dict(text='现在改成另一句。', source_group=clip['source_group'], split='train', status='review')
    assert c.patch('/api/clips/'+clip['id'], json=edit).status_code == 200
    assert c.post('/api/clips/'+clip['id']+'/resolve', json={'decision': 'use_transcript', 'review_id': review['id']}).status_code == 409


def test_latest_take_excludes_previous_take_without_overwriting_raw_recordings(setup):
    from tests.test_scripts import request
    c, text, _ = setup
    ready_profile(c)
    plan = c.post('/api/script-plans/builtin', json=request()).json()
    seg = plan['segments'][0]
    text['text'] = seg['spoken_text']
    c.patch(f"/api/script-plans/{plan['id']}/segments/{seg['id']}", json={
        'spoken_text': seg['spoken_text'], 'direction': seg['direction'], 'review_status': 'confirmed'})
    ids = []
    for hz in [220, 330]:
        source = upload(c, plan['request']['dataset_id'], tone(hz), plan_id=plan['id'], segment_id=seg['id']).json()
        clip = c.post('/api/sources/'+source['id']+'/candidates', json={'start': 0, 'end': 3}).json()
        review = c.post('/api/clips/'+clip['id']+'/check').json()
        r = c.post('/api/clips/'+clip['id']+'/resolve', json={'decision': 'keep_expected', 'review_id': review['id']})
        assert r.status_code == 200, r.text
        ids.append(clip['id'])
    clips = {r['id']: r for r in c.get('/api/state').json()['clips']}
    assert clips[ids[0]]['status'] == 'excluded' and clips[ids[1]]['status'] == 'approved'
    assert len(c.get('/api/datasets/'+plan['request']['dataset_id']+'/sources').json()) == 2


def test_changing_source_mapping_invalidates_existing_candidate_proof(setup):
    from tests.test_scripts import request
    c, text, _ = setup
    ready_profile(c)
    plan = c.post('/api/script-plans/builtin', json=request()).json()
    first, second = plan['segments'][:2]
    for seg in [first, second]:
        c.patch(f"/api/script-plans/{plan['id']}/segments/{seg['id']}", json={
            'spoken_text': seg['spoken_text'], 'direction': seg['direction'], 'review_status': 'confirmed'})
    source = upload(c, plan['request']['dataset_id'], plan_id=plan['id'], segment_id=first['id']).json()
    clip = c.post('/api/sources/'+source['id']+'/candidates', json={'start': 0, 'end': 3}).json()
    text['text'] = first['spoken_text']
    review = c.post('/api/clips/'+clip['id']+'/check').json()
    c.post('/api/clips/'+clip['id']+'/resolve', json={'decision': 'keep_expected', 'review_id': review['id']})
    c.patch('/api/sources/'+source['id']+'/mapping', json={'plan_id': plan['id'], 'segment_id': second['id']})
    actual = next(r for r in c.get('/api/state').json()['clips'] if r['id'] == clip['id'])
    assert actual['status'] == 'review' and actual['segment_id'] == second['id']
    assert c.post('/api/clips/'+clip['id']+'/resolve', json={'decision': 'use_transcript', 'review_id': review['id']}).status_code == 409


def test_silent_audio_and_upstream_failure_never_pass_as_checked(setup, monkeypatch):
    import io
    import wave
    from studio.providers import ProviderError
    c, text, _ = setup
    ready_profile(c)
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed')); w.writeframes(b'\0'*96000)
    s = upload(c, dataset(c), buf.getvalue()).json()
    clip = c.post('/api/sources/'+s['id']+'/candidates', json={'start': 0, 'end': 3, 'text': text['text']}).json()
    row = c.post('/api/clips/'+clip['id']+'/check').json()
    assert row['status'] == 'needs_confirmation' and row['warnings']
    def fail(*args): raise ProviderError('模拟接口中断')
    monkeypatch.setattr('studio.audio_review.transcribe', fail)
    assert c.post('/api/clips/'+clip['id']+'/check?force=true').status_code == 502
    assert all(r['status'] != 'approved' for r in c.get('/api/state').json()['clips'])


def test_combined_recording_can_link_each_context_range_to_a_different_task(setup):
    import io
    import wave
    from tests.test_scripts import request
    c,text,_=setup
    ready_profile(c)
    plan=c.post('/api/script-plans/builtin',json=request()).json()
    plan['segments'][1]['recording_role']='val'
    c.app.state.store.put('script_plans',plan)
    tasks=plan['segments'][:2]
    for seg in tasks:
        c.patch(f"/api/script-plans/{plan['id']}/segments/{seg['id']}",json={
            'spoken_text':seg['spoken_text'],'direction':seg['direction'],'review_status':'confirmed'})
    a,b=tone(),tone(330)
    out=io.BytesIO()
    with wave.open(out,'wb') as w:
        w.setparams((1,2,16000,0,'NONE','not compressed'));w.writeframes(a[44:]+b[44:])
    source=upload(c,plan['request']['dataset_id'],out.getvalue()).json()
    for i,task in enumerate(tasks):
        text['text']=task['spoken_text']
        r=c.post('/api/sources/'+source['id']+'/candidates',json={
            'start':i*3,'end':i*3+3,'plan_id':plan['id'],'segment_id':task['id']})
        assert r.status_code==200,r.text
        candidate=r.json()
        review=c.post('/api/clips/'+candidate['id']+'/check').json()
        r=c.post('/api/clips/'+candidate['id']+'/resolve',json={'decision':'keep_expected','review_id':review['id']})
        assert r.status_code==200,r.text
    accepted=[x for x in c.get('/api/state').json()['clips'] if x['status']=='approved']
    assert len(accepted)==2 and len({x['source_group'] for x in accepted})==1
    assert {x['split'] for x in accepted}=={'val'}  # keep the whole original source out of training
