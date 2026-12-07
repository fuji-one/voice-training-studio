"""Local/SSH training preparation, measured preflight and durable three-trial campaigns."""
from .workflow_lifecycle import require_active
import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import secrets
import socket
import sys
import threading
import time
from typing import Literal
import uuid

import paramiko
from fastapi import HTTPException
from pydantic import Field

from .engine_host import EngineHost,parse_ssh_command,key_fingerprint
from .engines.voxcpm_bridge import digest
from .intake import Input
from .training_policy import trial_plan
from .model_profiles import model_profile,profile_fingerprint

ENGINE_CODE=Path(__file__).parent/'engines'


class EngineInput(Input):
    kind: Literal['local','ssh']='local'
    work_root: str=Field(default='',max_length=1000)
    engine_root: str=Field(default='',max_length=1000)
    base_root: str=Field(default='',max_length=1000)
    python: str=Field(default='',max_length=1000)
    ssh_command: str=Field(default='',max_length=500)
    fingerprint: str=Field(default='',max_length=200)
    password: str=Field(default='',max_length=4000,repr=False)


def register_training(app,store):
    hosts={};passwords={};lock=threading.RLock()

    def identity(settings):
        return hashlib.sha256(json.dumps({k:settings.get(k) for k in ['kind','work_root','ssh_command','fingerprint']},sort_keys=True).encode()).hexdigest()

    def defaults(value=None):
        fields=value.model_dump(exclude={'password'}) if value else dict(kind='local',work_root='',engine_root='',base_root='',python='',ssh_command='',fingerprint='')
        remote=fields['kind']=='ssh'
        if remote:
            try:parse_ssh_command(fields['ssh_command'])
            except ValueError as exc:raise HTTPException(422,str(exc))
            root=PurePosixPath(fields['work_root'] or '/root/autodl-tmp/voice-training-studio-engine')
            if not root.is_absolute() or '..' in root.parts or str(root) in ['/','/root','/tmp']:
                raise HTTPException(422,'请选择独立的实例训练目录。')
        else:root=Path(fields['work_root'] or store.root/'engine').resolve()
        if any(any(ord(c)<32 for c in str(v)) for v in fields.values()):raise HTTPException(422,'环境配置不能包含控制字符。')
        fields.update(work_root=str(root),engine_root=fields['engine_root'] or str(root/'VoxCPM'),
            base_root=fields['base_root'] or str(root/'models'/'OpenBMB'/'VoxCPM2'),
            python=fields['python'] or str(root/'env'/('bin/python' if remote or os.name!='nt' else 'Scripts/python.exe')))
        return fields

    def settings():
        rows=store.all('engine_settings')
        if rows:return rows[-1]
        row=store.new('engine_settings');row.update(defaults());return store.put('engine_settings',row)

    def host_for(cfg):
        key=identity(cfg)
        with lock:
            host=hosts.get(key)
            if host and host.remote and (time.monotonic()-host.last_used>900 or not host.client.get_transport() or not host.client.get_transport().is_active()):
                host.close();hosts.pop(key,None);host=None
            if not host:
                try:host=EngineHost(cfg,password=passwords.get(key,''))
                except ValueError as exc:raise HTTPException(409,str(exc))
                hosts[key]=host
            return host

    def public(cfg):
        key=identity(cfg);host=hosts.get(key)
        transport=host.client.get_transport() if host and host.remote else None
        return dict(**cfg,has_password=key in passwords,connected=bool(host and (not host.remote or transport and transport.is_active())))

    def active_remote():
        with lock:
            cfg=settings();host=hosts.get(identity(cfg))
            if cfg['kind']!='ssh' or not host:return None
            transport=host.client.get_transport()
            return host if transport and transport.is_active() else None

    def local_settings():
        rows=store.all('device_local_settings')
        fields=rows[-1]['fields'] if rows else defaults()
        return dict(**{k:v for k,v in settings().items() if k in ['id','created_at']},**fields)

    def execution_settings():
        cfg=settings()
        return local_settings() if cfg['kind']=='ssh' and active_remote() is None else cfg

    def adopt_remote(value,host):
        with lock:
            row=configure(value);previous_host=hosts.get(identity(row))
            if previous_host and previous_host is not host:previous_host.close()
            hosts[identity(row)]=host
            return public(settings())

    def disconnect_remote():
        with lock:
            local=local_settings()
            for key,host in list(hosts.items()):
                if host.remote:host.close();hosts.pop(key,None)
            passwords.clear();row=settings();row.update({k:local[k] for k in EngineInput.model_fields if k!='password'})
            store.put('engine_settings',row);return public(row)

    def close():
        with lock:
            for host in hosts.values():host.close()
            hosts.clear();passwords.clear()
    app.state.close_engine_hosts=close

    def reap():
        with lock:
            for key,host in list(hosts.items()):
                if host.remote and time.monotonic()-host.last_used>900:host.close();hosts.pop(key,None)
    app.state.reap_engine_hosts=reap

    def upload_code(host):
        host.mkdir(str(host.root))
        for name in ['voxcpm_bridge.py','recovery.py','campaign_worker.py','setup_engine.py','audition_worker.py']:
            host.put(ENGINE_CODE/name,host.join('code',name))

    def sync_setup(cfg,host):
        try:result=host.read_json(host.join('setup-status.json'))
        except (OSError,ValueError):return cfg,None
        if result.get('status')=='completed':
            row=dict(cfg);row.update({k:result['settings'][k] for k in ['python','engine_root','base_root']})
            if identity(settings())==identity(cfg):store.put('engine_settings',row)
            cfg=row
        return cfg,result

    def campaign_status(row):
        try:
            host=host_for(row['environment']);state=host.read_json(host.join('jobs',row['id'],'status.json'))
            if state.get('token')!=row['token'] or state.get('id')!=row['id']:raise ValueError('任务身份不一致。')
            row.update(status=state['status'],progress={k:v for k,v in state.items() if k!='token'})
            store.put('campaigns',row)
            return dict(**{k:v for k,v in row.items() if k not in ['token','environment','request']},connection='connected')
        except (HTTPException,OSError,ValueError):
            return dict(**{k:v for k,v in row.items() if k not in ['token','environment','request']},connection='unavailable',
                        message='暂时无法读取任务状态，请检查实例连接；这不表示训练已停止。')

    def preflight(ident):
        project=require_active(store,ident)
        profile=project.get('model_profile') or model_profile(project.get('model_id','voxcpm2'))
        if not profile['execution_available']:return dict(status='adapter_pending',model_profile=profile,
            message=profile['name']+'的录音规划与数据导出已接入，自动训练执行器尚未接入。不会套用VoxCPM2训练。')
        if not project.get('snapshot_id'):raise HTTPException(409,'请先完成录音和校对，系统会自动整理数据。')
        snapshot=store.get('snapshots',project['snapshot_id']);cfg=execution_settings()
        if cfg['kind']=='ssh':
            try:host=host_for(cfg)
            except HTTPException as exc:return dict(status='needs_connection',message=str(exc.detail),environment=public(cfg))
        else:host=host_for(cfg)
        cfg,setup=sync_setup(cfg,host)
        if setup and setup['status']=='running':return dict(status='preparing',message=setup['message'],environment=public(cfg))
        if cfg['kind']=='local' and (not Path(cfg['python']).is_file() or not Path(cfg['engine_root'],'scripts','train_voxcpm_finetune.py').is_file()):
            return dict(status='needs_setup',message='这台设备还没有准备好VoxCPM2训练组件，可以自动准备本机组件，或连接AutoDL。',environment=public(cfg))
        upload_code(host);probe_id=uuid.uuid4().hex
        request_path=host.join('probes',probe_id,'request.json');response=host.join('probes',probe_id,'response.json')
        host.write_json(request_path,dict(engine_root=cfg['engine_root'],base_root=cfg['base_root'],response_path=response))
        try:
            code=host.launch(cfg['python'],host.join('code','voxcpm_bridge.py'),request_path,host.join('probes',probe_id,'probe.log'),detached=False,mode='probe')
            if code:raise ValueError('训练环境检测未完成。')
            info=host.read_json(response)
        except (OSError,ValueError):return dict(status='needs_setup',message='训练组件尚未就绪，请先自动准备组件，再检查环境。',environment=public(cfg))
        if not all(info.get(k) for k in ['dependencies_ready','base_ready','engine_ready']):
            return dict(status='needs_setup',message='训练依赖或基座模型尚未准备完整，请先准备组件。',environment=public(cfg),details=info)
        if not info.get('cuda_available') or not info.get('bf16_supported'):
            return dict(status='needs_gpu',message='当前环境没有可用于本方案的英伟达GPU。请连接合适的AutoDL实例，或检查本机显卡与驱动。',environment=public(cfg),details=info)
        plan=trial_plan(snapshot)
        plan.update(model_id=profile['id'],model_profile_version=profile['version'],model_profile_sha256=profile_fingerprint(profile),
            experiment_count=3,initialization='same_pretrained_base',dataset_revision=snapshot['revision'])
        signature=hashlib.sha256(json.dumps(dict(revision=snapshot['revision'],environment=cfg,probe={k:info.get(k) for k in ['engine_sha256','base_config_sha256','base_manifest_sha256','gpu_name','total_vram','torch_version']},policy=plan),sort_keys=True).encode()).hexdigest()
        previous=next((p for p in reversed(store.all('preflights')) if p['workflow_id']==ident and p['signature']==signature),None)
        record=previous or store.new('preflights',workflow_id=ident,snapshot_id=snapshot['id'],signature=signature,
            environment=cfg,probe=info,plan=plan,dry_run_id=None)
        dry=campaign_status(store.get('campaigns',record['dry_run_id'])) if record.get('dry_run_id') else None
        ready=bool(dry and dry['status']=='completed')
        return dict(status='ready' if ready else 'needs_dry_run',message='环境试训通过，可以开始三组训练。' if ready else '组件和GPU检测通过，先进行一次独立的小步试训，确认这份录音能正常训练。',
                    preflight_id=record['id'],environment=public(cfg),details=info,plan=plan,dry_run=dry)

    def assert_idle(cfg,exclude=None):
        # A single target runs one GPU workload across all voice projects.
        target=(cfg['kind'],cfg.get('ssh_command') if cfg['kind']=='ssh' else 'local')
        for kind,directory in [('campaigns','jobs'),('auditions','auditions')]:
            for row in store.all(kind):
                other=row['environment'];other_target=(other['kind'],other.get('ssh_command') if other['kind']=='ssh' else 'local')
                if row['id']==exclude or target!=other_target or row['status'] not in ['running','starting']:continue
                try:
                    host=host_for(other);state=host.read_json(host.join(directory,row['id'],'status.json'))
                    if state.get('id')==row['id'] and state.get('token')==row['token']:
                        row['status']=state['status'];store.put(kind,row)
                except (HTTPException,OSError,ValueError):pass
                if row['status'] in ['running','starting']:raise HTTPException(409,'这个训练位置还有任务在运行，请等待完成或先停止已有训练。')

    def create_campaign(project,record,mode):
        with lock:return launch_campaign(project,record,mode)

    def launch_campaign(project,record,mode):
        require_active(store,project['id'])
        snapshot=store.get('snapshots',record['snapshot_id']);host=host_for(record['environment']);upload_code(host)
        existing=next((c for c in reversed(store.all('campaigns')) if c['workflow_id']==project['id'] and
            c['preflight_id']==record['id'] and c['mode']==mode and c['status'] not in ['failed','stopped']),None)
        if existing:return campaign_status(existing)
        assert_idle(record['environment'])
        row=store.new('campaigns',workflow_id=project['id'],snapshot_id=snapshot['id'],preflight_id=record['id'],mode=mode,
            token=secrets.token_hex(24),environment=record['environment'],status='starting',progress={},model_id=project.get('model_id','voxcpm2'),
            model_profile=project.get('model_profile') or model_profile())
        try:
            root=host.join('jobs',row['id']);host.mkdir(root)
            for name in ['voxcpm_bridge.py','recovery.py','campaign_worker.py']:host.put(ENGINE_CODE/name,host.join('jobs',row['id'],'code',name))
            manifests={'train':[],'val':[]};data_files={}
            reference=min((c for c in snapshot['rows'] if c['split']=='train'),key=lambda c:abs(c['seconds']-12))
            for clip in sorted(snapshot['rows'],key=lambda c:-c['seconds']):
                path=store.audio(clip)
                if digest(path)!=clip['sha256']:raise HTTPException(409,'冻结录音的文件校验未通过，请重新检查数据。')
                target=host.join('jobs',row['id'],'data',clip['file']);host.put(path,target)
                data_files['data/'+clip['file']]=clip['sha256']
                manifests[clip['split']].append(json.dumps(dict(audio=target,text=clip['text'],duration=clip['seconds']),ensure_ascii=False))
            for split,lines in manifests.items():
                content=('\n'.join(lines)+'\n').encode();host.write_bytes(host.join('jobs',row['id'],'data',split+'.jsonl'),content)
                data_files['data/'+split+'.jsonl']=hashlib.sha256(content).hexdigest()
            host.put(store.audio(reference),host.join('jobs',row['id'],'reference.wav'))
            policy=record['plan'];trials=[]
            for trial in policy['trials'][:1] if mode=='dry_run' else policy['trials']:
                steps=1 if mode=='dry_run' else trial['steps'];index=trial['index']
                cfg=dict(pretrained_path=record['environment']['base_root'],train_manifest=host.join('jobs',row['id'],'data','train.jsonl'),
                    val_manifest=host.join('jobs',row['id'],'data','val.jsonl'),sample_rate=16000,out_sample_rate=48000,batch_size=1,
                    grad_accum_steps=policy['grad_accum_steps'],num_workers=0,preprocessing_num_workers=1,num_iters=steps,
                    log_interval=1,valid_interval=1 if mode=='dry_run' else trial['valid_interval'],save_interval=1 if mode=='dry_run' else trial['valid_interval'],
                    learning_rate=trial['learning_rate'],weight_decay=.01,warmup_steps=0 if mode=='dry_run' else trial['warmup_steps'],max_steps=steps,max_batch_tokens=0,max_grad_norm=1.,
                    save_path=host.join('jobs',row['id'],f'trial_{index}','checkpoints'),tensorboard=host.join('jobs',row['id'],f'trial_{index}','logs'),
                    lora=dict(enable_lm=True,enable_dit=True,enable_proj=False,r=32,alpha=32,dropout=0.),hf_model_id='openbmb/VoxCPM2',distribute=True)
                trials.append(dict(index=index,name='环境试训' if mode=='dry_run' else trial['name'],config=cfg,model_id=row['model_id']))
            request=dict(id=row['id'],token=row['token'],mode=mode,model_id=row['model_id'],data_files=data_files,root=root,python=record['environment']['python'],engine_root=record['environment']['engine_root'],
                base_root=record['environment']['base_root'],engine_sha256=record['probe']['engine_sha256'],seed=policy['seed'],validation_seed=policy['validation_seed'],
                evaluation_protocol=policy['evaluation_protocol']+':'+snapshot['revision'],trials=trials,base_files=record['probe'].get('base_files',{}),bridge_sha256=digest(ENGINE_CODE/'voxcpm_bridge.py'),
                engine_environment_root=record['environment']['work_root'],torch_version=record['probe'].get('torch_version'),
                recovery=dict(enabled=True,max_retries_per_trial=2,max_total_retries=3,backoff_seconds=[2,5]))
            request_path=host.join('jobs',row['id'],'request.json');host.write_json(request_path,request)
            pid=host.launch(record['environment']['python'],host.join('jobs',row['id'],'code','campaign_worker.py'),request_path,host.join('jobs',row['id'],'worker.log'))
            row.update(pid=pid,reference=dict(file=host.join('jobs',row['id'],'reference.wav'),text=reference['text'],sha256=reference['sha256']),request=request,status='running')
            store.put('campaigns',row);return campaign_status(row)
        except Exception as exc:
            row.update(status='failed',message='任务准备未完成，已有数据保留。');store.put('campaigns',row)
            if isinstance(exc,HTTPException):raise
            raise HTTPException(409,'任务未能启动，请检查目录、连接和训练组件后重试。')

    @app.get('/api/engine')
    def get_engine():return public(execution_settings())

    @app.put('/api/engine')
    def configure(value: EngineInput):
        with lock:
            fields=defaults(value);row=settings();old=identity(row);new=identity(fields)
            if row['kind']=='local' and fields['kind']=='ssh':
                rows=store.all('device_local_settings');saved=rows[-1] if rows else store.new('device_local_settings')
                saved['fields']={k:row[k] for k in EngineInput.model_fields if k!='password'};store.put('device_local_settings',saved)
            if value.password:passwords[new]=value.password
            elif new!=old:passwords.pop(new,None)
            row.update(fields);store.put('engine_settings',row);return public(row)

    @app.post('/api/engine/host-fingerprint')
    def fingerprint():
        cfg=settings()
        if cfg['kind']!='ssh':raise HTTPException(409,'当前选择的是本机环境。')
        connection=parse_ssh_command(cfg['ssh_command']);transport=None
        try:
            sock=socket.create_connection((connection['host'],connection['port']),timeout=10)
            transport=paramiko.Transport(sock);transport.start_client(timeout=10)
            return dict(fingerprint=key_fingerprint(transport.get_remote_server_key()))
        except Exception:raise HTTPException(502,'无法读取实例指纹，请检查地址、端口和实例状态。')
        finally:
            if transport:transport.close()

    @app.post('/api/engine/connect')
    def connect():
        host=host_for(settings());return dict(connected=True,kind='ssh' if host.remote else 'local')

    def prepare_components():
        cfg=execution_settings();host=host_for(cfg);cfg,existing=sync_setup(cfg,host)
        if existing and existing.get('status') in ['starting','running']:return existing
        assert_idle(cfg)
        upload_code(host)
        token=secrets.token_hex(24);request=host.join('setup-request.json')
        host.write_json(request,dict(root=str(host.root),token=token,inherit_packages=host.remote))
        host.write_json(host.join('setup-control.json'),dict(token=token,stop=False))
        bootstrap='python' if host.remote else sys.executable
        host.write_json(host.join('setup-status.json'),dict(status='starting',message='正在启动组件准备…'))
        try:pid=host.launch(bootstrap,host.join('code','setup_engine.py'),request,host.join('setup-worker.log'))
        except (OSError,ValueError):
            host.write_json(host.join('setup-status.json'),dict(status='failed',message='组件准备未能启动，请检查连接和Python环境后重试。'))
            raise HTTPException(409,'组件准备未能启动，请检查连接和Python环境后重试。')
        row=store.new('engine_preparations',environment=cfg,token=token,pid=pid,status='starting')
        return dict(id=row['id'],status='starting',message='已开始准备训练组件，进度保存在训练目录。')

    @app.post('/api/engine/prepare',status_code=202)
    def prepare():
        with lock:return prepare_components()

    @app.get('/api/engine/preparation')
    def preparation():
        cfg=execution_settings()
        try:host=host_for(cfg);_,result=sync_setup(cfg,host)
        except HTTPException as exc:return dict(status='needs_connection',message=str(exc.detail))
        return result or dict(status='not_started',message='尚未开始准备训练组件。')

    app.add_api_route('/api/workflows/{ident}/preflight',preflight,methods=['POST'])

    @app.post('/api/workflows/{ident}/dry-run',status_code=202)
    def dry_run(ident: str):
        if app.state.workflow_detail(ident)['stage']!='ready_to_train':raise HTTPException(409,'请先完成当前录音和待确认项。')
        result=preflight(ident)
        if result['status'] not in ['needs_dry_run','ready']:raise HTTPException(409,result['message'])
        record=store.get('preflights',result['preflight_id']);job=create_campaign(store.get('workflows',ident),record,'dry_run')
        record['dry_run_id']=job['id'];store.put('preflights',record);return job

    @app.post('/api/workflows/{ident}/train',status_code=202)
    def start(ident: str):
        if app.state.workflow_detail(ident)['stage']!='ready_to_train':raise HTTPException(409,'请先完成当前录音和待确认项。')
        result=preflight(ident)
        if result['status']!='ready':raise HTTPException(409,result['message'])
        record=store.get('preflights',result['preflight_id']);return create_campaign(store.get('workflows',ident),record,'training')

    @app.get('/api/campaigns')
    def campaigns(workflow_id: str | None=None):return [campaign_status(row) for row in store.all('campaigns') if not workflow_id or row['workflow_id']==workflow_id]

    @app.get('/api/campaigns/{ident}')
    def status(ident: str):return campaign_status(store.get('campaigns',ident))

    @app.post('/api/campaigns/{ident}/stop')
    def stop(ident: str):
        row=store.get('campaigns',ident);host=host_for(row['environment'])
        host.write_json(host.join('jobs',ident,'control.json'),dict(token=row['token'],stop=True))
        return dict(status='stop_requested',message='已请求停止，正在等待当前进程确认；已有候选保留。',instance_powered_off=False)

    def resume_campaign(ident):
        row=store.get('campaigns',ident)
        if row.get('workflow_id'):require_active(store,row['workflow_id'])
        current=campaign_status(row)
        if current['status'] in ['starting','running','completed']:return current
        host=host_for(row['environment']);assert_idle(row['environment'],ident);upload_code(host)
        host.write_json(host.join('jobs',ident,'control.json'),dict(token=row['token'],stop=False))
        path=host.join('jobs',ident,'status.json');previous=host.read_json(path)
        host.write_json(path,dict(previous,status='starting',phase='resuming',message='正在恢复训练，已有候选与处理记录保留。'))
        try:pid=host.launch(row['environment']['python'],host.join('jobs',ident,'code','campaign_worker.py'),host.join('jobs',ident,'request.json'),host.join('jobs',ident,'worker.log'))
        except Exception:
            host.write_json(path,previous);raise HTTPException(409,'暂时无法恢复训练，请检查设备连接后继续，已有结果保留。')
        row.update(pid=pid,status='running');store.put('campaigns',row);return campaign_status(row)

    @app.post('/api/campaigns/{ident}/resume',status_code=202)
    def resume(ident: str):
        with lock:return resume_campaign(ident)

    app.state.training_service=dict(settings=settings,host_for=host_for,campaign_status=campaign_status,upload_code=upload_code,lock=lock,assert_idle=assert_idle,
        defaults=defaults,active_remote=active_remote,execution_settings=execution_settings,local_settings=local_settings,adopt_remote=adopt_remote,disconnect_remote=disconnect_remote,public=public)
