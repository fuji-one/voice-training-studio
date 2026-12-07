"""Generate declared same-condition candidates and prepare comparable playback copies."""
import argparse
import array
import json
import math
from pathlib import Path
import sys
import time
import wave

try:
    from .campaign_worker import run_child
    from .voxcpm_bridge import atomic_json,digest,verify_checkpoint
except ImportError:
    from campaign_worker import run_child
    from voxcpm_bridge import atomic_json,digest,verify_checkpoint


def read_pcm(path):
    with wave.open(str(path),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,48000):raise ValueError('试听音频格式不一致。')
        values=array.array('h',w.readframes(w.getnframes()))
    if sys.byteorder!='little':values.byteswap()
    if not values:raise ValueError('试听音频为空。')
    return values


def match_audio_levels(paths,output):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    audio=[read_pcm(p) for p in paths]
    levels=[math.sqrt(sum(v*v for v in values)/len(values)) for values in audio]
    peaks=[max(map(abs,values)) for values in audio]
    if any(value<=0 for value in levels) or any(value==0 for value in peaks):raise ValueError('试听音频接近静音。')
    target=min(3276.7,min(30000*level/peak for level,peak in zip(levels,peaks)))
    result=[]
    for index,(values,level) in enumerate(zip(audio,levels)):
        samples=array.array('h',(round(v*target/level) for v in values))
        if sys.byteorder!='little':samples.byteswap()
        path=output/f'candidate_{index}.wav'
        with wave.open(str(path),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(samples.tobytes())
        result.append(path)
    return result


def run_audition(request):
    root=Path(request['root']).resolve();root.mkdir(parents=True,exist_ok=True)
    bridge=Path(__file__).with_name('voxcpm_bridge.py')
    state=dict(id=request['id'],token=request['token'],status='running',completed_count=0,variants=[],started_at=time.time())
    def write():atomic_json(root/'status.json',state)
    write()
    try:
        raw=[]
        for variant in request['variants']:
            if request.get('bridge_sha256') and digest(bridge)!=request['bridge_sha256']:raise ValueError('试听组件校验不同，请重新准备试听。')
            folder=root/variant['id'];folder.mkdir()
            checkpoint_root=Path(variant['checkpoint_root']).resolve();verify_checkpoint(checkpoint_root,variant['best'])
            checkpoint=(checkpoint_root/variant['best']['checkpoint']).resolve()
            infer={k:request[k] for k in ['engine_root','base_root','text','reference_wav','reference_text','seed','cfg','inference_steps']}
            infer.update(checkpoint=str(checkpoint),output_wav=str(folder/'raw.wav'),response_path=str(folder/'result.json'))
            infer['base_files']=request.get('base_files',{})
            request_path=folder/'request.json';atomic_json(request_path,infer)
            progress=dict(id=variant['id'],status='running');state['current_variant']=variant['id'];write()
            code,cancelled=run_child([request['python'],str(bridge),'--mode','infer','--request',str(request_path)],folder,progress,write,request['token'])
            if cancelled:state['status']='stopped';write();return state
            if code:raise ValueError('一份试听未生成成功，已有音频已保留，可检查环境后重试。')
            result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
            if digest(folder/'raw.wav')!=result['sha256']:raise ValueError('试听文件校验不一致。')
            raw.append(folder/'raw.wav')
            state['variants'].append(dict(id=variant['id'],trial_index=variant['trial_index'],raw_sha256=result['sha256'],spoken_text=result['spoken_text']))
            state['completed_count']+=1;write()
        normalized=match_audio_levels(raw,root/'playback')
        for variant,path in zip(state['variants'],normalized):
            variant.update(file=path.relative_to(root).as_posix(),sha256=digest(path),seconds=len(read_pcm(path))/48000)
        state.update(status='completed',finished_at=time.time(),level_policy='common-rms-peak-safe-v1');write();return state
    except Exception as exc:
        state.update(status='failed',message=str(exc));write();return state


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',required=True);args=parser.parse_args()
    result=run_audition(json.loads(Path(args.request).read_text(encoding='utf-8')))
    raise SystemExit(0 if result['status']=='completed' else 2)


if __name__=='__main__':main()
