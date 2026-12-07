"""Standalone optional VoxCPM2 bridge. Invoked only in the selected engine environment.

Upstream implementation is imported from the user's prepared checkout, not bundled here.
"""
import argparse
import hashlib
import importlib.util
import inspect
import json
import math
import os
from pathlib import Path
import random
import re
import sys
import time
import unicodedata
import wave
from contextlib import contextmanager


@contextmanager
def exclusive_lock(path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as stream:
        if stream.tell()==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:raise BlockingIOError('已有相同任务进程正在运行。') from exc
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def atomic_json(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+'.partial')
    temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(path)


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def verify_checkpoint(root,manifest):
    root=Path(root).resolve()
    for relative,expected in manifest['files'].items():
        path=(root/relative).resolve()
        if not path.is_relative_to(root) or not path.is_file() or digest(path)!=expected:
            raise ValueError('检查点文件不完整或校验失败，不能作为候选模型。')
    return True


def training_contract(request):
    return hashlib.sha256(json.dumps({k:request.get(k) for k in ['config','seed','validation_seed','evaluation_protocol',
        'index','engine_sha256','base_files','data_files','model_id','torch_version']},sort_keys=True).encode()).hexdigest()


def publish_resume(root,checkpoint,updates,contract):
    root=Path(root).resolve();checkpoint=Path(checkpoint).resolve()
    if not checkpoint.is_relative_to(root) or checkpoint.name=='latest':raise ValueError('断点路径无效。')
    weight=next((name for name in ['lora_weights.safetensors','lora_weights.ckpt'] if (checkpoint/name).is_file()),None)
    names=[weight,'lora_config.json','optimizer.pth','scheduler.pth','training_state.json']
    if weight is None or any(not (checkpoint/name).resolve().is_relative_to(root) or not (checkpoint/name).is_file() or (checkpoint/name).stat().st_size==0 for name in names):raise ValueError('断点文件尚未保存完整。')
    if json.loads((checkpoint/'training_state.json').read_text(encoding='utf-8')).get('step')!=updates:raise ValueError('断点步数不一致。')
    manifest=dict(contract=contract,updates=updates,checkpoint=checkpoint.relative_to(root).as_posix(),
        files={p.relative_to(root).as_posix():digest(p) for p in (checkpoint/name for name in names)})
    atomic_json(root/'resume.json',manifest);return manifest


def restore_resume(root,request,event_id):
    import shutil
    root=Path(root).resolve();pointer=root/'resume.json';latest=root/'checkpoints'/'latest'
    if not pointer.exists():
        if any(p.exists() and any(p.iterdir()) for p in [root/'checkpoints',root/'best']):raise ValueError('现有断点缺少完整性证明。')
        return dict(mode='from_base',updates=0)
    manifest=json.loads(pointer.read_text(encoding='utf-8'))
    if manifest.get('contract')!=training_contract(request):raise ValueError('断点与本次实验的配置、数据或验证协议不同。')
    verify_checkpoint(root,manifest)
    checkpoint=(root/manifest['checkpoint']).resolve()
    if not checkpoint.is_relative_to(root):raise ValueError('断点不属于当前实验。')
    if not isinstance(manifest.get('updates'),int) or not 0<=manifest['updates']<=request['config']['num_iters']:raise ValueError('断点更新次数无效。')
    if json.loads((checkpoint/'training_state.json').read_text(encoding='utf-8')).get('step')!=manifest['updates']:raise ValueError('断点元数据无效。')
    files={Path(name).name:checksum for name,checksum in manifest['files'].items()}
    required={'lora_config.json','optimizer.pth','scheduler.pth','training_state.json'}
    if not required.issubset(files) or not ({'lora_weights.safetensors','lora_weights.ckpt'}&files.keys()) or len(files)!=5:
        raise ValueError('恢复断点缺少完整的训练状态。')
    if any((root/name).resolve().parent!=checkpoint for name in manifest['files']):raise ValueError('断点状态不属于同一个目录。')
    if not all((latest/name).is_file() and digest(latest/name)==checksum for name,checksum in files.items()):
        temporary=root/'checkpoints'/('restore-'+event_id)
        if not temporary.resolve().is_relative_to(root) or temporary.exists():raise ValueError('恢复暂存目录冲突。')
        temporary.mkdir(parents=True)
        for name in files:shutil.copyfile(checkpoint/name,temporary/name)
        if any(digest(temporary/name)!=checksum for name,checksum in files.items()):raise ValueError('断点复制校验失败。')
        retained=root/'retained_attempts'/event_id;retained.mkdir(parents=True,exist_ok=True)
        if latest.exists():latest.rename(retained/'previous-latest')
        try:temporary.rename(latest)
        except Exception:
            if (retained/'previous-latest').exists() and not latest.exists():(retained/'previous-latest').rename(latest)
            raise
    return dict(mode='verified_checkpoint',updates=manifest['updates'])


class BestCheckpoint:
    def __init__(self,root,protocol):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.protocol=protocol;self.best=None
        manifest=self.root/'best.json'
        if manifest.exists():
            self.best=json.loads(manifest.read_text(encoding='utf-8'))
            if self.best['protocol']!=protocol:raise ValueError('检查点验证协议不同，不能继续混合选模。')
            verify_checkpoint(self.root,self.best)

    def consider(self,loss,updates,save):
        if not math.isfinite(loss) or updates<1:raise ValueError('验证结果无效，已保留此前候选。')
        if self.best and loss>=self.best['loss']:return False
        folder=self.root/f'candidate_{updates:07d}';folder.mkdir(exist_ok=True)
        checkpoint=Path(save(folder)).resolve()
        if not checkpoint.is_relative_to(folder):raise ValueError('检查点路径不属于本实验。')
        weight=next((checkpoint/name for name in ['lora_weights.safetensors','lora_weights.ckpt'] if (checkpoint/name).is_file()),None)
        config=checkpoint/'lora_config.json'
        if weight is None or weight.stat().st_size==0 or not config.is_file():raise ValueError('未找到已保存的LoRA权重与配置。')
        files={p.relative_to(self.root).as_posix():digest(p) for p in [weight,config]}
        manifest=dict(loss=loss,completed_updates=updates,protocol=self.protocol,
                      checkpoint=checkpoint.relative_to(self.root).as_posix(),files=files)
        atomic_json(self.root/'best.json',manifest);self.best=manifest;return True


def normalize_tts_text(text):
    digits='零一二三四五六七八九'
    def integer(value):
        if len(value)>12:return ''.join(digits[int(c)] for c in value)
        n=int(value)
        if not n:return '零'
        def group(number):
            result='';pending=False
            for scale,unit in [(1000,'千'),(100,'百'),(10,'十'),(1,'')]:
                d,number=divmod(number,scale)
                if d:
                    if pending and result:result+='零'
                    result+=digits[d]+unit;pending=False
                elif result:pending=True
            return result
        result='';pending=False
        for scale,unit in [(10**8,'亿'),(10**4,'万'),(1,'')]:
            part,n=divmod(n,scale)
            if part:
                if result and (pending or part<1000):result+='零'
                result+=group(part)+unit;pending=False
            elif result:pending=True
        return result[1:] if result.startswith('一十') else result
    def number(value):
        sign='负' if value.startswith('-') else '';value=value.lstrip('-');whole,point,fraction=value.partition('.')
        return sign+integer(whole)+(('点'+''.join(digits[int(c)] for c in fraction)) if point else '')
    text=unicodedata.normalize('NFKC',text)
    # Preserve Chinese punctuation for prosody, unlike transcript-comparison normalization.
    text=text.replace(',','，').replace('!','！').replace('?','？')
    text=re.sub(r'(?<!\d)(\d{4})(?=年)',lambda m:''.join(digits[int(c)] for c in m[1]),text)
    text=re.sub(r'(-?\d+(?:\.\d+)?)%',lambda m:'百分之'+number(m[1]),text)
    return re.sub(r'-?\d+(?:\.\d+)?',lambda m:number(m[0]),text)


def emit(kind,**values):
    print('VOICE_STUDIO_EVENT '+json.dumps(dict(kind=kind,**values),ensure_ascii=False),flush=True)


def probe(request):
    result=dict(cuda_available=False,dependencies_ready=False,base_ready=False,engine_ready=False)
    engine=Path(request['engine_root'])/'scripts'/'train_voxcpm_finetune.py'
    if engine.is_file():result.update(engine_ready=True,engine_sha256=digest(engine))
    base=Path(request['base_root']);config=base/'config.json'
    if config.is_file():
        data=json.loads(config.read_text(encoding='utf-8'))
        weights=[p for p in base.iterdir() if p.is_file() and p.suffix in ['.safetensors','.bin','.pth']]
        result.update(base_ready=data.get('architecture','').lower()=='voxcpm2' and bool(weights),base_config_sha256=digest(config))
        if result['base_ready']:
            files={p.relative_to(base).as_posix():digest(p) for p in sorted(base.rglob('*'))
                   if p.is_file() and p.suffix in ['.json','.safetensors','.bin','.pth','.model']}
            result.update(base_files=files,base_manifest_sha256=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest())
    if importlib.util.find_spec('torch'):
        try:
            import torch
            result.update(torch_version=str(torch.__version__),cuda_available=torch.cuda.is_available())
            if result['cuda_available']:
                free,total=torch.cuda.mem_get_info();result.update(gpu_name=torch.cuda.get_device_name(),free_vram=free,total_vram=total,
                    bf16_supported=torch.cuda.is_bf16_supported())
            sys.path.insert(0,str(Path(request['engine_root'])/'src'))
            result['dependencies_ready']=all(importlib.util.find_spec(name) is not None for name in ['voxcpm','argbind','tensorboardX','transformers','safetensors'])
        except Exception:result['probe_error']='GPU或依赖检测未通过，请检查训练环境。'
    return result


@contextmanager
def fixed_rng(torch,seed):
    import numpy as np
    python_state=random.getstate();numpy_state=np.random.get_state();cpu=torch.get_rng_state()
    cuda=torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None
    try:
        random.seed(seed);np.random.seed(seed);torch.manual_seed(seed)
        if cuda is not None:torch.cuda.manual_seed_all(seed)
        yield
    finally:
        random.setstate(python_state);np.random.set_state(numpy_state);torch.set_rng_state(cpu)
        if cuda is not None:torch.cuda.set_rng_state_all(cuda)


def apply_runtime(runtime):
    if runtime.get('allocator_conf'):
        if runtime['allocator_conf']!='expandable_segments:True':raise ValueError('显存策略不在自动恢复清单。')
        os.environ['PYTORCH_CUDA_ALLOC_CONF']=runtime['allocator_conf']
    if runtime.get('master_port') is not None:
        port=runtime['master_port']
        if type(port) is not int or not 1024<=port<=65535:raise ValueError('训练通信端口无效。')
        os.environ['MASTER_PORT']=str(port)


def train(request):
    with exclusive_lock(Path(request['output_root'])/'training.lock'):return train_locked(request)


def train_locked(request):
    apply_runtime(request.get('runtime',{}))
    import torch
    import numpy as np
    if request.get('torch_version') and str(torch.__version__)!=request['torch_version']:raise ValueError('PyTorch版本发生变化，请重新检查环境。')
    torch.manual_seed(request['seed']);np.random.seed(request['seed']);random.seed(request['seed'])
    script=Path(request['engine_root'])/'scripts'/'train_voxcpm_finetune.py'
    if digest(script)!=request['engine_sha256']:raise ValueError('训练源码发生变化，请重新检查环境。')
    for relative,expected in request.get('base_files',{}).items():
        if digest(Path(request['base_root'])/relative)!=expected:raise ValueError('基座文件发生变化，请重新检查环境。')
    spec=importlib.util.spec_from_file_location('voice_studio_upstream_trainer',script)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    cfg=request['config'];output=Path(request['output_root']).resolve();output.mkdir(parents=True,exist_ok=True)
    contract=training_contract(request)
    if request.get('resume_guard'):restore_resume(output,request,'bridge-'+str(os.getpid()))
    best=BestCheckpoint(output/'best',request['evaluation_protocol']);captured={}
    original_optimizer=module.AdamW;original_scheduler=module.get_cosine_schedule_with_warmup
    original_tracker=module.TrainingTracker;original_validate=module.validate;original_save=module.save_checkpoint
    def optimizer(*args,**kwargs):captured['optimizer']=original_optimizer(*args,**kwargs);return captured['optimizer']
    def scheduler(*args,**kwargs):captured['scheduler']=original_scheduler(*args,**kwargs);return captured['scheduler']
    def tracker(*args,**kwargs):
        obj=original_tracker(*args,**kwargs);log=obj.log_metrics
        def metrics(values,split='train',**options):
            log(values,split=split,**options)
            if split=='train':
                captured['completed_updates']=int(obj.step)+1
                emit('train',completed_updates=captured['completed_updates'],metrics=values)
            elif split=='val':captured['validation_loss']=float(values['loss/total'])
        obj.log_metrics=metrics;return obj
    def validate(model,loader,processor,accelerator,tracker,lambdas,**kwargs):
        kwargs['writer']=None
        with fixed_rng(torch,request['validation_seed']):original_validate(model,loader,processor,accelerator,tracker,lambdas,**kwargs)
        if accelerator.rank!=0:return
        loss=captured.get('validation_loss');updates=int(kwargs.get('step',tracker.step))+1
        if loss is None or not math.isfinite(loss):raise ValueError('未获得有效验证损失，训练停止并保留已有候选。')
        def save_candidate(folder):
            original_save(model,captured['optimizer'],captured['scheduler'],folder,updates,cfg['pretrained_path'],'openbmb/VoxCPM2',True)
            if request.get('resume_guard'):publish_resume(output,folder/f'step_{updates:07d}',updates,contract)
            return folder/f'step_{updates:07d}'
        improved=best.consider(loss,updates,save_candidate)
        emit('validation',completed_updates=updates,loss=loss,protocol=request['evaluation_protocol'],improved=improved,best=best.best)
    def save(model,optimizer,scheduler,save_dir,step,*args,**kwargs):
        # Signal handlers can interrupt optimizer.step itself. Keep the last complete state.
        frame=inspect.currentframe().f_back
        if request.get('resume_guard') and frame.f_code.co_name=='_signal_handler':
            print('Stopping: retaining the last verified complete checkpoint.',flush=True);return
        completed=min(captured.get('completed_updates',int(step)),int(cfg['num_iters']))
        checkpoint=Path(save_dir)/f'step_{completed:07d}'
        if request.get('resume_guard') and checkpoint.exists():
            if not checkpoint.resolve().is_relative_to(output):raise ValueError('断点保存路径无效。')
            pointer=output/'resume.json'
            if pointer.exists():
                manifest=json.loads(pointer.read_text(encoding='utf-8'))
                if manifest['checkpoint']==checkpoint.resolve().relative_to(output).as_posix():
                    verify_checkpoint(output,manifest);return
            retained=output/'retained_attempts'/('partial-save-'+str(time.time_ns()))
            retained.mkdir(parents=True);checkpoint.rename(retained/checkpoint.name)
        result=original_save(model,optimizer,scheduler,save_dir,completed,*args,**kwargs)
        if request.get('resume_guard'):publish_resume(output,checkpoint,completed,contract)
        return result
    module.AdamW=optimizer;module.get_cosine_schedule_with_warmup=scheduler;module.TrainingTracker=tracker
    module.validate=validate;module.save_checkpoint=save
    module.train(**cfg)
    if not best.best:raise ValueError('训练没有生成已保存的验证候选。')
    verify_checkpoint(best.root,best.best)
    result=dict(best=best.best,status='completed',updates=cfg['num_iters'])
    atomic_json(output/'result.json',result);emit('completed',**result);return result


def infer(request):
    import numpy as np
    import torch
    for relative,expected in request.get('base_files',{}).items():
        if digest(Path(request['base_root'])/relative)!=expected:raise ValueError('基座文件与训练时不同，不能生成可比较试听。')
    sys.path.insert(0,str(Path(request['engine_root'])/'src'))
    from voxcpm import VoxCPM
    model=VoxCPM.from_pretrained(request['base_root'],load_denoiser=False,optimize=False,device='cuda',
                               local_files_only=True,lora_weights_path=request['checkpoint'])
    text=normalize_tts_text(request['text'])
    sentences=re.findall(r'[^。！？!?]+[。！？!?]?',text)
    pieces=[];part=''
    for sentence in sentences:
        if part and len(part)+len(sentence)>110:pieces.append(part);part=''
        part+=sentence
    if part:pieces.append(part)
    audio=[]
    for index,piece in enumerate(pieces):
        seed=request['seed']+index;torch.manual_seed(seed);np.random.seed(seed);random.seed(seed)
        values=model.generate(text=piece,prompt_wav_path=request['reference_wav'],prompt_text=request['reference_text'],
            cfg_value=request['cfg'],inference_timesteps=request['inference_steps'],normalize=False,denoise=False,seed=seed)
        values=np.asarray(values,dtype=np.float32).reshape(-1)
        if not len(values) or not np.isfinite(values).all():raise ValueError('生成了无效音频。')
        if audio:audio.append(np.zeros(int(48000*.18),dtype=np.float32))
        audio.append(values)
    result=np.concatenate(audio)
    if not .5<=len(result)/48000<=300 or float(np.max(np.abs(result)))<.0001:raise ValueError('生成音频时长或音量异常。')
    output=Path(request['output_wav']);output.parent.mkdir(parents=True,exist_ok=True)
    with wave.open(str(output),'wb') as w:
        w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes((np.clip(result,-1,1)*32767).astype('<i2').tobytes())
    return dict(audio=str(output),spoken_text=text,sample_rate=48000,sha256=digest(output))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['probe','train','infer'],required=True)
    parser.add_argument('--request',required=True);args=parser.parse_args()
    request=json.loads(Path(args.request).read_text(encoding='utf-8'))
    result={'probe':probe,'train':train,'infer':infer}[args.mode](request)
    if request.get('response_path'):atomic_json(request['response_path'],result)
    emit('result',result=result)


if __name__=='__main__':main()
