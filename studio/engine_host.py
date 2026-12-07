"""Owned local/SSH file transport. User SSH text is parsed, never executed."""
import base64
import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import re
import secrets
import shlex
import stat
import subprocess
import threading
import time

import paramiko

class HostKeyMismatch(ValueError):
    pass


def parse_ssh_command(command):
    try:parts=shlex.split(command.strip())
    except ValueError:raise ValueError('请粘贴完整的SSH连接指令。')
    if not parts or parts.pop(0)!='ssh':raise ValueError('连接指令应以ssh开头。')
    port=22
    if parts[:1]==['-p']:
        try:port=int(parts[1]);parts=parts[2:]
        except (IndexError,ValueError):raise ValueError('SSH端口无效。')
    if len(parts)!=1 or not re.fullmatch(r'[A-Za-z0-9_.-]+@[A-Za-z0-9][A-Za-z0-9.-]*',parts[0]) or not 1<=port<=65535:
        raise ValueError('支持ssh -p 端口 用户名@主机；不要加入其他Shell命令。')
    username,host=parts[0].split('@');return dict(host=host,port=port,username=username)


def key_fingerprint(key):
    return 'SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')


class EngineHost:
    def __init__(self,settings,password='',client=None):
        self.settings=settings;self.remote=settings['kind']=='ssh';self.lock=threading.RLock();self.client=client;self.sftp=None
        self.last_used=time.monotonic()
        self.root=PurePosixPath(settings['work_root']) if self.remote else Path(settings['work_root']).resolve()
        if self.remote and not self.client:
            connection=parse_ssh_command(settings['ssh_command']);expected=settings.get('fingerprint','')
            if not password or not expected:raise ValueError('请填写实例密码，并核对服务器指纹后连接。')
            class Pinned(paramiko.MissingHostKeyPolicy):
                def missing_host_key(self,client,hostname,key):
                    if not secrets.compare_digest(key_fingerprint(key),expected):raise HostKeyMismatch('连接失败：主机指纹发生变化，请确认是否换了新实例。')
            client=paramiko.SSHClient();client.set_missing_host_key_policy(Pinned())
            try:
                client.connect(connection['host'],port=connection['port'],username=connection['username'],password=password,
                               allow_agent=False,look_for_keys=False,timeout=12,auth_timeout=12,banner_timeout=12)
                client.get_transport().set_keepalive(30);self.client=client
            except HostKeyMismatch:
                client.close();raise
            except Exception:
                client.close();raise ValueError('实例连接失败，请核对地址、指纹和密码。')
        if self.remote:
            try:self.sftp=self.client.open_sftp()
            except Exception:
                self.client.close();raise ValueError('SSH已认证，但SFTP文件传输未能建立，请检查实例服务。')

    def inspect_machine(self,source,context):
        if not self.remote:raise ValueError('这个检测入口只用于远端。')
        with self.lock:
            self.last_used=time.monotonic()
            for executable in dict.fromkeys(['python3','python',self.settings.get('python','')]):
                if not executable:continue
                command=' '.join(shlex.quote(v) for v in [executable,'-c',source,json.dumps(context)])
                _,stdout,stderr=self.client.exec_command(command,timeout=12)
                channel=stdout.channel;output=bytearray();errors=bytearray();deadline=time.monotonic()+45
                while True:
                    while channel.recv_ready():output.extend(channel.recv(8192))
                    while channel.recv_stderr_ready():errors.extend(channel.recv_stderr(8192))
                    if len(output)+len(errors)>256*1024:channel.close();raise ValueError('远端检测返回过多信息，已中止读取。')
                    if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():break
                    if time.monotonic()>deadline:channel.close();raise ValueError('远端配置检测超时，请检查实例负载后重试。')
                    time.sleep(.05)
                code=channel.recv_exit_status();channel.close()
                if code in [126,127]:continue
                if code:raise ValueError('实例未能完成配置检测，请检查Python和访问权限。')
                try:
                    result=json.loads(output.decode('utf-8'))
                    if not isinstance(result,dict):raise ValueError()
                    return result
                except (ValueError,UnicodeError):raise ValueError('远端未返回有效的配置检测结果。')
            raise ValueError('实例未找到可用的Python3，暂时不能评估配置。')

    def join(self,*parts):
        return self.guard(str(self.root.joinpath(*parts)))

    def guard(self,path):
        candidate=PurePosixPath(path) if self.remote else Path(path).resolve()
        if '..' in candidate.parts or not candidate.is_relative_to(self.root):raise ValueError('目标路径不属于本工具的训练目录。')
        return str(candidate)

    def mkdir(self,path):
        path=self.guard(path);self.last_used=time.monotonic()
        if not self.remote:Path(path).mkdir(parents=True,exist_ok=True);return
        with self.lock:
            current=PurePosixPath('/')
            for part in PurePosixPath(path).parts[1:]:
                current=current/part
                try:
                    info=self.sftp.lstat(str(current))
                    if stat.S_ISLNK(info.st_mode):raise ValueError('训练目录包含符号链接，请选择独立目录。')
                except FileNotFoundError:self.sftp.mkdir(str(current))

    def write_bytes(self,path,data):
        path=self.guard(path);self.mkdir(str(PurePosixPath(path).parent) if self.remote else str(Path(path).parent))
        with self.lock:
            temporary=path+'.'+secrets.token_hex(6)+'.partial'
            if self.remote:
                with self.sftp.open(temporary,'wb') as stream:stream.write(data)
                self.sftp.posix_rename(temporary,path)
            else:Path(temporary).write_bytes(data);Path(temporary).replace(path)
            self.last_used=time.monotonic()

    def write_json(self,path,data):self.write_bytes(path,json.dumps(data,ensure_ascii=False,indent=2).encode())

    def read_bytes(self,path,limit=4*1024*1024):
        path=self.guard(path)
        with self.lock:
            self.last_used=time.monotonic()
            if self.remote:
                with self.sftp.open(path,'rb') as stream:data=stream.read(limit+1)
            else:
                with Path(path).open('rb') as stream:data=stream.read(limit+1)
            if len(data)>limit:raise ValueError('任务文件超过读取限制。')
            return data

    def read_json(self,path):return json.loads(self.read_bytes(path).decode('utf-8'))

    def put(self,local,path):
        path=self.guard(path);self.mkdir(str(PurePosixPath(path).parent) if self.remote else str(Path(path).parent))
        with self.lock:
            self.last_used=time.monotonic()
            temporary=path+'.'+secrets.token_hex(6)+'.partial'
            if self.remote:self.sftp.put(str(local),temporary);self.sftp.posix_rename(temporary,path)
            else:
                import shutil
                if Path(local).resolve()!=Path(path).resolve():shutil.copyfile(local,temporary);Path(temporary).replace(path)

    def download(self,path,local,expected):
        path=self.guard(path);local=Path(local);local.parent.mkdir(parents=True,exist_ok=True)
        temporary=local.with_suffix(local.suffix+'.partial')
        with self.lock:
            if self.remote:self.sftp.get(path,str(temporary))
            else:
                import shutil
                shutil.copyfile(path,temporary)
            self.last_used=time.monotonic()
        from .engines.voxcpm_bridge import digest
        if digest(temporary)!=expected:raise ValueError('下载校验未通过，未标记为已完成。请重试。')
        temporary.replace(local);return local

    def launch(self,python,script,request,log,*,detached=True,timeout=120,mode=None):
        self.guard(script);self.guard(request);self.guard(log);self.last_used=time.monotonic()
        arguments=[python,script]+(['--mode',mode] if mode else [])+['--request',request]
        if not self.remote:
            flags=(subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=='nt' else 0
            with Path(log).open('ab') as output:
                process=subprocess.Popen(arguments,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                    cwd=str(self.root),start_new_session=os.name!='nt',creationflags=flags)
                if not detached:
                    try:return process.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:process.terminate();raise ValueError('环境检测超时，请稍后重试。')
                return process.pid
        launcher="import subprocess,sys; f=open(sys.argv[1],'ab'); p=subprocess.Popen(sys.argv[2:],stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,start_new_session=True); print(p.pid if sys.argv[0]=='detach' else p.wait())"
        # sys.argv[0] for -c is '-c'; encode the intended mode directly in trusted launcher text.
        launcher=launcher.replace("sys.argv[0]=='detach'",repr(detached))
        command=' '.join(shlex.quote(v) for v in [python,'-c',launcher,log,*arguments])
        with self.lock:
            _,stdout,stderr=self.client.exec_command(command,timeout=15)
            deadline=time.monotonic()+timeout
            while not stdout.channel.exit_status_ready():
                if time.monotonic()>deadline:stdout.channel.close();raise ValueError('实例检测超时，请重新连接后重试。')
                time.sleep(.1)
            if stdout.channel.recv_exit_status()!=0:raise ValueError('实例未能启动任务，请检查所选Python环境和目录。')
            result=stdout.read(1000).decode().strip()
            try:return int(result.splitlines()[-1])
            except (ValueError,IndexError):raise ValueError('实例没有返回有效任务状态。')

    def close(self):
        with self.lock:
            if self.sftp:self.sftp.close()
            if self.client:self.client.close()
