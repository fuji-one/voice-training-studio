"""Engine-specific data copies derived from preserved originals, never from an ASR upsample."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import wave
import zipfile

from fastapi import HTTPException
from fastapi.responses import FileResponse
from .engines.voxcpm_bridge import digest
from .intake import ffmpeg_binary
from .model_profiles import model_profile


def export_model_data(app,store,snapshot,profile,folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);(folder/'audio').mkdir(exist_ok=True)
    rate=profile['training_sample_rate'];rows=[];warnings=[];binary=ffmpeg_binary()
    if not binary:raise HTTPException(409,'缺少音频转换组件，请先安装FFmpeg或本软件依赖。')
    for clip in snapshot['rows']:
        checked=store.audio(clip)
        if digest(checked)!=clip['sha256']:raise HTTPException(409,'冻结校对音频发生变化，不能导出。')
        source=store.get('sources',clip['source_id']) if clip.get('source_id') else None
        original=app.state.intake.path(source,original=True) if source else checked
        expected=clip.get('original_source_sha256') or (source['sha256'] if source else clip['sha256'])
        if digest(original)!=expected:raise HTTPException(409,'原始录音校验失败，不能生成训练副本。')
        if not re.fullmatch('[a-f0-9]{32}',clip['id']):raise HTTPException(409,'样本编号无效。')
        relative='audio/sample-'+clip['id']+'.wav';destination=folder/relative
        command=[binary,'-nostdin','-hide_banner','-y','-i',str(original)]
        if source:command+=['-ss',str(clip['source_start']),'-t',str(clip['source_end']-clip['source_start'])]
        command+=['-map','0:a:0','-vn','-ac','1','-ar',str(rate),'-c:a','pcm_s16le',str(destination)]
        result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
        if result.returncode:raise HTTPException(409,'部分原录音转换失败，原件已保留；请检查录音格式后重试。')
        metadata=result.stderr.decode('utf-8',errors='replace');match=re.search(r'Audio:[^\n]*?\b(\d+) Hz',metadata)
        original_rate=int(match[1]) if match else None
        if not original_rate or original_rate<rate:warnings.append(f"样本{clip['id'][:8]}原采样率{original_rate or '未知'}，目标为{rate}；转换不会恢复原件缺少的频率。")
        with wave.open(str(destination),'rb') as audio:
            if (audio.getframerate(),audio.getnchannels(),audio.getsampwidth())!=(rate,1,2):raise HTTPException(409,'训练副本格式检查失败。')
            seconds=audio.getnframes()/rate
        if abs(seconds-clip['seconds'])>.05:raise HTTPException(409,'原录音与确认区间的时长不一致，请重新核对。')
        rows.append(dict(id=clip['id'],audio=relative,text=clip['text'],split=clip['split'],duration=seconds,
            source_group=clip['source_group'],origin='original_source' if source else 'legacy_clip',
            original_sha256=expected,original_sample_rate=original_rate,sha256=digest(destination)))
        if profile['family']=='gpt-sovits' and re.search('[A-Za-z]',clip['text']):warnings.append('含英文的样本需在GPT-SoVITS文本前端确认语言与读法，不能仅凭字母自动判断。')
    for split in ['train','val']:
        selected=[r for r in rows if r['split']==split]
        if profile['family']=='gpt-sovits':
            if any(any(c in row['text'] for c in ['|','\r','\n']) for row in selected):raise HTTPException(409,'GPT-SoVITS文本不能包含竖线或换行，请先校对。')
            (folder/(split+'.list')).write_text(''.join(f"{r['audio']}|speaker0|zh|{r['text']}\n" for r in selected),encoding='utf-8')
        elif profile['family']=='cosyvoice':
            group=folder/split;group.mkdir(exist_ok=True)
            for name,lines in dict(
                **{'wav.scp':[f"{r['id']} {r['audio']}" for r in selected]},
                text=[f"{r['id']} You are a helpful assistant.<|endofprompt|>{r['text']}" for r in selected],
                utt2spk=[f"{r['id']} speaker0" for r in selected],
                spk2utt=['speaker0 '+' '.join(r['id'] for r in selected)] if selected else []).items():
                (group/name).write_text('\n'.join(lines)+'\n',encoding='utf-8')
        else:(folder/(split+'.jsonl')).write_text(''.join(json.dumps({k:r[k] for k in ['audio','text','duration']},ensure_ascii=False)+'\n' for r in selected),encoding='utf-8')
    manifest=dict(format='voice-studio-model-data-v1',model_profile=profile,data_revision=snapshot['revision'],
        sample_rate=rate,rows=rows,warnings=list(dict.fromkeys(warnings)),feature_extraction_completed=False)
    (folder/'dataset.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'READ-ME.txt').write_text(profile['name']+' 数据准备包\n从解压根目录运行官方工具以解析相对音频路径。\n已完成音频格式转换与已确认正文导出；尚未完成模型特征提取或训练。\n配套步骤：'+' → '.join(profile['tools'])+'\nCosyVoice控制前缀仅写入引擎标注，未加入用户实际读法。\n限制与来源记录见dataset.json。\n',encoding='utf-8')
    return manifest


def register_model_data(app,store):
    lock=threading.RLock();exports=store.root/'exports';exports.mkdir(exist_ok=True)

    @app.post('/api/workflows/{ident}/data-package')
    def package(ident: str):
        with lock:
            project=app.state.workflow_detail(ident)
            if project['stage']!='ready_to_train':raise HTTPException(409,'请先完成录音和待确认项，再导出训练数据。')
            snapshot=app.state.snapshot_dataset(project['dataset_id'])
            row=store.get('workflows',ident);row['snapshot_id']=snapshot['id'];store.put('workflows',row)
            profile=project.get('model_profile') or model_profile()
            with tempfile.TemporaryDirectory(prefix='model-data-',dir=exports) as temporary:
                folder=Path(temporary);manifest=export_model_data(app,store,snapshot,profile,folder)
                item=store.new('model_data_packages',workflow_id=ident,model_id=profile['id'],snapshot_id=snapshot['id'],status='preparing')
                archive=exports/(item['id']+'.zip');partial=archive.with_suffix('.partial')
                with zipfile.ZipFile(partial,'w',compression=zipfile.ZIP_DEFLATED) as z:
                    for path in folder.rglob('*'):
                        if path.is_file():z.write(path,path.relative_to(folder).as_posix())
                partial.replace(archive)
            item.update(status='ready',file=archive.name,sha256=digest(archive));store.put('model_data_packages',item)
            return dict(download_url='/api/model-data-packages/'+item['id']+'/download',warnings=manifest['warnings'],
                message='模型专用训练数据包已准备好；特征提取与训练尚未执行。')

    @app.get('/api/model-data-packages/{ident}/download')
    def download(ident: str):
        item=store.get('model_data_packages',ident)
        if item['status']!='ready':raise HTTPException(409,'数据包还未准备完成。')
        path=(exports/item['file']).resolve()
        if not path.is_relative_to(exports.resolve()) or not path.is_file() or digest(path)!=item['sha256']:raise HTTPException(409,'数据包校验失败，请重新准备。')
        return FileResponse(path,filename=item['model_id']+'-recordings.zip',media_type='application/zip')
