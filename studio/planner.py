"""Versioned product policy for VoxCPM2 LoRA recording preparation.

These are starting workflow defaults, not an official data minimum or an
accuracy guarantee. The engine determines the plan; the LLM only writes text.
"""
from collections import Counter
import hashlib
import json
import math
from fastapi import HTTPException

from .corpus import builtin,clean
from .model_profiles import profile_for_request,recording_rules

VERSION='voxcpm2-lora-recording-v2-pronunciation'
TARGET_SECONDS=20*60
SUPPLEMENT_SECONDS=5*60
SECONDS_PER_SEGMENT=20
MAX_BATCH=12


def intent_id(request,dataset_id):
    values=request.model_dump(exclude={'profile_id'})
    if values.get('model_id')=='voxcpm2':values.pop('model_id',None) # preserve pre-catalog VoxCPM2 intents
    values['dataset_id']=dataset_id
    return hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def allocate(count,weights,caps=None):
    caps=caps or {key:count for key in weights}
    result={key:0 for key in weights if caps.get(key,0)>0}
    # First cover the most underrepresented categories, then follow target shares.
    for key in sorted(result,key=lambda k:weights[k],reverse=True)[:count]:result[key]+=1
    while sum(result.values())<count:
        candidates=[k for k in result if result[k]<caps[k]]
        if not candidates:break
        key=max(candidates,key=lambda k:weights[k]/(result[k]+1))
        result[key]+=1
    return {k:v for k,v in result.items() if v}


