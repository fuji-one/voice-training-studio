"""Detached, file-backed sequential campaign worker; no web framework dependencies."""
import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

try:
    from .voxcpm_bridge import atomic_json,verify_checkpoint,digest,exclusive_lock,restore_resume
    from .recovery import diagnose,RecoveryLedger,isolate_outputs,allocate_port,auxiliary_command
except ImportError:
    from voxcpm_bridge import atomic_json,verify_checkpoint,digest,exclusive_lock,restore_resume
    from recovery import diagnose,RecoveryLedger,isolate_outputs,allocate_port,auxiliary_command


def stopped(root,token):
    try:
        control=json.loads((root/'control.json').read_text(encoding='utf-8'))
        return control.get('token')==token and control.get('stop') is True
    except (OSError,ValueError):return False


def run_child(arguments,root,state,write,token,timeout_seconds=None):
    lines=queue.Queue();root.mkdir(parents=True,exist_ok=True)
    started=time.monotonic();cancelled=False
    with (root/'engine.log').open('a',encoding='utf-8') as log:
        process=subprocess.Popen(arguments,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,
            encoding='utf-8',errors='replace',stdin=subprocess.DEVNULL,bufsize=1)
        state.update(child_pid=process.pid);write()
        def read():
            try:
                for line in process.stdout:lines.put(line)
            finally:lines.put(None)
        reader=threading.Thread(target=read,daemon=True);reader.start();ended=False
        while not ended or process.poll() is None:
            if timeout_seconds and time.monotonic()-started>timeout_seconds and process.poll() is None:
                state['timed_out']=True;process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill()
            if stopped(root.parent,token) or stopped(root,token):
                cancelled=True
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=30)
                    except subprocess.TimeoutExpired:process.kill()
            try:line=lines.get(timeout=.5)
            except queue.Empty:
                state['heartbeat']=time.time();write();continue
            if line is None:ended=True;continue
            log.write(line);log.flush()
            if line.startswith('VOICE_STUDIO_EVENT '):
                try:
                    event=json.loads(line[len('VOICE_STUDIO_EVENT '):])
                    updates=event.get('completed_updates')
                    if isinstance(updates,int) and 0<=updates<=state.get('total_steps',updates):
                        state['completed_updates']=max(state.get('completed_updates',0),updates)
                    if event.get('kind')=='validation':state['last_validation']=event
                    if event.get('kind')=='train':state['last_training']=event.get('metrics')
                    state['heartbeat']=time.time();write()
                except (ValueError,TypeError):pass
        reader.join(timeout=2);process.stdout.close();code=process.wait()
        state.update(exit_code=code,seconds=round(time.monotonic()-started,2));write()
        return code,cancelled


def validate_experiments(request):
    # Legacy requests remain resumable; all new requests carry a strict contract.
    if 'mode' not in request:return
    trials=request['trials'];dry=request['mode']=='dry_run'
    if request['mode'] not in ['dry_run','training'] or len(trials)!=(1 if dry else 3):raise ValueError('一次任务只允许一个模型的三次独立实验。')
    if request.get('model_id')!='voxcpm2':raise ValueError('这个模型的训练执行器尚未接入，不能使用其他模型的训练逻辑。')
    baseline=str(Path(request['base_root']).resolve());root=Path(request['root']).resolve();previous=0
    for index,trial in enumerate(trials):
        cfg=trial['config']
        if trial['index']!=index or trial.get('model_id')!=request['model_id']:raise ValueError('实验模型与任务固定模型不一致。')
        if str(Path(cfg['pretrained_path']).resolve())!=baseline:raise ValueError('三次实验必须从同一基座开始，不能继承前一次权重。')
        for split in ['train','val']:
            if Path(cfg[split+'_manifest']).resolve()!=root/'data'/(split+'.jsonl'):raise ValueError('三次实验必须使用相同冻结数据。')
        if Path(cfg['save_path']).resolve()!=root/f'trial_{index}'/'checkpoints':raise ValueError('实验输出目录必须各自独立。')
        if not isinstance(cfg['num_iters'],int) or cfg['num_iters']<=previous:raise ValueError('三个实验的训练预算必须依次增加。')
        previous=cfg['num_iters']


def error_tail(path,start=0):
    if not path.exists():return ''
    with path.open('rb') as stream:
        stream.seek(max(start,path.stat().st_size-24000));return stream.read(24000).decode('utf-8',errors='replace')


