import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import pytest
from studio.__main__ import main


def test_launcher_validates_port_and_uses_requested_port_data_directory(monkeypatch,tmp_path):
    calls=[];monkeypatch.setattr('uvicorn.run',lambda *args,**kwargs:calls.append((args,kwargs)))
    with pytest.raises(SystemExit):main(['--port','0'])
    directory=tmp_path/'isolated data'
    monkeypatch.setenv('VOICE_STUDIO_HOME',str(tmp_path/'old'))
    main(['--port','9876','--data-dir',str(directory)])
    assert calls[0][1]['host']=='127.0.0.1' and calls[0][1]['port']==9876
    assert os.environ['VOICE_STUDIO_HOME']==str(directory.resolve())


def test_clean_cli_process_serves_isolated_workspace_with_unicode_path_and_boundaries(tmp_path):
    with socket.socket() as listener:listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
    directory=tmp_path/'录音工作区 with spaces';log=tmp_path/'startup.txt'
    root=Path(__file__).resolve().parents[1]
    with log.open('wb') as output:
        process=subprocess.Popen([sys.executable,'-m','studio','--port',str(port),'--data-dir',str(directory)],
            cwd=root,stdout=output,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
        try:
            with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False,timeout=1) as client:
                for _ in range(150):
                    try:
                        if client.get('/api/state').status_code==200:break
                    except httpx.HTTPError:pass
                    assert process.poll() is None,'Isolated startup failed'
                    time.sleep(.05)
                else:raise AssertionError('Isolated server did not start')
                assert client.get('/').status_code==200
                assert client.get('/api/state').json()['datasets']==[]
                assert client.post('/api/datasets',json={'name':'synthetic'}).status_code==403
                assert client.get('/api/state',headers={'Host':'untrusted.invalid'}).status_code==403
                assert client.post('/api/datasets',headers={'X-Studio-Request':'1'},json={'name':'synthetic'}).status_code==200
            assert (directory/'studio.sqlite3').is_file()
        finally:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
