"""Versioned model contracts. Recording defaults are product choices, not quality promises."""
from copy import deepcopy
import hashlib
import json
from typing import Literal

ModelId=Literal['voxcpm2','gpt-sovits-v2pro','cosyvoice3']
PROFILE_VERSION='model-recording-v1'

PROFILES={
 'voxcpm2':dict(id='voxcpm2',name='VoxCPM2',family='voxcpm',base_model='openbmb/VoxCPM2',
   training_method='LoRA声音微调',training_sample_rate=16000,execution_available=True,
   target_seconds=1200,segment_seconds=20,recommended_characters=[60,100],accepted_characters=[45,125],
   artifact_kind='lora',tools=['FFmpeg','VoxCPM官方训练器','PyTorch/CUDA','AudioVAE','JSONL数据校验'],
   guidance=['保留连续的解释、转折和强调，语气写在录音提示中。','数字在朗读正文中按语境展开，区分年份、金额、百分比及编号。',
     '安排长短句、问句与自然停顿，不把术语拆成孤立词表。'],
   source='https://github.com/OpenBMB/VoxCPM/blob/main/conf/voxcpm_v2/voxcpm_finetune_lora.yaml'),
 'gpt-sovits-v2pro':dict(id='gpt-sovits-v2pro',name='GPT-SoVITS v2Pro',family='gpt-sovits',base_model='GPT-SoVITS/v2Pro',
   training_method='GPT与SoVITS两阶段微调',training_sample_rate=32000,execution_available=False,
   target_seconds=1200,segment_seconds=15,recommended_characters=[45,75],accepted_characters=[35,105],
   artifact_kind='paired-gpt-sovits',tools=['FFmpeg','中文文本前端/G2PW','中文RoBERTa','CN-HuBERT','语义提取器','GPT训练器','SoVITS训练器'],
   guidance=['较短的完整语句或两三句关联上下文，避免为了时长切断词语。','安排多音字与不同声调的自然句子，供中文文本前端与音频特征对齐。',
     '同一说话人保持录音条件一致；中英混读只在用户能准确朗读时安排。'],
   source='https://github.com/RVC-Boss/GPT-SoVITS/blob/main/webui.py'),
 'cosyvoice3':dict(id='cosyvoice3',name='CosyVoice3 · 0.5B',family='cosyvoice',base_model='FunAudioLLM/Fun-CosyVoice3-0.5B-2512',
   training_method='官方训练配方适配',training_sample_rate=24000,execution_available=False,
   target_seconds=1200,segment_seconds=20,recommended_characters=[60,100],accepted_characters=[45,125],
   artifact_kind='cosyvoice-checkpoints',tools=['FFmpeg/SoX','说话人嵌入提取','语音token提取','Parquet打包','PyTorch分布式训练器'],
   guidance=['自然的说明、提问和强调分场景录制，保持真实语气而非刻意夸张。','表达提示与实际读出的字句分开保存。',
     '正文不包含endofprompt等控制标记；指令前缀属于适配器处理，不让用户读出来。'],
   source='https://github.com/FunAudioLLM/CosyVoice/blob/main/examples/libritts/cosyvoice3/run.sh'),
}

def model_profile(ident='voxcpm2'):
    if ident not in PROFILES:raise ValueError('请选择支持的一个模型版本。')
    value=deepcopy(PROFILES[ident]);value.update(version=PROFILE_VERSION,experiment_count=3,gpu_verified=False,
        data_export_available=True,environment_prepare_available=ident=='voxcpm2',
        status='可进行环境检查与试训，真实GPU待验收' if ident=='voxcpm2' else '录音规划与数据导出可用；自动训练尚未接入',
        policy_basis='录音时长与长度是产品起步值，不是官方最低要求；以实际录音和训练验收为准。')
    return value

def recording_rules(profile):
    return dict(model_id=profile['id'],profile_version=profile['version'],model_name=profile['name'],
        training_method=profile['training_method'],recommended_characters=profile['recommended_characters'],
        segment_seconds=profile['segment_seconds'],guidance=profile['guidance'],
        shared_coverage=['声母韵母与声调的自然句子','行业应用场景','长短句与问句','数字单位与专业名词','自然强调和节奏'],
        limitations='未经实测不能断言模型薄弱项；不宣称补录能保证修复发音或情绪。')

def profile_fingerprint(profile):
    return hashlib.sha256(json.dumps(profile,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def profile_for_request(request,store):
    ident=getattr(request,'model_id','voxcpm2')
    if request.dataset_id:
        project=next((w for w in store.all('workflows') if w['dataset_id']==request.dataset_id),None)
        if project:
            pinned=project.get('model_profile') or model_profile(project.get('model_id','voxcpm2'))
            if pinned['id']!=ident and 'model_id' in request.model_fields_set:raise ValueError('这个声音用途已固定模型，请新建用途选择其他模型。')
            return deepcopy(pinned)
    return model_profile(ident)
