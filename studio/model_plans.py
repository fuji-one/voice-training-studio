"""Server-owned model configuration proposals. A proposal never implies installed readiness."""
from copy import deepcopy
import hashlib
import json
import platform

VERSION='model-configuration-v1'
ENVIRONMENTS={
 'voxcpm2':dict(python='3.11',torch='>=2.5.0',torchaudio='与PyTorch匹配，>=2.5.0',cuda='按所选PyTorch CUDA构建与显卡驱动匹配',
    backend='PyTorch单卡LoRA',dependencies=['VoxCPM官方依赖','torchcodec','datasets>=3,<4','argbind','safetensors','tensorboardX','FFmpeg'],
    training_platform='Windows或Linux英伟达GPU环境，需小步试训',source='https://github.com/OpenBMB/VoxCPM/blob/main/pyproject.toml'),
 'gpt-sovits-v2pro':dict(python='3.10',torch='2.5.1',torchaudio='2.5.1',cuda='12.4（官方已测试参考组合）',
    backend='GPT与SoVITS分别训练',dependencies=['GPT-SoVITS对应版本依赖','FFmpeg','G2PW','中文RoBERTa','CN-HuBERT','语义提取与两阶段训练工具'],
    training_platform='Windows或Linux英伟达GPU环境',source='https://github.com/RVC-Boss/GPT-SoVITS/blob/main/README.md'),
 'cosyvoice3':dict(python='3.10',torch='2.3.1',torchaudio='2.3.1',cuda='12.1（当前官方依赖源的参考构建）',
    backend='官方torch_ddp配方；DeepSpeed按训练方案使用',dependencies=['CosyVoice递归子模块','HyperPyYAML','ONNX Runtime','DeepSpeed（Linux）','PyArrow','FFmpeg/SoX'],
    training_platform='优先Linux/AutoDL训练环境',source='https://github.com/FunAudioLLM/CosyVoice/blob/main/requirements.txt'),
}
DATA={
 'voxcpm2':dict(format='voxcpm-jsonl',label='音频与正文JSONL',stages=['原件保留','16kHz训练副本','JSONL校验','AudioVAE与文本处理','LoRA训练']),
 'gpt-sovits-v2pro':dict(format='gpt-sovits-list',label='说话人/语言/正文列表',stages=['原件保留','32kHz训练副本','文本前端与G2PW','中文RoBERTa','CN-HuBERT','语义提取','GPT与SoVITS两阶段训练']),
 'cosyvoice3':dict(format='cosyvoice-annotations',label='音频映射与说话人标注',stages=['原件保留','24kHz训练副本','说话人嵌入','语音token','Parquet数据打包','官方模型训练配方']),
}

def build_model_plan(profile):
    ident=profile['id'];environment=deepcopy(ENVIRONMENTS[ident]);data=deepcopy(DATA[ident])
    env=dict(local=dict(os=platform.system(),root_hint='.studio/engine' if ident=='voxcpm2' else '.studio/engines/'+ident,
                       recommendation='优先使用AutoDL/Linux' if ident=='cosyvoice3' and platform.system()!='Linux' else '本机GPU检查通过后可使用'),
        autodl=dict(os='Linux',root_hint='/root/autodl-tmp/voice-training-studio-engine' if ident=='voxcpm2' else '/root/autodl-tmp/voice-training-studio/engines/'+ident,
                    recommendation='连接实例后检查GPU、驱动、磁盘与组件'))
    result=dict(version=VERSION,model_id=ident,model_name=profile['name'],profile_version=profile['version'],
        status='planned',environment_verified=False,
        recording=dict(target_seconds=profile['target_seconds'],segment_seconds=profile['segment_seconds'],
            recommended_characters=profile['recommended_characters'],training_sample_rate=profile['training_sample_rate'],
            actual_spoken_text_required=True,english_optional=True,context_preserved=True),
        data=data,environment=environment,environments=env,
        experiments=dict(count=3,initialization='same_pretrained_base',data='same_frozen_revision',outputs='independent',
            budgets=['轻量','标准','充分'],selection='用户同稿试听选择'),
        capabilities=dict(auto_install=profile['environment_prepare_available'],auto_train=profile['execution_available'],gpu_verified=profile['gpu_verified']),
        checks=['显卡与驱动/CUDA兼容','Python及PyTorch依赖一致性','基座与辅助模型完整性','可用显存与磁盘','数据格式、来源隔离与校对','独立小步试训'],
        basis='配置方案参考当前官方说明；未代表环境已安装或通过本软件验收。录音时长为产品起步值。',
        sources=[profile['source'],environment['source']])
    result['fingerprint']=hashlib.sha256(json.dumps(result,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return result
