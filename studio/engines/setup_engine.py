"""Explicit one-time installer, isolated under a dedicated engine directory."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import venv

try:
    from .voxcpm_bridge import atomic_json,digest,probe
except ImportError:
    from voxcpm_bridge import atomic_json,digest,probe


def setup(request):
    root=Path(request['root']).resolve();root.mkdir(parents=True,exist_ok=True)
    state=dict(status='running',stage='checking',message='正在检查安装位置…',started_at=time.time())
    def update(stage,message,**fields):
        state.update(stage=stage,message=message,**fields);atomic_json(root/'setup-status.json',state)
    def run(args,cwd=None):
        with (root/'setup.log').open('a',encoding='utf-8') as log:
            process=subprocess.Popen(args,cwd=cwd,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
            while process.poll() is None:
                try:control=json.loads((root/'setup-control.json').read_text(encoding='utf-8'))
                except (ValueError,OSError):control={}
                if control.get('stop') and control.get('token')==request['token']:
                    process.terminate();process.wait(timeout=30);raise InterruptedError('准备已停止，下载缓存和已有文件保留。')
                time.sleep(.5)
            if process.returncode:raise ValueError('组件安装或下载未完成。请检查网络和安装日志后重试，已有文件已保留。')
    try:
        if shutil.disk_usage(root).free<20*1024**3:raise ValueError('安装位置可用空间不足，请选择有至少二十GB可用空间的位置，或使用AutoDL。')
        repo=root/'VoxCPM';environment=root/'env'
        python=environment/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
        if not repo.exists():
            git=shutil.which('git')
            if not git:raise ValueError('环境缺少Git，请安装Git或使用包含Git的AutoDL镜像后重试。')
            update('source','正在下载官方训练组件…')
            run([git,'clone','--depth','1','https://github.com/OpenBMB/VoxCPM.git',str(repo)])
        if not (repo/'scripts/train_voxcpm_finetune.py').is_file():
            raise ValueError('安装位置已有其他内容，无法确认是VoxCPM组件；已保留原目录，请选择新的安装位置。')
        if not python.exists():
            if environment.exists() and any(environment.iterdir()):raise ValueError('环境目录已有其他内容，请选择新的安装位置。')
            update('environment','正在创建独立的模型环境…')
            venv.EnvBuilder(with_pip=True,system_site_packages=bool(request.get('inherit_packages',False))).create(environment)
        update('dependencies','正在安装模型依赖，这一步可能需要一些时间…')
        run([str(python),'-m','pip','install','-e',str(repo),'modelscope','tensorboardX'])
        update('model','正在从魔搭下载VoxCPM2基座（约五GB），首次准备完成后会重复使用…')
        result=root/'download-result.json'
        program="from modelscope import snapshot_download; import json,sys; p=snapshot_download('OpenBMB/VoxCPM2',cache_dir=sys.argv[1]); open(sys.argv[2],'w',encoding='utf-8').write(json.dumps({'base_root':p}))"
        run([str(python),'-c',program,str(root/'models'),str(result)])
        base=json.loads(result.read_text(encoding='utf-8'))['base_root']
        settings=dict(python=str(python),engine_root=str(repo),base_root=base,
                      engine_sha256=digest(repo/'scripts/train_voxcpm_finetune.py'))
        update('completed','训练组件已准备完成，可以检查GPU并进行小步测试。',status='completed',settings=settings)
    except InterruptedError as exc:update('stopped',str(exc),status='stopped')
    except Exception as exc:update('failed',str(exc),status='failed')
    return state


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',required=True);args=parser.parse_args()
    request=json.loads(Path(args.request).read_text(encoding='utf-8'));result=setup(request)
    raise SystemExit(0 if result['status']=='completed' else 2)


if __name__=='__main__':main()