def build_blueprint(request,store,*,offline=False):
    try:profile=profile_for_request(request,store)
    except ValueError as exc:raise HTTPException(409,str(exc))
    request=request.model_copy(update={'model_id':profile['id']})
    target_seconds=profile['target_seconds'];segment_seconds=profile['segment_seconds']
    datasets=store.all('datasets')
    dataset=store.get('datasets',request.dataset_id) if request.dataset_id else (datasets[-1] if datasets else None)
    dataset_id=dataset['id'] if dataset else None
    identity=intent_id(request,dataset_id)
    plans=[p for p in store.all('script_plans') if p['request'].get('dataset_id')==dataset_id]
    accepted=[c for c in store.all('clips') if c['dataset_id']==dataset_id and c['status']=='approved']
    accepted_seconds=sum(c['seconds'] for c in accepted)
    completed={(c.get('plan_id'),c.get('segment_id')) for c in accepted}
    accepted_by_category=Counter()
    known={(p['id'],s['id']):s for p in plans for s in p['segments']}
    for clip in accepted:
        item=known.get((clip.get('plan_id'),clip.get('segment_id')))
        if item:accepted_by_category[item['category']]+=clip['seconds']
    prior=next((p['planning'] for p in reversed(plans) if p.get('planning',{}).get('intent_id')==identity),None)
    supplement=bool(request.weak_points.strip()) and accepted_seconds>=target_seconds
    target=prior['target_total_seconds'] if prior else (accepted_seconds+SUPPLEMENT_SECONDS if supplement else target_seconds)
    weights=dict(common=.30,expression=.25,numbers=.20,terms=.15,symbols=.10,pronunciation=.15)
    reasons=[f"使用{profile['name']}的中文录音起步方案；每段保留完整句子和上下文。"]
    context=(request.profession+' '+request.purpose).lower()
    if any(word in context for word in ['ai','人工智能','软件','科技','编程','工程']):
        weights['terms']+=.15
        reasons.append('用途涉及技术讲解，增加中文专业名词及解释场景。')
    if any(word in context for word in ['财经','金融','会计','财务','数据','报表','数学']):
        weights['numbers']+=.2;weights['symbols']+=.1
        reasons.append('用途经常涉及数值，增加金额、比例、单位和符号的语境。')
    weak=request.weak_points.lower()
    mappings={'numbers':['数字','年份','金额','百分比','日期','小数'],
              'symbols':['符号','版本号','编号','单位'],
              'expression':['平','情绪','语气','提问','重音','节奏'],
              'terms':['术语','名词','专业'], 'common':['常用语','开头','转折','口播'],
              'pronunciation':['多音字','同音字','同音词','读音','发音','声调','变调','平翘舌','前后鼻音']}
    for key,words in mappings.items():
        if any(word in weak for word in words):
            weights[key]+=.35
            reasons.append('根据你描述的待改善之处，增加对应练习；这不是自动音频诊断。')
    if request.include_english:
        weights['english']=sum(weights.values())*.08/.92
        reasons.append('已允许英语，仅安排少量中英混读，读不准仍可跳过。')
    else:reasons.append('跳过英语，技术缩写优先使用中文全称。')
    if accepted_seconds>sum(accepted_by_category.values()):
        reasons.append('已有部分录音未关联语料类别，时长已计入；不能据此断定具体类别已覆盖。')
    total=sum(weights.values());weights={k:v/total for k,v in weights.items()}
    # Pending tasks reserve recording work so repeated clicks do not create an unbounded course.
    pending_by_category=Counter();pending_seconds=0
    for plan in plans:
        if plan.get('planning',{}).get('intent_id')!=identity:continue
        for item in plan['segments']:
            if item['review_status']!='skipped' and (plan['id'],item['id']) not in completed and item['category'] in weights:
                seconds=item['estimated_seconds']
                pending_by_category[item['category']]+=seconds;pending_seconds+=seconds
    remaining=max(0,target-accepted_seconds-pending_seconds)
    deficits={k:max(.001,target*w-accepted_by_category[k]-pending_by_category[k]) for k,w in weights.items()}
    count=min(MAX_BATCH,math.ceil(remaining/segment_seconds))
    used={clean(s['spoken_text']) for p in plans for s in p['segments']}
    candidates=[s for s in builtin(list(weights)) if clean(s['spoken_text']) not in used]
    caps=Counter(s['category'] for s in candidates) if offline else None
    if offline:count=min(count,len(candidates))
    allocation=allocate(count,deficits,caps) if count else {}
    count=sum(allocation.values())
    if accepted_seconds>=target:
        status='ready_for_evaluation'
        message='本阶段录音时长已达到规划值，建议先检查数据并试听模型，再决定是否补录。'
    elif remaining<=0:
        status='record_pending'
        message='已有待录任务覆盖本阶段计划，请先完成录音和校对，再规划下一批。'
    elif offline and not count:
        status='builtin_exhausted'
        message='可用的内置稿已安排完。可继续录制现有任务，或连接API生成新的职业化稿件。'
    else:
        status='can_generate'
        message=f'本批自动安排{count}段，录完后按实际时长调整下一批。'
    return dict(version=VERSION if profile['id']=='voxcpm2' else profile['id']+'-recording-v2-pronunciation',model=profile['name'],training_method=profile['training_method'],intent_id=identity,
        model_profile=profile,model_rules=recording_rules(profile),
        batch_index=1+sum(p.get('planning',{}).get('intent_id')==identity for p in plans),
        dataset_id=dataset_id,dataset_name=dataset['name'] if dataset else None,
        mode='supplement' if target>target_seconds else 'initial',target_total_seconds=round(target,1),
        accepted_seconds=round(accepted_seconds,1),unclassified_accepted_seconds=round(accepted_seconds-sum(accepted_by_category.values()),1),
        pending_estimated_seconds=round(pending_seconds,1),remaining_unplanned_seconds=round(remaining,1),
        estimated_remaining_segments=math.ceil(max(0,target-accepted_seconds)/segment_seconds),
        batch_count=count,category_allocation=allocation,target_seconds_per_segment=segment_seconds,
        recommended_characters=profile['recommended_characters'],reasons=list(dict.fromkeys(reasons)),status=status,message=message,
        basis='产品起步策略，不是官方最低数据量，也不保证效果；以录后实测和训练试听验证。',
        _offline_candidates=candidates)


def public_blueprint(blueprint):
    return {k:v for k,v in blueprint.items() if not k.startswith('_')}


def offline_rows(blueprint):
    rows=[]
    for category,count in blueprint['category_allocation'].items():
        rows.extend([r for r in blueprint['_offline_candidates'] if r['category']==category][:count])
    return rows
