"""Standalone read-only inventory. Runs locally or over authenticated SSH without installing tools."""
import csv
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys


def run(arguments,timeout=12):
    return subprocess.run(arguments,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        text=True,encoding='utf-8',errors='replace',timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)


def memory_bytes():
    try:
        if os.name=='nt':
            class Memory(ctypes.Structure):
                _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(name,ctypes.c_ulonglong) for name in
                    ['total_phys','available_phys','total_page','available_page','total_virtual','available_virtual','extended']]
            value=Memory();value.length=ctypes.sizeof(value)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):return value.total_phys
        elif platform.system()=='Darwin':
            result=run(['sysctl','-n','hw.memsize'])
            if result.returncode==0:
                total=int(result.stdout.strip())
                if total>0:return total
        elif Path('/proc/meminfo').is_file():
            text=Path('/proc/meminfo').read_text();total=int(re.search(r'MemTotal:\s+(\d+)',text)[1])*1024
            for filename in ['/sys/fs/cgroup/memory.max','/sys/fs/cgroup/memory/memory.limit_in_bytes']:
                try:
                    limit=Path(filename).read_text().strip()
                    if limit.isdigit() and 0<int(limit)<total:total=int(limit)
                except OSError:pass
            return total
    except (OSError,AttributeError,TypeError,ValueError,subprocess.TimeoutExpired):pass
    return None


def query_gpus():
    executable=shutil.which('nvidia-smi')
    if not executable:return dict(gpu_query_status='not_available',gpus=[])
    try:
        for capability in [True,False]:
            fields='index,name,memory.total,memory.free,driver_version'+(',compute_cap' if capability else '')
            result=run([executable,'--query-gpu='+fields,'--format=csv,noheader,nounits'])
            if result.returncode:continue
            devices=[]
            for row in csv.reader(result.stdout.splitlines()):
                if len(row)<5:continue
                devices.append(dict(index=row[0].strip(),name=row[1].strip(),total_mib=float(row[2]),free_mib=float(row[3]),
                    driver_version=row[4].strip(),compute_capability=row[5].strip() if len(row)>5 else None))
            return dict(gpu_query_status='ok',gpus=devices)
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    return dict(gpu_query_status='error',gpus=[])


ENVIRONMENT_CODE=r'''
import importlib.util,importlib.metadata,json,sys
from pathlib import Path
c=json.loads(sys.argv[1]);sys.path[:0]=[str(Path(c['engine_root'])/'src'),c['engine_root']]
result=dict(python_exists=True,python_version=sys.version.split()[0],packages={},cuda_available=None,bf16_supported=None,gpus=[])
for name in c['modules']:
 try:
  if importlib.util.find_spec(name) is None:result['packages'][name]=None;continue
  try:result['packages'][name]=importlib.metadata.version(name)
  except importlib.metadata.PackageNotFoundError:result['packages'][name]='source'
 except (ImportError,ValueError,AttributeError):result['packages'][name]=None
if result['packages'].get('torch'):
 try:
  import torch
  result.update(torch_version=str(torch.__version__),torch_cuda_version=torch.version.cuda,cuda_available=torch.cuda.is_available())
  if result['cuda_available']:
   result['bf16_supported']=bool(torch.cuda.is_bf16_supported())
   for index in range(torch.cuda.device_count()):
    info=torch.cuda.get_device_properties(index);free,total=torch.cuda.mem_get_info(index)
    result['gpus'].append(dict(index=index,name=info.name,total_mib=total/1024**2,free_mib=free/1024**2,compute_capability=str(info.major)+'.'+str(info.minor)))
 except Exception:result['probe_error']='模型环境的PyTorch/CUDA检测未通过。'
print(json.dumps(result,ensure_ascii=False))
'''


def collect_inventory(context):
    result=dict(os=platform.system(),architecture=platform.machine(),cpu_count=os.cpu_count(),ram_total_bytes=memory_bytes(),**query_gpus())
    root=Path(context['work_root']).expanduser().resolve()
    while not root.exists() and root!=root.parent:root=root.parent
    try:result['disk_free_bytes']=shutil.disk_usage(root).free
    except OSError:result['disk_free_bytes']=None
    python=Path(context['python'])
    environment=dict(python_exists=python.is_file(),packages={},cuda_available=None,bf16_supported=None)
    if python.is_file():
        try:
            child=run([str(python),'-c',ENVIRONMENT_CODE,json.dumps(context)],timeout=25)
            if child.returncode==0 and len(child.stdout)<128*1024:environment=json.loads(child.stdout.splitlines()[-1])
            else:environment['probe_error']='模型Python环境未能完成检测。'
        except (OSError,ValueError,IndexError,subprocess.TimeoutExpired):environment['probe_error']='模型Python环境检测未完成或超时。'
    result['model_environment']=environment
    engine=Path(context['engine_root']);base=Path(context['base_root']);family=context['model_id']
    markers={
        'voxcpm2':(['scripts/train_voxcpm_finetune.py'],['config.json']),
        'gpt-sovits-v2pro':(['GPT_SoVITS/s1_train.py','GPT_SoVITS/s2_train.py'],['s1v3.ckpt','v2Pro/s2Gv2Pro.pth','v2Pro/s2Dv2Pro.pth',
            'chinese-roberta-wwm-ext-large/config.json','chinese-hubert-base/config.json']),
        'cosyvoice3':(['cosyvoice/bin/train.py'],['cosyvoice3.yaml','llm.pt','flow.pt','hift.pt','campplus.onnx','speech_tokenizer_v3.onnx']),
    }
    source_files,model_files=markers[family]
    missing=[name for name in source_files if not (engine/name).is_file()]+[name for name in model_files if not (base/name).is_file()]
    if family=='voxcpm2' and base.is_dir() and not any(p.is_file() and p.suffix in ['.safetensors','.bin','.pth'] for p in base.iterdir()):missing.append('VoxCPM2基座权重')
    result.update(components_ready=not missing,missing_components=missing,ffmpeg_available=bool(shutil.which('ffmpeg')))
    return result


if __name__=='__main__':
    print(json.dumps(collect_inventory(json.loads(sys.argv[1])),ensure_ascii=False))
