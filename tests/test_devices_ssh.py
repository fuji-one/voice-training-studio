import json
import socket
import threading
import time

import paramiko
from fastapi.testclient import TestClient
from studio.app import create_app
from tests.test_device_assessment import inventory
from tests.test_workflow import HEADERS


def test_real_loopback_ssh_password_sftp_and_readonly_inspection(tmp_path):
    """Real Paramiko transport and authentication; GPU inventory is a controlled reply, not a GPU test."""
    key=paramiko.RSAKey.generate(2048);stopping=threading.Event();transports=[];channels=[];commands=[];auth=[]
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen();listener.settimeout(.2)
    port=listener.getsockname()[1]
    class Server(paramiko.ServerInterface):
        def get_allowed_auths(self,username):return 'password'
        def check_auth_password(self,username,password):
            auth.append(username)
            return paramiko.AUTH_SUCCESSFUL if username=='root' and password=='synthetic-loopback-password' else paramiko.AUTH_FAILED
        def check_channel_request(self,kind,chanid):return paramiko.OPEN_SUCCEEDED if kind=='session' else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        def check_channel_exec_request(self,channel,command):
            commands.append(command.decode('utf-8'))
            def reply():
                time.sleep(.02)
                channel.sendall(json.dumps(inventory()).encode());channel.send_exit_status(0);channel.close()
            threading.Thread(target=reply,daemon=True).start();return True
    def accept(client):
        transport=paramiko.Transport(client);transports.append(transport)
        transport.add_server_key(key);transport.set_subsystem_handler('sftp',paramiko.SFTPServer,paramiko.SFTPServerInterface)
        try:
            transport.start_server(server=Server())
            while not stopping.is_set() and transport.is_active():
                channel=transport.accept(.1)
                if channel:channels.append(channel)
        except (EOFError,OSError,paramiko.SSHException):pass
        finally:transport.close()
    def serve():
        while not stopping.is_set():
            try:client,_=listener.accept()
            except socket.timeout:continue
            except OSError:break
            threading.Thread(target=accept,args=(client,),daemon=True).start()
    thread=threading.Thread(target=serve,daemon=True);thread.start()
    try:
        with TestClient(create_app(tmp_path)) as c:
            c.headers.update(HEADERS)
            result=c.post('/api/devices/connect',json={'ssh_command':f'ssh -p {port} root@127.0.0.1','password':'synthetic-loopback-password'})
            assert result.status_code==200,result.text
            body=result.json()
            assert body['connection']['connected'] is True and body['assessment']['target']=='autodl'
            assert body['assessment']['status']=='needs_setup'
            assert commands and 'Standalone read-only inventory' in commands[0]
            assert all('synthetic-loopback-password' not in cmd for cmd in commands)
            assert auth==['root']
            assert c.post('/api/devices/disconnect',json={}).status_code==200
    finally:
        stopping.set();listener.close()
        for transport in transports:transport.close()
        thread.join(timeout=2)
