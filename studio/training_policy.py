"""Conservative, versioned trial budgets. These are product defaults, not quality guarantees."""
import math

VERSION='voxcpm2-three-trials-v1'


def trial_plan(snapshot):
    train=[c for c in snapshot['rows'] if c['split']=='train']
    validation=[c for c in snapshot['rows'] if c['split']=='val']
    if not train or not validation:raise ValueError('需要来源分开的已确认录音，才能开始训练。')
    accumulation=min(4,len(train))
    per_epoch=math.ceil(len(train)/accumulation)
    trials=[]
    for index,(name,epochs,rate) in enumerate([('轻量适配',2,2e-5),('标准适配',4,3e-5),('充分适配',8,2e-5)]):
        steps=max((index+1)*4,per_epoch*epochs)
        trials.append(dict(index=index,name=name,steps=steps,learning_rate=rate,
            valid_interval=max(1,steps//5),warmup_steps=min(max(1,steps//10),steps-1)))
    return dict(version=VERSION,model='VoxCPM2',seed=42,validation_seed=2026,evaluation_protocol='seeded-val10-v1',
        batch_size=1,grad_accum_steps=accumulation,lora_rank=32,lora_alpha=32,trials=trials,
        source_revision=snapshot['revision'],basis='根据当前数据量安排的起步方案，需真实环境短跑和试听验证。')