def wait_before_retry(root,token,seconds):
    deadline=time.monotonic()+min(15,max(0,seconds))
    while time.monotonic()<deadline:
        if stopped(root,token):return False
        time.sleep(min(.2,max(0,deadline-time.monotonic())))
    return not stopped(root,token)


def run_campaign(request,bridge=None):
    root=Path(request['root']).resolve();root.mkdir(parents=True,exist_ok=True)
    try:
        with exclusive_lock(root/'worker.lock'):return campaign_locked(request,bridge)
    except BlockingIOError:return dict(id=request['id'],status='already_running',message='已有相同任务正在运行，未重复启动。')


def campaign_locked(request,bridge=None):
    root=Path(request['root']).resolve();root.mkdir(parents=True,exist_ok=True)
    bridge=Path(bridge or Path(__file__).with_name('voxcpm_bridge.py')).resolve()
    status_path=root/'status.json'
    state=dict(id=request['id'],token=request['token'],status='running',worker_pid=os.getpid(),
               current_trial=0,trials=[],started_at=time.time(),heartbeat=time.time(),phase='training')
    policy=request.get('recovery',{})
    try:ledger=RecoveryLedger(root,policy)
    except (ValueError,OSError,KeyError) as exc:
        state.update(status='needs_attention',phase='needs_attention',message='自动恢复记录无法读取，请检查文件后继续，恢复次数未重置。')
        atomic_json(status_path,state);return state
    def write():
        state['heartbeat']=time.time();state['recovery']=ledger.data;atomic_json(status_path,state)
    def validate_inputs():
        if request.get('bridge_sha256') and digest(bridge)!=request['bridge_sha256']:raise ValueError('训练桥接组件校验不同，已停止继续实验。')
        for relative,expected in request.get('data_files',{}).items():
            path=(root/relative).resolve()
            if not path.is_relative_to(root) or digest(path)!=expected:raise ValueError('冻结数据文件发生变化，已停止后续实验。')
        base=Path(request.get('base_root',root)).resolve()
        for relative,expected in request.get('base_files',{}).items():
            path=(base/relative).resolve()
            if not path.is_relative_to(base) or digest(path)!=expected:raise ValueError('基座文件发生变化，已停止后续实验。')
    def attention(progress,failure,message=None):
        progress['status']='needs_attention';state.update(status='needs_attention',phase='needs_attention',diagnosis=failure,
            message=message or failure['summary']+' '+failure['next_step']);write();return state
    write()
    try:
        if stopped(root,request['token']):state['status']='stopped';write();return state
        validate_experiments(request)
        for trial in request['trials']:
            validate_inputs()
            if stopped(root,request['token']):state['status']='stopped';write();return state
            index=trial['index'];folder=root/f'trial_{index}';folder.mkdir(exist_ok=True)
            result_path=folder/'result.json'
            progress=dict(index=index,name=trial['name'],status='running',total_steps=trial['config']['num_iters'],completed_updates=0)
            state['current_trial']=index;state['trials'].append(progress);write()
            if result_path.exists():
                previous=json.loads(result_path.read_text(encoding='utf-8'))
                verify_checkpoint(folder/'best',previous['best'])
                if previous['best']['protocol']!=request['evaluation_protocol']:raise ValueError('已有结果的验证协议不一致。')
                if previous.get('status')=='completed' and previous.get('updates')==trial['config']['num_iters']:
                    progress.update(status='completed',best=previous['best'],completed_updates=previous['updates'],exit_code=0);write();continue
            child={k:v for k,v in request.items() if k not in ['root','trials','token']}
            child.update(index=index,output_root=str(folder),config=trial['config'])
            while True:
                validate_inputs()
                if stopped(root,request['token']):progress['status']='stopped';state['status']='stopped';write();return state
                child['runtime']=dict(ledger.runtime(index));child['resume_guard']=bool(policy.get('enabled'))
                if child['resume_guard']:
                    try:
                        with exclusive_lock(folder/'training.lock'):
                            resume=restore_resume(folder,child,'start-'+str(time.time_ns()))
                            progress['completed_updates']=resume['updates']
                    except BlockingIOError:
                        return attention(progress,diagnose('active training process',1),'检测到同一次实验仍有训练进程，未重复启动。请保留原训练进程，待完成后继续读取结果。')
                    except (ValueError,OSError):
                        failure=dict(category='checkpoint',action='restart_current_trial',auto=True,package=None,
                            summary='当前断点不完整，保留旧输出并重新开始本次实验。',next_step='请检查存储或断点文件。')
                        event=ledger.reserve(index,failure)
                        if not event:return attention(progress,failure)
                        with exclusive_lock(folder/'training.lock'):resume=isolate_outputs(folder,event['id'])
                        ledger.finish(event,'applied',**resume);progress['completed_updates']=0
                state.update(phase='training',message=('已恢复训练。' if ledger.data['total_used'] else '')+'正在训练；可恢复故障将自动处理。');progress['status']='running';write()
                path=folder/'request.json';atomic_json(path,child);log=folder/'engine.log';start=log.stat().st_size if log.exists() else 0
                code,cancelled=run_child([request['python'],str(bridge),'--mode','train','--request',str(path)],folder,progress,write,request['token'])
                if cancelled:
                    progress['status']='stopped';state['status']='stopped';write();return state
                if code==0 and result_path.exists():break
                failure=diagnose(error_tail(log,start),code);event=ledger.reserve(index,failure)
                if not event:return attention(progress,failure,'已自动分析并保留结果。'+failure['summary']+' '+failure['next_step']) if policy.get('enabled') else attention(progress,failure)
                state.update(phase='recovering',message='系统正在自动处理：'+failure['summary']);progress['status']='recovering';write()
                delay=policy.get('backoff_seconds',[2,5]);seconds=delay[min(event['attempt']-1,len(delay)-1)] if delay else 0
                if not wait_before_retry(root,request['token'],seconds):
                    ledger.finish(event,'cancelled');progress['status']='stopped';state['status']='stopped';write();return state
                try:
                    validate_inputs();runtime=ledger.runtime(index)
                    if event['action']=='allocator_retry':runtime['allocator_conf']='expandable_segments:True'
                    elif event['action']=='new_port':runtime['master_port']=allocate_port()
                    elif event['action']=='install_auxiliary':
                        command=auxiliary_command(request,event['package']);state['phase']='repairing_environment';write()
                        expected=str((Path(request['engine_environment_root'])/'env').resolve())
                        check='import os,sys;raise SystemExit(0 if os.path.normcase(os.path.realpath(sys.prefix))==os.path.normcase('+repr(expected)+') else 3)'
                        code,cancelled=run_child([request['python'],'-c',check],folder,progress,write,request['token'],timeout_seconds=15)
                        if cancelled:
                            ledger.finish(event,'cancelled');state['status']='stopped';progress['status']='stopped';write();return state
                        if code:raise ValueError('Python不属于独立模型环境，未自动安装依赖。')
                        code,cancelled=run_child(command,folder,progress,write,request['token'],timeout_seconds=90)
                        if cancelled:
                            ledger.finish(event,'cancelled');state['status']='stopped';progress['status']='stopped';write();return state
                        if code:raise ValueError('辅助依赖自动安装未完成，请在环境准备入口检查后继续。')
                        module=event['package'].split('==')[0]
                        code,cancelled=run_child([request['python'],'-c','import importlib;importlib.import_module('+repr(module)+')'],folder,progress,write,request['token'],timeout_seconds=30)
                        if cancelled:
                            ledger.finish(event,'cancelled');state['status']='stopped';progress['status']='stopped';write();return state
                        if code:raise ValueError('辅助依赖安装后验证未通过，请检查模型环境。')
                    ledger.finish(event,'applied',runtime=dict(runtime),from_updates=progress.get('completed_updates',0));write()
                except Exception as exc:
                    ledger.finish(event,'failed');return attention(progress,failure,str(exc))
            result=json.loads(result_path.read_text(encoding='utf-8'))
            verify_checkpoint(folder/'best',result['best'])
            if result.get('status')!='completed' or result.get('updates')!=trial['config']['num_iters']:
                raise ValueError('训练输出与计划不一致，不能作为完成结果。')
            if result['best']['protocol']!=request['evaluation_protocol']:
                raise ValueError('训练输出的验证协议不一致。')
            progress.update(status='completed',best=result['best'],completed_updates=result['updates']);write()
        state['status']='completed';state['phase']='completed';state['finished_at']=time.time();state['message']='三次独立训练已完成，可以用同一段文字试听选择。';write();return state
    except Exception as exc:
        state.update(status='failed',message=str(exc));write();return state


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',required=True);args=parser.parse_args()
    request=json.loads(Path(args.request).read_text(encoding='utf-8'))
    result=run_campaign(request)
    raise SystemExit(0 if result['status']=='completed' else 2)


if __name__=='__main__':main()
