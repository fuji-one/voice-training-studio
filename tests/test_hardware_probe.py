from types import SimpleNamespace
import subprocess

import pytest

from studio.engines import hardware_probe


@pytest.mark.parametrize('code,output,expected',[(0,str(16*1024**3),16*1024**3),(1,'',None),(0,'invalid',None),(0,'0',None)])
def test_macos_ram_probe_uses_system_inventory_and_keeps_failures_unknown(monkeypatch,code,output,expected):
    monkeypatch.setattr(hardware_probe,'os',SimpleNamespace(name='posix'))
    monkeypatch.setattr(hardware_probe.platform,'system',lambda:'Darwin')
    calls=[]
    def run(arguments):
        calls.append(arguments)
        return SimpleNamespace(returncode=code,stdout=output)
    monkeypatch.setattr(hardware_probe,'run',run)
    assert hardware_probe.memory_bytes()==expected
    assert calls==[['sysctl','-n','hw.memsize']]


def test_macos_inventory_timeout_is_unknown_instead_of_breaking_device_page(monkeypatch):
    monkeypatch.setattr(hardware_probe,'os',SimpleNamespace(name='posix'))
    monkeypatch.setattr(hardware_probe.platform,'system',lambda:'Darwin')
    def timeout(arguments):raise subprocess.TimeoutExpired(arguments,12)
    monkeypatch.setattr(hardware_probe,'run',timeout)
    assert hardware_probe.memory_bytes() is None
