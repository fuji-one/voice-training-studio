import hashlib
import json
from pathlib import Path
import sys

from studio.engines.campaign_worker import run_campaign


FAKE_BRIDGE='''import argparse,json,hashlib,time
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--mode');p.add_argument('--request');a=p.parse_args()
r=json.loads(Path(a.request).read_text());out=Path(r['output_root']);out.mkdir(parents=True,exist_ok=True)
with (out.parent/'order.txt').open('a') as f:f.write(str(r['index'])+'\\n')
steps=r['config']['num_iters'];middle=max(1,steps//2);checkpoint=out/'best'/'candidate'/('step_'+str(middle));checkpoint.mkdir(parents=True)
files={}
for name,body in [('lora_weights.safetensors',b'synthetic-not-a-real-model'),('lora_config.json',b'{"lora_config":{"r":32}}')]:
 path=checkpoint/name;path.write_bytes(body);files[path.relative_to(out/'best').as_posix()]=hashlib.sha256(body).hexdigest()
best={'loss':.6,'completed_updates':middle,'protocol':r['evaluation_protocol'],'checkpoint':checkpoint.relative_to(out/'best').as_posix(),'files':files}
(out/'best'/'best.json').write_text(json.dumps(best))
for step in range(1,steps+1):
 print('VOICE_STUDIO_EVENT '+json.dumps({'kind':'train','completed_updates':step,'metrics':{'loss/diff':.8}}),flush=True);time.sleep(.005)
(out/'result.json').write_text(json.dumps({'status':'completed','updates':steps,'best':best}))
'''


def test_real_subprocess_trials_run_sequentially_and_keep_each_saved_best(tmp_path):
    bridge=tmp_path/'fake_bridge.py';bridge.write_text(FAKE_BRIDGE)
    request={'id':'synthetic-campaign','token':'synthetic-token','python':sys.executable,'root':str(tmp_path/'campaign'),
      'engine_root':str(tmp_path),'base_root':str(tmp_path),'engine_sha256':'synthetic','seed':42,'validation_seed':2026,
      'evaluation_protocol':'synthetic-fixed-protocol','trials':[{'index':i,'name':name,'config':{'num_iters':steps}}
       for i,(name,steps) in enumerate([('轻量',2),('标准',4),('充分',6)])]}
    result=run_campaign(request,bridge=bridge)
    assert result['status']=='completed' and len(result['trials'])==3
    assert (tmp_path/'campaign'/'order.txt').read_text().splitlines()==['0','1','2']
    assert [r['best']['completed_updates'] for r in result['trials']]==[1,2,3]
    assert all(r['exit_code']==0 for r in result['trials'])
    resumed=run_campaign(request,bridge=bridge)
    assert resumed['status']=='completed'
    assert (tmp_path/'campaign'/'order.txt').read_text().splitlines()==['0','1','2']


def test_stop_before_first_trial_never_starts_fake_training(tmp_path):
    root=tmp_path/'campaign';root.mkdir()
    (root/'control.json').write_text(json.dumps({'token':'stop-token','stop':True}))
    result=run_campaign({'id':'stop-test','token':'stop-token','root':str(root),'trials':[],
                         'python':sys.executable})
    assert result['status']=='stopped' and not (root/'order.txt').exists()


def test_changed_frozen_data_stops_before_next_experiment(tmp_path):
    root=tmp_path/'campaign';root.mkdir();data=root/'data.txt';data.write_text('frozen')
    bridge=tmp_path/'fake_bridge.py';bridge.write_text(FAKE_BRIDGE+"\nif r['index']==0:(out.parent/'data.txt').write_text('changed')\n")
    request={'id':'synthetic-data-guard','token':'synthetic-token','python':sys.executable,'root':str(root),
        'evaluation_protocol':'synthetic-protocol','data_files':{'data.txt':hashlib.sha256(data.read_bytes()).hexdigest()},
        'trials':[{'index':i,'name':str(i),'config':{'num_iters':2+i}} for i in range(3)]}
    result=run_campaign(request,bridge=bridge)
    assert result['status']=='failed' and '冻结数据' in result['message']
    assert (root/'order.txt').read_text().splitlines()==['0']
