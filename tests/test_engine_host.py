import pytest
from studio.engine_host import parse_ssh_command,EngineHost,key_fingerprint


def test_ssh_command_is_parsed_as_data_not_executed_as_shell():
    assert parse_ssh_command('ssh -p 12345 root@example.invalid')==dict(host='example.invalid',port=12345,username='root')
    for text in ['ssh root@example.invalid; whoami','ssh -o ProxyCommand=evil root@example.invalid','ssh -p 0 root@example.invalid']:
        with pytest.raises(ValueError):parse_ssh_command(text)


def test_local_transport_roundtrips_only_owned_json_paths(tmp_path):
    host=EngineHost({'kind':'local','work_root':str(tmp_path)})
    path=host.join('jobs','one','status.json')
    host.write_json(path,{'status':'running'})
    assert host.read_json(path)=={'status':'running'}
    with pytest.raises(ValueError):host.write_json(str(tmp_path.parent/'outside.json'),{})


def test_remote_connection_pins_key_before_accepting_authentication(monkeypatch):
    class Key:
        def asbytes(self):return b'synthetic-training-host'
    class Transport:
        def set_keepalive(self,value):pass
    class Client:
        def set_missing_host_key_policy(self,policy):self.policy=policy
        def connect(self,host,**kwargs):
            assert host=='example.invalid' and kwargs['port']==12345
            self.policy.missing_host_key(self,host,Key())
        def get_transport(self):return Transport()
        def open_sftp(self):return None
        def close(self):pass
    monkeypatch.setattr('paramiko.SSHClient',Client)
    settings={'kind':'ssh','work_root':'/tmp/voice-test','ssh_command':'ssh -p 12345 root@example.invalid','fingerprint':'SHA256:wrong'}
    with pytest.raises(ValueError,match='连接失败'):EngineHost(settings,password='synthetic-password')
    host=EngineHost({**settings,'fingerprint':key_fingerprint(Key())},password='synthetic-password')
    host.close()
