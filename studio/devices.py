"""Simple SSH connection and measured training-device assessments using the training registry."""
from datetime import datetime,timezone
from pathlib import Path,PurePosixPath
import socket
import os
import threading
import uuid

import paramiko
from fastapi import HTTPException
from pydantic import Field

from .device_assessment import MODULES,assess_machine
from .engine_host import EngineHost,HostKeyMismatch,key_fingerprint,parse_ssh_command
from .engines.hardware_probe import collect_inventory
from .intake import Input
from .model_profiles import ModelId,model_profile
from .training import EngineInput

PROBE_SOURCE=Path(__file__).parent/'engines'/'hardware_probe.py'


class DeviceConnect(Input):
    ssh_command: str=Field(min_length=5,max_length=500)
    password: str=Field(min_length=1,max_length=4000,repr=False)
    model_id: ModelId='voxcpm2'
    replace_host_key: bool=False


class DeviceCheck(Input):
    model_id: ModelId='voxcpm2'


def read_host_fingerprint(connection):
    transport=None;sock=None
    try:
        sock=socket.create_connection((connection['host'],connection['port']),timeout=10)
        transport=paramiko.Transport(sock);transport.start_client(timeout=10)
        return key_fingerprint(transport.get_remote_server_key())
    except Exception:raise HTTPException(409,'无法访问AutoDL，请检查SSH指令、端口及实例是否正在运行。')
    finally:
        if transport:transport.close()
        elif sock:sock.close()


def probe_context(cfg,ident,root):
    remote=cfg['kind']=='ssh';path=PurePosixPath if remote else Path
    if ident=='voxcpm2':return {k:cfg[k] for k in ['python','work_root','engine_root','base_root']}|dict(model_id=ident,modules=MODULES[ident])
    directory=path('/root/autodl-tmp/voice-training-studio/engines')/ident if remote else root/'engines'/ident
    engine=directory/('GPT-SoVITS' if ident.startswith('gpt-') else 'CosyVoice')
    base=engine/'GPT_SoVITS'/'pretrained_models' if ident.startswith('gpt-') else directory/'models'/'Fun-CosyVoice3-0.5B'
    return dict(model_id=ident,modules=MODULES[ident],work_root=str(directory),engine_root=str(engine),base_root=str(base),
        python=str(directory/'env'/('bin/python' if remote or os.name!='nt' else 'Scripts/python.exe')))


def register_devices(app,store):
    service=app.state.training_service;lock=threading.RLock()

    def state():
        cfg=service['settings']();host=service['active_remote']()
        connection=parse_ssh_command(cfg['ssh_command']) if cfg['kind']=='ssh' else None
        return dict(connected=host is not None,target='autodl' if host else 'local',ssh_command=cfg.get('ssh_command',''),
            endpoint=(connection['host']+':'+str(connection['port'])) if connection else None,
            fingerprint=cfg.get('fingerprint') if host else None,
            message='AutoDL已连接，将评估远端实例。' if host else '当前没有有效AutoDL连接，将评估本机。')

    def assess(ident):
        profile=model_profile(ident);host=service['active_remote']()
        target='autodl' if host else 'local';cfg=service['execution_settings']()
        context=probe_context(cfg,ident,store.root)
        try:
            inventory=host.inspect_machine(PROBE_SOURCE.read_text(encoding='utf-8'),context) if host else collect_inventory(context)
            if host is not service['active_remote']():raise HTTPException(409,'检测期间连接目标发生变化，请重新检测当前设备。')
            report=assess_machine(inventory,profile)
        except HTTPException:raise
        except Exception:
            return dict(id=uuid.uuid4().hex,target=target,model_id=ident,model_name=profile['name'],status='probe_failed',
                ready_for_training=False,hardware_status='unknown',adapter_available=profile['execution_available'],checks=[],
                message=('AutoDL已连接，但远端检测未完成；未改用本机结果。' if host else '本机配置检测未完成，请检查驱动、Python及访问权限。'),
                next_steps=['请重试检测，或检查所选设备的驱动和Python环境。'],observed_at=datetime.now(timezone.utc).isoformat())
        report.update(id=uuid.uuid4().hex,target=target,observed_at=datetime.now(timezone.utc).isoformat(),
            target_label='AutoDL · '+parse_ssh_command(cfg['ssh_command'])['host'] if host else '本机',
            connection=state(),inspection='read_only',short_trial_completed=False)
        return report

    @app.get('/api/devices')
    def status():return state()

    @app.post('/api/devices/assess')
    def check(value: DeviceCheck):return assess(value.model_id)

    @app.post('/api/devices/connect')
    def connect(value: DeviceConnect):
        try:connection=parse_ssh_command(value.ssh_command)
        except ValueError as exc:raise HTTPException(422,str(exc))
        endpoint=connection['host']+':'+str(connection['port'])
        with lock:
            known=next((h for h in store.all('device_host_keys') if h['endpoint']==endpoint),None)
            cfg=service['settings']();pinned=known['fingerprint'] if known else None
            if not pinned and cfg['kind']=='ssh' and parse_ssh_command(cfg['ssh_command'])==connection:pinned=cfg.get('fingerprint')
            if not pinned or value.replace_host_key:pinned=read_host_fingerprint(connection)
            fields=dict(kind='ssh',ssh_command=value.ssh_command,fingerprint=pinned,password=value.password)
            if cfg['kind']=='ssh' and parse_ssh_command(cfg['ssh_command'])==connection:
                fields.update({k:cfg[k] for k in ['work_root','engine_root','base_root','python']})
            request=EngineInput(**fields);candidate_cfg=service['defaults'](request)
            try:candidate=EngineHost(candidate_cfg,password=value.password)
            except HostKeyMismatch:raise HTTPException(409,'主机指纹发生变化，连接已中止。若已更换实例，可按新实例重新连接。')
            except Exception:raise HTTPException(409,'AutoDL连接失败，请检查SSH指令、密码及实例状态；原有效连接保留。')
            try:service['adopt_remote'](request,candidate)
            except Exception:candidate.close();raise HTTPException(409,'连接配置未能保存，请重试。')
            trusted=known or store.new('device_host_keys',endpoint=endpoint)
            trusted['fingerprint']=pinned;store.put('device_host_keys',trusted)
        report=assess(value.model_id)
        return dict(connection=state(),assessment=report)

    @app.post('/api/devices/disconnect')
    def disconnect(value: DeviceCheck):
        with lock:service['disconnect_remote']()
        return dict(connection=state(),assessment=assess(value.model_id),instance_powered_off=False,
            message='已断开AutoDL连接并切回本机评估；远端已有任务和计费实例没有关闭。')

    app.state.device_service=dict(state=state,assess=assess)
