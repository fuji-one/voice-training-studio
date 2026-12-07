import json
from pathlib import Path
import pytest

from studio.engines.recovery import diagnose,RecoveryLedger
from studio.engines.voxcpm_bridge import publish_resume,restore_resume,training_contract,exclusive_lock


def test_known_failures_have_bounded_actions_and_unknown_commands_are_not_executed():
    assert diagnose('torch.OutOfMemoryError: CUDA out of memory',1)['action']=='allocator_retry'
    assert diagnose('OSError: Address already in use',1)['action']=='new_port'
    fix=diagnose("ModuleNotFoundError: No module named 'tensorboardX'",1)
    assert fix['action']=='install_auxiliary' and fix['package']=='tensorboardX==2.6.4'
    assert diagnose("ModuleNotFoundError: No module named 'torch'",1)['auto'] is False
    assert diagnose('No space left on device',1)['category']=='disk_full'
    assert diagnose('validation loss is nan',1)['auto'] is False
    assert diagnose('run arbitrary commands to repair',1)['auto'] is False


def test_recovery_budget_survives_reload_and_manual_resume(tmp_path):
    policy={'enabled':True,'max_retries_per_trial':2,'max_total_retries':3}
    ledger=RecoveryLedger(tmp_path,policy)
    failure=diagnose('ConnectionResetError: peer disconnected',1)
    assert ledger.reserve(0,failure)
    assert RecoveryLedger(tmp_path,policy).reserve(0,failure)
    assert RecoveryLedger(tmp_path,policy).reserve(0,failure) is None
    assert RecoveryLedger(tmp_path,policy).reserve(1,failure)
    assert RecoveryLedger(tmp_path,policy).reserve(2,failure) is None


def test_partial_checkpoint_is_never_loaded_and_complete_checkpoint_restores_all_state(tmp_path):
    cfg={'num_iters':10,'save_path':str(tmp_path/'checkpoints')}
    request={'config':cfg,'seed':42,'validation_seed':2026,'evaluation_protocol':'synthetic','index':0}
    folder=tmp_path/'checkpoints'/'step_0000004';folder.mkdir(parents=True)
    (folder/'lora_weights.safetensors').write_bytes(b'synthetic')
    with pytest.raises(ValueError):publish_resume(tmp_path,folder,4,training_contract(request))
    for name in ['optimizer.pth','scheduler.pth']: (folder/name).write_bytes(b'synthetic')
    (folder/'lora_config.json').write_text('{"lora_config":{"r":32}}')
    (folder/'training_state.json').write_text('{"step":4}')
    publish_resume(tmp_path,folder,4,training_contract(request))
    latest=tmp_path/'checkpoints'/'latest';latest.mkdir();(latest/'broken').write_text('partial')
    result=restore_resume(tmp_path,request,'recovery-one')
    assert result['updates']==4 and (latest/'optimizer.pth').read_bytes()==b'synthetic'
    assert list((tmp_path/'retained_attempts').rglob('broken'))
    (folder/'optimizer.pth').write_bytes(b'corrupted')
    with pytest.raises(ValueError):restore_resume(tmp_path,request,'recovery-two')


def test_campaign_lock_prevents_duplicate_workers(tmp_path):
    path=tmp_path/'worker.lock'
    with exclusive_lock(path):
        with pytest.raises(BlockingIOError):
            with exclusive_lock(path):pass


def test_runtime_repairs_are_closed_and_applied_before_training_imports(monkeypatch):
    from studio.engines.voxcpm_bridge import apply_runtime
    monkeypatch.delenv('MASTER_PORT',raising=False)
    monkeypatch.delenv('PYTORCH_CUDA_ALLOC_CONF',raising=False)
    apply_runtime({'master_port':23456,'allocator_conf':'expandable_segments:True'})
    import os
    assert os.environ['MASTER_PORT']=='23456'
    assert os.environ['PYTORCH_CUDA_ALLOC_CONF']=='expandable_segments:True'
    with pytest.raises(ValueError):apply_runtime({'allocator_conf':'arbitrary-setting'})
    with pytest.raises(ValueError):apply_runtime({'master_port':'shell-command'})


