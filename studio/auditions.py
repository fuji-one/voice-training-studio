"""Same-condition audition jobs and verified, compact LoRA export."""
import hashlib
import json
from pathlib import Path,PurePosixPath
import secrets
import threading
import zipfile

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import Field

from .engines.voxcpm_bridge import digest
from .intake import Input
from .workflow_lifecycle import require_active


class AuditionInput(Input):
    text: str=Field(min_length=2,max_length=1500)


class Choice(Input):
    variant_id: str


def register_auditions(app,store):
    service=app.state.training_service;lock=service['lock']
    cache=store.root/'audition-cache';cache.mkdir(exist_ok=True)
    exports=store.root/'exports';exports.mkdir(exist_ok=True)

    def public(row):
        try:
            host=service['host_for'](row['environment'])
            state=host.read_json(host.join('auditions',row['id'],'status.json'))
            if state.get('token')!=row['token'] or state.get('id')!=row['id']:raise ValueError('试听身份不一致。')
            row.update(status=state['status'],progress={k:v for k,v in state.items() if k!='token'});store.put('auditions',row)
        except (HTTPException,OSError,ValueError):pass
        return {k:v for k,v in row.items() if k not in ['token','environment','request']}

    @app.post('/api/campaigns/{ident}/auditions',status_code=202)
    def create(ident: str,value: AuditionInput):
        with lock:
            campaign=store.get('campaigns',ident);state=service['campaign_status'](campaign)
            if campaign.get('workflow_id'):require_active(store,campaign['workflow_id'])
            trials=state.get('progress',{}).get('trials',[])
            if campaign['mode']!='training' or state['status']!='completed' or len(trials)!=3 or any(t['status']!='completed' for t in trials):
                raise HTTPException(409,'三组训练尚未全部完成，请先完成训练。')
            text=value.text.strip();text_hash=hashlib.sha256(text.encode()).hexdigest()
            previous=next((a for a in reversed(store.all('auditions')) if a['campaign_id']==ident and a.get('text_sha256')==text_hash
                           and a['status'] not in ['failed','stopped']),None)
            if previous:return public(previous)
            service['assert_idle'](campaign['environment'])
            host=service['host_for'](campaign['environment']);service['upload_code'](host)
            order=list(range(3));secrets.SystemRandom().shuffle(order)
            variants=[dict(id=secrets.token_hex(12),trial_index=index) for index in order]
            row=store.new('auditions',campaign_id=ident,environment=campaign['environment'],token=secrets.token_hex(24),
                text=text,text_sha256=text_hash,seed=42,cfg=2.,inference_steps=10,status='starting',selected_variant_id=None,variants=variants,progress={})
            try:
                root=host.join('auditions',row['id']);host.mkdir(root)
                engine_code=Path(__file__).parent/'engines'
                for name in ['voxcpm_bridge.py','recovery.py','campaign_worker.py','audition_worker.py']:host.put(engine_code/name,host.join('auditions',row['id'],'code',name))
                request=dict(id=row['id'],token=row['token'],root=root,python=campaign['environment']['python'],
                    engine_root=campaign['environment']['engine_root'],base_root=campaign['environment']['base_root'],
                    text=text,reference_wav=campaign['reference']['file'],reference_text=campaign['reference']['text'],
                    seed=42,cfg=2.,inference_steps=10,bridge_sha256=digest(engine_code/'voxcpm_bridge.py'),base_files=store.get('preflights',campaign['preflight_id'])['probe'].get('base_files',{}),variants=[dict(**v,best=trials[v['trial_index']]['best'],
                        checkpoint_root=host.join('jobs',ident,f"trial_{v['trial_index']}",'best')) for v in variants])
                path=host.join('auditions',row['id'],'request.json');host.write_json(path,request)
                pid=host.launch(campaign['environment']['python'],host.join('auditions',row['id'],'code','audition_worker.py'),path,host.join('auditions',row['id'],'worker.log'))
                row.update(status='running',pid=pid,request=request);store.put('auditions',row);return public(row)
            except (OSError,ValueError):
                row.update(status='failed',message='试听任务尚未启动，已有训练结果保留。');store.put('auditions',row)
                raise HTTPException(409,'试听任务未能启动，请检查实例连接和模型文件后重试。')

    @app.get('/api/campaigns/{ident}/auditions')
    def all_auditions(ident: str):
        store.get('campaigns',ident);return [public(a) for a in store.all('auditions') if a['campaign_id']==ident]

    @app.get('/api/auditions/{ident}')
    def status(ident: str):return public(store.get('auditions',ident))

    def selected_variant(row,variant_id):
        variant=next((v for v in row['variants'] if v['id']==variant_id),None)
        if not variant:raise HTTPException(422,'这个版本不属于当前试听，请重新选择。')
        return variant

    @app.get('/api/auditions/{ident}/audio/{variant_id}')
    def audio(ident: str,variant_id: str):
        row=store.get('auditions',ident);state=public(row)
        if state['status']!='completed':raise HTTPException(409,'试听仍在生成，请稍候。')
        selected_variant(row,variant_id)
        variant=next((v for v in state.get('progress',{}).get('variants',[]) if v['id']==variant_id),None)
        if not variant or not variant.get('file'):raise HTTPException(409,'试听文件尚未准备完整。')
        path=cache/ident/(variant_id+'.wav')
        if not path.exists() or digest(path)!=variant['sha256']:
            host=service['host_for'](row['environment']);host.download(host.join('auditions',ident,variant['file']),path,variant['sha256'])
        return FileResponse(path,media_type='audio/wav',headers={'Cache-Control':'no-store'})

    @app.post('/api/auditions/{ident}/select')
    def select(ident: str,value: Choice):
        with lock:
            row=store.get('auditions',ident);state=public(row)
            if state['status']!='completed':raise HTTPException(409,'试听尚未全部完成，请稍候再选。')
            variant=selected_variant(row,value.variant_id)
            row.update(selected_variant_id=variant['id'],selection_reason='user_listening_preference')
            store.put('auditions',row);return dict(selected_variant_id=variant['id'],message='已按你的听感选择这个版本。')

    @app.post('/api/auditions/{ident}/reject')
    def reject(ident: str):
        row=store.get('auditions',ident);row.update(selected_variant_id=None,selection_reason='none_satisfactory');store.put('auditions',row)
        return dict(message='已记录都不满意。可以先补充录音或调整参考录音，再决定是否重新训练；不会自动增加训练。')

    @app.post('/api/auditions/{ident}/package')
    def package(ident: str):
        with lock:
            row=store.get('auditions',ident)
            if not row.get('selected_variant_id'):raise HTTPException(409,'请先试听并选择一个喜欢的版本。')
            variant=selected_variant(row,row['selected_variant_id']);campaign=store.get('campaigns',row['campaign_id'])
            state=service['campaign_status'](campaign)
            if state['status']!='completed':raise HTTPException(409,'训练结果尚未完整，暂不能打包。')
            trial=state['progress']['trials'][variant['trial_index']];best=trial['best']
            host=service['host_for'](campaign['environment']);folder=cache/ident/'package'/variant['id'];folder.mkdir(parents=True,exist_ok=True)
            checkpoint=PurePosixPath(best['checkpoint'])
            if checkpoint.is_absolute() or '..' in checkpoint.parts:raise HTTPException(409,'检查点路径异常，不能打包。')
            names=[]
            for name in ['lora_weights.safetensors','lora_weights.ckpt','lora_config.json']:
                relative=(checkpoint/name).as_posix()
                if relative not in best['files']:continue
                expected=best['files'][relative];destination=folder/name
                if not destination.exists() or digest(destination)!=expected:
                    host.download(host.join('jobs',campaign['id'],f"trial_{variant['trial_index']}",'best',relative),destination,expected)
                names.append(name)
            if 'lora_config.json' not in names or not any(n.startswith('lora_weights.') for n in names):
                raise HTTPException(409,'LoRA权重或配置缺失，不能打包。')
            reference=folder/'reference.wav';expected=campaign['reference']['sha256']
            if not reference.exists() or digest(reference)!=expected:host.download(campaign['reference']['file'],reference,expected)
            names.append('reference.wav')
            preset=dict(seed=row['seed'],cfg_value=row['cfg'],inference_timesteps=row['inference_steps'],
                reference_wav='reference.wav',reference_text=campaign['reference']['text'],
                denoise=False,text_normalization='context-numbers-v1',sentence_chunk_characters=110,pause_seconds=.18)
            (folder/'inference_preset.json').write_text(json.dumps(preset,ensure_ascii=False,indent=2),encoding='utf-8');names.append('inference_preset.json')
            snapshot=store.get('snapshots',campaign['snapshot_id']);preflight=store.get('preflights',campaign['preflight_id'])
            bridge=folder/'voxcpm_bridge.py'
            host.download(host.join('auditions',ident,'code','voxcpm_bridge.py'),bridge,row['request']['bridge_sha256']);names.append('voxcpm_bridge.py')
            (folder/'READ-ME.txt').write_text('本包包含所选LoRA、参考录音和试听时的推理规则。\n运行还需要manifest.json标识的VoxCPM2基座与VoxCPM依赖。\n使用voxcpm_bridge.py --mode infer --request request.json可复现分句与数字规范化；request须提供base_root、engine_root、checkpoint、reference_wav、reference_text、text、seed、cfg、inference_steps、output_wav以及manifest中的base_files。\n不要将个人参考录音随开源代码公开。\n',encoding='utf-8');names.append('READ-ME.txt')
            manifest=dict(format='voice-studio-lora-v1',base_model='openbmb/VoxCPM2',base_fingerprint={k:v for k,v in preflight['probe'].items() if k in ['engine_sha256','base_config_sha256','base_manifest_sha256','base_files']},
                model_id=campaign.get('model_id','voxcpm2'),model_profile=campaign.get('model_profile'),
                experiment_contract=dict(count=3,initialization='same_pretrained_base',data_revision=snapshot['revision']),
                selected_variant_id=variant['id'],selection_reason='user_listening_preference',
                training=dict(data_revision=snapshot['revision'],policy=preflight['plan']['version'],trial_index=variant['trial_index'],
                    completed_updates=best['completed_updates'],validation_loss=best['loss'],evaluation_protocol=best['protocol']),
                files={name:digest(folder/name) for name in names})
            (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');names.append('manifest.json')
            archive=exports/(ident+'-'+variant['id']+'.zip');temporary=archive.with_suffix('.partial')
            with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED) as z:
                for name in names:z.write(folder/name,name)
            temporary.replace(archive)
            row.update(package_file=archive.name,package_sha256=digest(archive),package_variant_id=variant['id']);store.put('auditions',row)
            return dict(download_url='/api/auditions/'+ident+'/download',sha256=row['package_sha256'],message='模型包已准备好，可下载到本地。')

    @app.get('/api/auditions/{ident}/download')
    def download(ident: str):
        row=store.get('auditions',ident)
        if not row.get('package_file') or row.get('package_variant_id')!=row.get('selected_variant_id'):raise HTTPException(409,'请先准备当前选中的模型包。')
        path=(exports/row['package_file']).resolve()
        if not path.is_relative_to(exports.resolve()) or not path.is_file() or digest(path)!=row['package_sha256']:
            raise HTTPException(409,'模型包校验未通过，请重新准备。')
        return FileResponse(path,filename='my-voice-lora.zip',media_type='application/zip',headers={'Cache-Control':'no-store'})
