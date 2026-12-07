"""API-to-worker flow with explicit synthetic speech/ASR/GPU fixtures, never real training."""
import hashlib
import io
import json
from pathlib import Path
import sys
import time
import wave
import zipfile

from fastapi.testclient import TestClient
from studio.app import create_app
from studio.corpus import builtin
from studio.engines.campaign_worker import run_campaign
from studio.engines import audition_worker
from studio.engines.voxcpm_bridge import digest
from studio.model_profiles import PROFILES
from tests.test_campaign_worker import FAKE_BRIDGE
from tests.test_scripts import add_profile
from tests.test_workflow import HEADERS,tone


def settle(c,path,done):
    for _ in range(300):
        value=c.get(path).json()
        if done(value):return value
        time.sleep(.01)
    raise AssertionError('Synthetic background flow did not settle')


def pcm_hash(audio):
    with wave.open(io.BytesIO(audio),'rb') as stream:return hashlib.sha256(stream.readframes(stream.getnframes())).hexdigest()


def test_complete_guided_flow_through_real_workers_and_portable_selected_package(tmp_path,monkeypatch):
    monkeypatch.setitem(PROFILES['voxcpm2'],'target_seconds',60)
    def chat(profile,key,messages,**options):
        if options.get('test'):return dict(content='{"status":"连接成功"}',latency_ms=1,usage={})
        prompt=json.loads(messages[1]['content']);rows=[]
        for category,count in prompt['category_allocation'].items():
            for index in range(count):
                row=dict(builtin([category])[index])
                while len(row['spoken_text'])<65:row['spoken_text']+='请保持自然语气，说明操作原因。'
                rows.append(row)
        return dict(content=json.dumps({'segments':rows},ensure_ascii=False),latency_ms=1,usage={})
    monkeypatch.setattr('studio.providers.chat',chat)
    expected={}
    def transcribe(profile,key,audio):return dict(text=expected[pcm_hash(audio)],segments=[],latency_ms=1)
    monkeypatch.setattr('studio.audio_review.transcribe',transcribe)
    fake=tmp_path/'controlled-engine';fake.mkdir();bridge=fake/'voxcpm_bridge.py'
    bridge.write_text('''import sys,json,hashlib,wave,struct,math
from pathlib import Path
if sys.argv[sys.argv.index('--mode')+1]=='infer':
 r=json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'));p=Path(r['output_wav'])
 p.parent.mkdir(parents=True,exist_ok=True)
 with wave.open(str(p),'wb') as w:
  w.setparams((1,2,48000,0,'NONE','not compressed'))
  w.writeframes(b''.join(struct.pack('<h',int(4000*math.sin(i*.03))) for i in range(48000)))
 Path(r['response_path']).write_text(json.dumps({'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'spoken_text':r['text']}),encoding='utf-8')
 sys.exit(0)
'''+FAKE_BRIDGE,encoding='utf-8')
    with TestClient(create_app(tmp_path/'workspace')) as c:
        c.headers.update(HEADERS)
        provider=add_profile(c,'http://localhost/v1');assert c.post('/api/api-profiles/'+provider['id']+'/test').status_code==200
        known=tone();expected[pcm_hash(known)]='用于连接测试的合成正文。'
        audio=c.post('/api/audio-profiles',json=dict(name='Synthetic ASR',base_url='http://localhost/v1',model='synthetic',protocol='transcriptions',api_key='synthetic-key',timeout=5)).json()
        assert c.post('/api/audio-profiles/'+audio['id']+'/test',data={'expected_text':expected[pcm_hash(known)]},files={'audio':('known.wav',known)}).status_code==200
        project=c.post('/api/workflows',json={'industry':'教育','purpose':'解释操作步骤'},headers={'Idempotency-Key':'synthetic-complete-flow'}).json()
        path='/api/workflows/'+project['id']
        project=settle(c,path,lambda p:p['stage']=='recording')
        assert len(project['segments'])==3
        for index,segment in enumerate(project['segments']):
            assert c.patch('/api/script-plans/'+segment['plan_id']+'/segments/'+segment['id'],json=dict(spoken_text=segment['spoken_text'],direction=segment['direction'],review_status='confirmed')).status_code==200
            recording=tone(330+index*110);expected[pcm_hash(recording)]=segment['spoken_text']
            source=c.post('/api/datasets/'+project['dataset_id']+'/sources',data=dict(plan_id=segment['plan_id'],segment_id=segment['id'],origin='folder',expected_text_sha256=segment['text_sha256']),files={'audio':('synthetic.wav',recording)}).json()
            assert c.post(path+'/recordings',json={'source_id':source['id']}).status_code==202
        project=settle(c,path,lambda p:p['stage']=='ready_to_train')
        assert project['accepted_count']==3
        frozen=c.post(path+'/freeze');assert frozen.status_code==200,frozen.text
        service=c.app.state.training_service;cfg=service['settings']();cfg['python']=sys.executable;c.app.state.store.put('engine_settings',cfg)
        trainer=Path(cfg['engine_root'])/'scripts/train_voxcpm_finetune.py';trainer.parent.mkdir(parents=True);trainer.write_text('# controlled test trainer')
        host=service['host_for'](cfg);requests=[]
        def launch(python,script,request_path,log,**options):
            request=host.read_json(request_path)
            if options.get('mode')=='probe':
                host.write_json(request['response_path'],dict(engine_ready=True,base_ready=True,dependencies_ready=True,cuda_available=True,bf16_supported=True,engine_sha256=digest(trainer),torch_version='synthetic',base_files={}))
                return 0
            requests.append(request)
            controlled={**request,'bridge_sha256':digest(bridge)}
            if Path(script).name=='campaign_worker.py':result=run_campaign(controlled,bridge)
            else:
                with monkeypatch.context() as scoped:
                    scoped.setattr(audition_worker,'__file__',str(fake/'audition_worker.py'))
                    result=audition_worker.run_audition(controlled)
            assert result['status']=='completed',result
            return 12345
        monkeypatch.setattr(host,'launch',launch)
        assert c.post(path+'/train').status_code==409
        dry=c.post(path+'/dry-run');assert dry.status_code==202,dry.text
        trained=c.post(path+'/train');assert trained.status_code==202,trained.text
        campaign=trained.json();assert campaign['status']=='completed'
        assert len(campaign['progress']['trials'])==3
        assert len({t['config']['pretrained_path'] for t in requests[-1]['trials']})==1
        again=c.post(path+'/train');assert again.json()['id']==campaign['id']
        audition=c.post('/api/campaigns/'+campaign['id']+'/auditions',json={'text':'这是一段统一的合成试听测试。'})
        assert audition.status_code==202,audition.text
        a=audition.json();assert a['status']=='completed' and a['progress']['completed_count']==3
        assert c.post('/api/auditions/'+a['id']+'/package').status_code==409
        selected=a['variants'][1]
        assert c.post('/api/auditions/'+a['id']+'/select',json={'variant_id':selected['id']}).status_code==200
        package=c.post('/api/auditions/'+a['id']+'/package');assert package.status_code==200,package.text
        payload=c.get(package.json()['download_url']);assert payload.status_code==200
        with zipfile.ZipFile(io.BytesIO(payload.content)) as archive:
            manifest=json.loads(archive.read('manifest.json'))
            assert manifest['selected_variant_id']==selected['id']
            assert manifest['experiment_contract']['count']==3
            for name,checksum in manifest['files'].items():assert hashlib.sha256(archive.read(name)).hexdigest()==checksum
            assert all(not Path(name).is_absolute() and '..' not in Path(name).parts for name in archive.namelist())
            for name in archive.namelist():
                if name.endswith(('.json','.txt')):assert str(tmp_path).encode() not in archive.read(name)
