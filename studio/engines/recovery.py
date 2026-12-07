"""Closed set of recovery actions. Never executes instructions from logs or a language model."""
import hashlib
import json
from pathlib import Path
import re
import socket
import time
import uuid

try:
    from .voxcpm_bridge import atomic_json
except ImportError:
    from voxcpm_bridge import atomic_json

VERSION='bounded-recovery-v1'
PACKAGES={'tensorboardX':'tensorboardX==2.6.4'}


def diagnose(text,code):
    text=text[-24000:];lower=text.lower();category='unknown';action='needs_attention';auto=False;package=None
    summary='暂未找到经过验证的自动处理方法。';next_step='已有结果保留，请检查设备和错误详情后继续。'
    if any(s in lower for s in ['冻结数据','基座文件发生变化','校验不同','验证协议','合同不一致','训练源码发生变化','pytorch版本发生变化']):
        category='integrity';summary='数据、基座或实验信息发生变化。';next_step='恢复正确文件，重新完成数据与环境检查。'
    elif any(s in lower for s in ['no space left','disk full','磁盘空间不足']):
        category='disk_full';summary='设备存储空间不足。';next_step='释放存储空间或扩容后点击继续，原数据和候选已保留。'
    elif any(s in lower for s in ['non-finite','loss is nan','loss: nan','loss/total: nan','验证损失无效','未获得有效验证损失']):
        category='invalid_loss';summary='训练出现无效数值。';next_step='需要核查素材和训练配置，再重新开始本次实验。'
    elif any(s in lower for s in ['permission denied','permissionerror','access is denied']):
        category='permission';summary='训练目录或文件访问权限不足。';next_step='调整目录权限或选择可写位置后继续。'
    elif 'no module named' in lower:
        match=re.search(r"No module named ['\"]([A-Za-z0-9_.]+)['\"]",text)
        name=match[1] if match else ''
        category='missing_dependency';package=PACKAGES.get(name)
        if package:action='install_auxiliary';auto=True;summary='缺少可自动补齐的辅助依赖：'+name+'。'
        else:summary='所选模型环境缺少训练依赖。';next_step='请使用环境准备入口修复，不自动更换PyTorch或模型组件。'
    elif any(s in lower for s in ['cuda out of memory','cuda error: out of memory','torch.outofmemoryerror']):
        category='gpu_memory';action='allocator_retry';auto=True;summary='GPU显存分配失败，尝试释放失败进程占用并调整分配策略。';next_step='若仍失败，需要释放其他GPU任务或更换更大显存设备。'
    elif any(s in lower for s in ['address already in use','eaddrinuse']):
        category='port_conflict';action='new_port';auto=True;summary='训练通信端口被占用，自动选择新的空闲端口。'
    elif any(s in lower for s in ['connectionreseterror','connection reset by peer','readtimeout','connecttimeout','temporary failure in name resolution','connection aborted','resource temporarily unavailable']):
        category='temporary_io';action='retry';auto=True;summary='检测到临时通信或资源故障，准备恢复后重试。'
    elif code in [-9,137]:
        category='process_interrupted';action='retry';auto=True;summary='训练进程被系统终止，尝试从完整检查点恢复。';next_step='再次发生时检查系统内存、实例状态或设备资源。'
    return dict(category=category,action=action,auto=auto,summary=summary,next_step=next_step,
        package=package,evidence_sha256=hashlib.sha256(text.encode()).hexdigest())


class RecoveryLedger:
    def __init__(self,root,policy):
        self.path=Path(root)/'recovery.json';self.policy=policy
        if self.path.exists():
            self.data=json.loads(self.path.read_text(encoding='utf-8'))
            if self.data.get('version')!=VERSION or not isinstance(self.data.get('events'),list) or not isinstance(self.data.get('trials'),dict) or self.data.get('total_used')!=len(self.data['events']):raise ValueError('自动恢复记录不完整，不能重置恢复次数。')
            for key,trial in self.data['trials'].items():
                if not isinstance(trial,dict) or trial.get('used')!=sum(e['trial_index']==int(key) for e in self.data['events']) or not isinstance(trial.get('runtime'),dict):raise ValueError('自动恢复次数记录不一致。')
        else:self.data=dict(version=VERSION,total_used=0,trials={},events=[])
    def save(self):atomic_json(self.path,self.data)
    def reserve(self,index,failure):
        if not self.policy.get('enabled') or not failure['auto']:return None
        trial=self.data['trials'].setdefault(str(index),dict(used=0,runtime={}))
        if trial['used']>=min(2,self.policy.get('max_retries_per_trial',2)) or self.data['total_used']>=min(3,self.policy.get('max_total_retries',3)):return None
        if failure['action']!='retry' and any(e['trial_index']==index and e['action']==failure['action'] and e.get('package')==failure.get('package') for e in self.data['events']):return None
        trial['used']+=1;self.data['total_used']+=1
        event=dict(id=uuid.uuid4().hex,trial_index=index,attempt=trial['used'],status='planned',created_at=time.time(),**failure)
        self.data['events'].append(event);self.save();return event
    def finish(self,event,status,**details):event.update(status=status,**details);self.save()
    def runtime(self,index):return self.data['trials'].setdefault(str(index),dict(used=0,runtime={}))['runtime']


def isolate_outputs(root,event_id):
    root=Path(root).resolve();destination=root/'retained_attempts'/event_id
    destination.mkdir(parents=True,exist_ok=True);moved=[]
    try:
        for name in ['checkpoints','best','resume.json','result.json']:
            source=root/name;target=destination/name
            if not source.exists():continue
            if not source.resolve().is_relative_to(root) or not target.resolve().is_relative_to(root):raise ValueError('输出路径异常，不能自动重新开始。')
            source.rename(target);moved.append((source,target))
    except Exception:
        for source,target in reversed(moved):target.rename(source)
        raise
    return dict(mode='restart_current_trial',updates=0,retained=destination.relative_to(root).as_posix())


def allocate_port():
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


def auxiliary_command(request,package):
    if package not in PACKAGES.values():raise ValueError('依赖不在自动修复清单。')
    if not request.get('engine_environment_root'):raise ValueError('未指定独立模型环境，不能自动安装依赖。')
    root=Path(request.get('engine_environment_root','')).resolve();env=root/'env';python=Path(request['python']).absolute()
    if not python.is_relative_to(env) or not env.resolve().is_relative_to(root) or not (env/'pyvenv.cfg').is_file():
        raise ValueError('当前使用外部或共享Python环境，请在环境准备入口修复后继续。')
    return [request['python'],'-m','pip','install','--disable-pip-version-check','--no-input','--no-deps','--only-binary=:all:','--timeout','15','--retries','1',package]