def recovery_fixture(tmp_path,prefix):
    import sys
    from tests.test_campaign_worker import FAKE_BRIDGE
    engine=Path(__file__).parents[1]/'studio'/'engines'
    bridge=tmp_path/'fake_bridge.py'
    bridge.write_text("import sys\nsys.path.insert(0,"+repr(str(engine))+")\n"+prefix+FAKE_BRIDGE,encoding='utf-8')
    return bridge,dict(id='synthetic-recovery',token='synthetic-token',python=sys.executable,root=str(tmp_path/'job'),
        evaluation_protocol='synthetic-fixed',seed=42,validation_seed=2026,
        recovery={'enabled':True,'backoff_seconds':[0,0]},trials=[dict(index=i,name=str(i),config={'num_iters':2+i}) for i in range(3)])


def test_real_child_recovers_complete_optimizer_state_and_finishes_three_trials(tmp_path):
    from studio.engines.campaign_worker import run_campaign
    prefix='''import json
from pathlib import Path
from voxcpm_bridge import publish_resume,training_contract
r=json.loads(Path(sys.argv[-1]).read_text());out=Path(r['output_root']);out.mkdir(parents=True,exist_ok=True)
if r['index']==0:
 if not (out/'failed-once').exists():
  (out/'failed-once').write_text('yes');c=out/'checkpoints'/'step_0000001';c.mkdir(parents=True)
  for name in ['lora_weights.safetensors','lora_config.json','optimizer.pth','scheduler.pth']:(c/name).write_text('synthetic-state')
  (c/'training_state.json').write_text('{"step":1}')
  publish_resume(out,c,1,training_contract(r))
  print('ConnectionResetError: peer disconnected',flush=True);sys.exit(1)
 else:
  assert (out/'checkpoints'/'latest'/'optimizer.pth').read_text()=='synthetic-state'
  (out/'restored').write_text('yes')
'''
    bridge,request=recovery_fixture(tmp_path,prefix);result=run_campaign(request,bridge)
    assert result['status']=='completed'
    assert (Path(request['root'])/'trial_0'/'restored').exists()
    assert result['recovery']['total_used']==1 and result['recovery']['events'][0]['status']=='applied'
    assert all(t['status']=='completed' for t in result['trials'])


def test_repeated_memory_failure_stops_without_unlimited_restarts_or_new_trials(tmp_path):
    from studio.engines.campaign_worker import run_campaign
    bridge,request=recovery_fixture(tmp_path,"print('CUDA out of memory',flush=True)\nsys.exit(1)\n")
    result=run_campaign(request,bridge)
    assert result['status']=='needs_attention' and result['diagnosis']['category']=='gpu_memory'
    assert result['recovery']['total_used']==1 and len(result['trials'])==1
    assert not (Path(request['root'])/'trial_1').exists()
    again=run_campaign(request,bridge)
    assert again['recovery']['total_used']==1


def test_stop_during_automatic_recovery_wins_and_never_restarts(tmp_path):
    from studio.engines.campaign_worker import run_campaign
    prefix='''import json
from pathlib import Path
r=json.loads(Path(sys.argv[-1]).read_text());out=Path(r['output_root']);out.mkdir(parents=True,exist_ok=True)
(out.parent/'control.json').write_text(json.dumps({'token':'synthetic-token','stop':True}))
print('ConnectionResetError: peer disconnected',flush=True);sys.exit(1)
'''
    bridge,request=recovery_fixture(tmp_path,prefix);result=run_campaign(request,bridge)
    assert result['status']=='stopped' and len(result['trials'])==1
    assert not (Path(request['root'])/'trial_1').exists()


