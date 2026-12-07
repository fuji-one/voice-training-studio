"""Measured device advice; capacity estimates never substitute for an actual short training run."""
import math
import re

MODULES={
 'voxcpm2':['torch','torchaudio','torchcodec','transformers','datasets','argbind','safetensors','tensorboardX','voxcpm'],
 'gpt-sovits-v2pro':['torch','torchaudio','transformers','pytorch_lightning','librosa','soundfile'],
 'cosyvoice3':['torch','torchaudio','hyperpyyaml','onnxruntime','deepspeed','pyarrow','cosyvoice'],
}


def assess_machine(inventory,profile):
    checks=[];next_steps=[];environment=inventory.get('model_environment') or {}
    def check(ident,status,label,detail):checks.append(dict(id=ident,status=status,label=label,detail=detail))
    gpus=environment.get('gpus') if environment.get('cuda_available') else None
    gpus=gpus or inventory.get('gpus') or []
    hardware='candidate' if gpus else 'unknown' if inventory.get('gpu_query_status')=='error' or environment.get('probe_error') else 'unavailable'
    tight_voxcpm=False
    if gpus:
        first=gpus[0];description=first.get('name','GPU')
        check('gpu','passed','英伟达GPU',description)
        free=first.get('free_mib');total=first.get('total_mib')
        valid=lambda value:isinstance(value,(float,int)) and math.isfinite(value) and value>=0
        check('vram','warning' if not valid(free) or profile['id']=='voxcpm2' and free<8192 else 'passed','显存',
            (f'总显存{total/1024:.1f}GB，可用{free/1024:.1f}GB。是否足够仍需小步试训。' if valid(total) and valid(free) else '显存信息未完整取得，需要进一步检测。'))
        if profile['id']=='voxcpm2' and valid(free) and free<8192:next_steps.append('可用显存较紧，建议释放其他GPU任务，先用小批量试训；不要直接开始三次正式训练。')
        tight_voxcpm=profile['id']=='voxcpm2' and valid(free) and free<8192
        check('driver','passed' if first.get('driver_version') or environment.get('cuda_available') else 'unknown','GPU驱动',
              str(first.get('driver_version') or '驱动版本未完整取得，模型环境内将进一步验证CUDA。'))
        if profile['id']=='voxcpm2':
            cap=str(first.get('compute_capability') or '');known=re.fullmatch(r'(\d+)\.(\d+)',cap)
            bf16=environment.get('bf16_supported')
            if bf16 is False or (known and int(known[1])<8):
                hardware='unavailable';check('bf16','missing','当前训练方案的BF16支持','检测到的GPU不满足本软件当前VoxCPM2训练方案。')
            else:check('bf16','passed' if bf16 is True or known else 'unknown','BF16支持','正式训练前还会在模型环境内验证。')
    else:check('gpu','unknown' if hardware=='unknown' else 'missing','英伟达GPU','GPU或驱动未能检测；未据此认定机器没有安装显卡。')
    ram=inventory.get('ram_total_bytes');disk=inventory.get('disk_free_bytes')
    check('ram','warning' if ram and ram<12*1024**3 else 'passed' if ram else 'unknown','系统内存',f'{ram/1024**3:.1f}GB，预处理和训练占用仍需实际验证。' if ram else '未取得内存信息。')
    required_disk=3 if inventory.get('components_ready') else 20
    disk_low=isinstance(disk,(int,float)) and disk<required_disk*1024**3
    check('disk','missing' if disk_low else 'passed' if disk is not None else 'unknown','可用磁盘',
        (f'{disk/1024**3:.1f}GB；当前按软件预留{required_disk}GB检查，实际下载和检查点空间仍需核实。' if disk is not None else '未取得目标磁盘空间。'))
    python_ready=bool(environment.get('python_exists'))
    check('model_python','passed' if python_ready else 'missing','模型Python环境',environment.get('python_version') or '尚未准备所选模型的独立环境。')
    missing=[name for name in MODULES[profile['id']] if not environment.get('packages',{}).get(name)]
    check('dependencies','missing' if missing else 'passed','模型依赖','缺少：'+'、'.join(missing) if missing else '已发现所需模块，兼容性由实际试训进一步检查。')
    cuda=environment.get('cuda_available')
    torch_version=environment.get('torch_version') or environment.get('packages',{}).get('torch')
    check('torch_version','passed' if torch_version and torch_version!='source' else 'unknown','PyTorch版本',str(torch_version or '尚未取得模型环境版本。'))
    check('cuda','passed' if cuda is True else 'missing' if cuda is False else 'unknown','模型环境CUDA',
          'PyTorch可访问CUDA，构建版本：'+str(environment.get('torch_cuda_version') or '未取得') if cuda else '尚未确认模型环境可使用CUDA；Web服务缺PyTorch不等于设备无GPU。')
    components=bool(inventory.get('components_ready'))
    check('components','passed' if components else 'missing','基座与训练工具','已发现预期文件；训练前会进一步校验。' if components else '尚未准备完整的基座、辅助模型或训练工具。')
    compatible=True
    packages=environment.get('packages',{})
    versions=[re.match(r'^(\d+\.\d+\.\d+)',str(packages.get(name) or '')) for name in ['torch','torchaudio']]
    if all(versions) and versions[0][1]!=versions[1][1]:
        compatible=False;check('torch_audio_match','warning','PyTorch与音频库匹配','版本组合不同，请按所选模型配方调整并通过实际试训。')
    version=str(environment.get('python_version') or '')
    if python_ready and version:
        match=re.match(r'^(\d+)\.(\d+)',version)
        major,minor=map(int,match.groups()) if match else (0,0)
        compatible=compatible and ((major==3 and minor>=10) if profile['id']=='voxcpm2' else major==3 and (10<=minor<=12 if profile['id']=='gpt-sovits-v2pro' else minor==10))
        check('python_version','passed' if compatible else 'warning','Python版本匹配','满足当前方案参考范围。' if compatible else '与当前模型参考配方不一致，需调整或单独验证。')
    if profile['id']=='cosyvoice3' and inventory.get('os')!='Linux':
        compatible=False;check('platform','warning','训练平台','当前CosyVoice训练方案优先Linux，建议使用AutoDL/Linux。')
    setup=not python_ready or bool(missing) or cuda is not True or not components or not compatible or bool(environment.get('probe_error'))
    if profile['id']=='voxcpm2' and environment.get('bf16_supported') is not True:setup=True
    if hardware=='unavailable':status='needs_gpu';message='当前未满足所选方案的GPU微调条件，请检查GPU/驱动或使用AutoDL。'
    elif hardware=='unknown':status='needs_check';message='检测信息不足，暂不能判断GPU微调条件，请检查驱动与访问权限。'
    elif disk is None:status='needs_check';message='目标磁盘空间未能取得，请检查目录权限后重新检测。'
    elif disk_low:status='needs_resources';message='检测到可尝试微调的GPU，但目标磁盘空间不足。'
    elif tight_voxcpm:
        status='memory_constrained';message='当前VoxCPM2可用显存偏紧，建议优先使用AutoDL；不能仅凭显卡型号认定满足微调要求。'
        next_steps.insert(0,'可用显存低于本软件保守提醒值8GB。这不是官方最低要求，较小输入是否可训练需实际试训确认。')
    elif setup:status='needs_setup';message='检测到可尝试微调的GPU，还需要准备或调整所选模型的软件环境。'
    elif not profile['execution_available']:status='adapter_pending';message='设备信息已取得，但这个模型的自动训练执行器尚未接入。'
    else:status='needs_trial';message='配置初检通过；完成数据校对后，仍需通过独立小步试训才能正式训练。'
    if setup:next_steps.append('按所选模型准备Python、PyTorch/CUDA、基座与配套工具，再重新检测。')
    if not profile['execution_available']:next_steps.append('该模型目前支持数据准备与方案评估，自动训练执行器尚未接入。')
    next_steps.append('硬件初检不保证训练成功；正式训练前需验证冻结数据并完成小步试训。')
    return dict(status=status,message=message,hardware_status=hardware,adapter_available=profile['execution_available'],ready_for_training=False,
        model_id=profile['id'],model_name=profile['name'],checks=checks,next_steps=next_steps,inventory=inventory,policy_version='device-readiness-v1')
