import array
import hashlib
import io
import math
import struct
import wave

import pytest
from fastapi.testclient import TestClient
from studio.app import create_app
from studio.model_profiles import model_profile
from tests.test_workflow import HEADERS


@pytest.mark.parametrize('ident,rate',[('gpt-sovits-v2pro',32000),('cosyvoice3',24000)])
def test_export_uses_original_high_rate_audio_not_the_16k_asr_copy(tmp_path,ident,rate):
    from studio.model_data import export_model_data
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS);store=c.app.state.store
        ds=c.post('/api/datasets',json={'name':'synthetic'}).json()['id']
        raw=io.BytesIO()
        with wave.open(raw,'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'))
            w.writeframes(b''.join(struct.pack('<h',int(4000*math.sin(2*math.pi*10000*i/48000))) for i in range(3*48000)))
        source=c.post('/api/datasets/'+ds+'/sources',files={'audio':('high-rate.wav',raw.getvalue())}).json()
        candidate=c.post('/api/sources/'+source['id']+'/candidates',json={'start':0,'end':3,'text':'合成音频测试。'}).json()
        clip=store.get('clips',candidate['id'])
        snapshot={'id':'synthetic','revision':'synthetic','rows':[{**clip,'split':'train'}]}
        folder=tmp_path/'export'
        manifest=export_model_data(c.app,store,snapshot,model_profile(ident),folder)
        with wave.open(str(folder/'audio'/('sample-'+clip['id']+'.wav')),'rb') as w:
            assert w.getframerate()==rate
            values=array.array('h',w.readframes(w.getnframes()))
        assert math.sqrt(sum(v*v for v in values)/len(values))>1500
        assert manifest['rows'][0]['origin']=='original_source'
        assert manifest['rows'][0]['original_sha256']==hashlib.sha256(raw.getvalue()).hexdigest()
        assert manifest['warnings']==[]
        assert (folder/('train.list' if ident=='gpt-sovits-v2pro' else 'train/wav.scp')).is_file()


def test_unsupported_engine_is_not_launched_through_voxcpm(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        w=c.post('/api/workflows',json={'industry':'教育','purpose':'课堂讲解','model_id':'cosyvoice3'},headers={'Idempotency-Key':'synthetic-block-engine'}).json()
        result=c.post('/api/workflows/'+w['id']+'/preflight')
        assert result.status_code==200 and result.json()['status']=='adapter_pending'
        assert c.post('/api/workflows/'+w['id']+'/train').status_code==409
        assert c.get('/api/campaigns').json()==[]


def test_model_data_package_download_and_raw_integrity_guard(tmp_path,monkeypatch):
    import json,zipfile
    from tests.test_guided_workflow import ready_audio,source,wait_check
    text='二零二六年，我们先检查输入，再确认输出结果。'
    monkeypatch.setattr('studio.audio_review.transcribe',lambda *a:{'text':text,'segments':[],'latency_ms':1})
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS);store=c.app.state.store
        w=c.post('/api/workflows',json={'industry':'教育','purpose':'中文讲解','model_id':'gpt-sovits-v2pro'},headers={'Idempotency-Key':'synthetic-data-package'}).json()
        ready_audio(c,text)
        for index,hz in enumerate([220,330]):
            recording,_=source(c,w,text,hz=hz,index=index)
            job=c.post('/api/workflows/'+w['id']+'/recordings',json={'source_id':recording['id']}).json()
            assert wait_check(c,job['id'])['status']=='accepted'
        course=store.new('courses',status='completed');row=store.get('workflows',w['id']);row['course_id']=course['id'];store.put('workflows',row)
        result=c.post('/api/workflows/'+w['id']+'/data-package');assert result.status_code==200,result.text
        assert result.json()['warnings']  # 16k originals are accurately flagged for the 32k target.
        download=c.get(result.json()['download_url']);assert download.status_code==200
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            assert 'train.list' in archive.namelist() and 'val.list' in archive.namelist()
            manifest=json.loads(archive.read('dataset.json'));assert manifest['model_profile']['id']=='gpt-sovits-v2pro'
            assert manifest['feature_extraction_completed'] is False
        raw=c.app.state.intake.path(store.get('sources',recording['id']),original=True);raw.write_bytes(b'changed')
        assert c.post('/api/workflows/'+w['id']+'/data-package').status_code==409