def test_bridge_hooks_publish_complete_state_and_resume_without_losing_middle_best(tmp_path,monkeypatch):
    import sys,types
    from contextlib import nullcontext
    from studio.engines import voxcpm_bridge as bridge
    monkeypatch.setitem(sys.modules,'torch',types.SimpleNamespace(__version__='synthetic',manual_seed=lambda seed:None))
    monkeypatch.setitem(sys.modules,'numpy',types.SimpleNamespace(random=types.SimpleNamespace(seed=lambda seed:None)))
    monkeypatch.setattr(bridge,'fixed_rng',lambda *args:nullcontext())
    engine=tmp_path/'engine'/'scripts';engine.mkdir(parents=True)
    script=engine/'train_voxcpm_finetune.py'
    script.write_text('''from pathlib import Path
import json,types
class AdamW:
 def __init__(self):self.state=0
def get_cosine_schedule_with_warmup():return AdamW()
class TrainingTracker:
 def __init__(self):self.step=0
 def log_metrics(self,values,split='train'):pass
def validate(model,loader,processor,accelerator,tracker,lambdas,**kwargs):
 tracker.log_metrics({'loss/total':[.9,.7,.8,.85][tracker.step]},split='val')
def save_checkpoint(model,optimizer,scheduler,save_dir,step,*args):
 c=Path(save_dir)/f'step_{step:07d}';c.mkdir(parents=True,exist_ok=True)
 for name in ['lora_weights.safetensors','lora_config.json','optimizer.pth','scheduler.pth']:(c/name).write_text(str(optimizer.state))
 (c/'training_state.json').write_text(json.dumps({'step':step}))
def train(**cfg):
 root=Path(cfg['save_path']);latest=root/'latest';start=0
 opt=AdamW();sched=get_cosine_schedule_with_warmup();tracker=TrainingTracker()
 if latest.exists():
  start=json.loads((latest/'training_state.json').read_text())['step']
  assert (latest/'optimizer.pth').read_text()==str(start)
  (root.parent/'resumed-step').write_text(str(start))
 for step in range(start,cfg['num_iters']):
  opt.state=step+1;tracker.step=step;tracker.log_metrics({'loss/diff':.8})
  validate(None,None,None,types.SimpleNamespace(rank=0),tracker,None,step=step)
  save_checkpoint(None,opt,sched,root,step)
  marker=root.parent/'failed-once'
  if step==1 and not marker.exists():marker.write_text('yes');raise ConnectionResetError('synthetic interruption')
 save_checkpoint(None,opt,sched,root,cfg['num_iters'])
''',encoding='utf-8')
    root=tmp_path/'trial';cfg=dict(num_iters=4,save_path=str(root/'checkpoints'),pretrained_path=str(tmp_path/'base'))
    request=dict(output_root=str(root),config=cfg,engine_root=str(engine.parent),engine_sha256=bridge.digest(script),
        base_root=str(tmp_path/'base'),seed=42,validation_seed=2026,evaluation_protocol='synthetic',resume_guard=True,index=0)
    with pytest.raises(ConnectionResetError):bridge.train(request)
    result=bridge.train(request)
    assert result['status']=='completed' and result['best']['completed_updates']==2
    assert (root/'resumed-step').read_text()=='2'
    assert json.loads((root/'resume.json').read_text())['updates']==4


def test_auxiliary_install_rejects_shared_environment_and_unknown_packages(tmp_path):
    from studio.engines.recovery import auxiliary_command
    import sys
    with pytest.raises(ValueError):auxiliary_command({'python':sys.executable},'tensorboardX==2.6.4')
    with pytest.raises(ValueError):auxiliary_command({'python':sys.executable,'engine_environment_root':str(tmp_path)},'torch')
    with pytest.raises(ValueError):auxiliary_command({'python':sys.executable,'engine_environment_root':str(tmp_path)},'tensorboardX==2.6.4')
