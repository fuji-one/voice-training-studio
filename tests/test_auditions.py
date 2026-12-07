import hashlib
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from studio.app import create_app
from studio.engines.voxcpm_bridge import atomic_json,digest
from tests.test_workflow import HEADERS,tone


def completed_audition(c):
    service=c.app.state.training_service;cfg=service['settings']();host=service['host_for'](cfg)
    snapshot=c.app.state.store.new('snapshots',revision='synthetic-data-revision',rows=[])
    preflight=c.app.state.store.new('preflights',plan={'version':'synthetic-policy'},probe={'base_config_sha256':'synthetic-base'})
    campaign=c.app.state.store.new('campaigns',workflow_id='synthetic-workflow',snapshot_id=snapshot['id'],
        preflight_id=preflight['id'],mode='training',token='campaign-token',environment=cfg,status='completed',progress={})
    trials=[]
    for index in range(3):
        folder=host.join('jobs',campaign['id'],f'trial_{index}','best','candidate',f'step_{index+1:07d}')
        host.write_bytes(folder+'/lora_weights.safetensors',b'synthetic-not-a-real-model-'+bytes([index]))
        host.write_json(folder+'/lora_config.json',{'base_model':'openbmb/VoxCPM2','lora_config':{'r':32}})
        best_root=host.join('jobs',campaign['id'],f'trial_{index}','best')
        from pathlib import Path
        files={p.relative_to(best_root).as_posix():digest(p) for p in Path(folder).iterdir()}
        best={'loss':.7+index*.01,'completed_updates':index+1,'protocol':'synthetic-protocol',
            'checkpoint':Path(folder).relative_to(best_root).as_posix(),'files':files}
        trials.append({'index':index,'name':'方案'+str(index),'status':'completed','best':best,'exit_code':0})
    host.write_json(host.join('jobs',campaign['id'],'status.json'),{'id':campaign['id'],'token':'campaign-token','status':'completed','trials':trials})
    host.write_bytes(host.join('jobs',campaign['id'],'reference.wav'),tone())
    campaign['reference']={'file':host.join('jobs',campaign['id'],'reference.wav'),'text':'合成测试参考','sha256':hashlib.sha256(tone()).hexdigest()}
    c.app.state.store.put('campaigns',campaign)
    audition=c.app.state.store.new('auditions',campaign_id=campaign['id'],environment=cfg,token='audition-token',
        text='同一句试听稿。',seed=42,cfg=2.,inference_steps=10,status='completed',selected_variant_id=None,
        variants=[{'id':'variant-'+str(i),'trial_index':i} for i in range(3)])
    from pathlib import Path
    bridge=Path(__file__).parents[1]/'studio/engines/voxcpm_bridge.py'
    host.put(bridge,host.join('auditions',audition['id'],'code','voxcpm_bridge.py'))
    audition['request']={'bridge_sha256':digest(bridge)};c.app.state.store.put('auditions',audition)
    host.write_json(host.join('auditions',audition['id'],'status.json'),{'id':audition['id'],'token':'audition-token',
        'status':'completed','variants':audition['variants']})
    return audition


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS);yield c


def test_chosen_candidate_not_global_minimum_loss_controls_export(client):
    audition=completed_audition(client)
    r=client.post('/api/auditions/'+audition['id']+'/select',json={'variant_id':'variant-2'})
    assert r.status_code==200,r.text
    prepared=client.post('/api/auditions/'+audition['id']+'/package')
    assert prepared.status_code==200,prepared.text
    archive=client.get(prepared.json()['download_url'])
    assert archive.status_code==200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert 'lora_weights.safetensors' in z.namelist() and 'reference.wav' in z.namelist()
        assert 'optimizer.pth' not in z.namelist()
        manifest=json.loads(z.read('manifest.json'))
        assert manifest['selected_variant_id']=='variant-2' and manifest['training']['trial_index']==2
        assert z.read('lora_weights.safetensors').endswith(bytes([2]))
        for name,checksum in manifest['files'].items():assert hashlib.sha256(z.read(name)).hexdigest()==checksum


def test_foreign_variant_and_unselected_export_are_rejected(client):
    audition=completed_audition(client)
    assert client.post('/api/auditions/'+audition['id']+'/select',json={'variant_id':'foreign'}).status_code==422
    assert client.post('/api/auditions/'+audition['id']+'/package').status_code==409
