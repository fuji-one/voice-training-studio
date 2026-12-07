"""Never initialize the import-time default app against a developer's recordings."""
import os
import tempfile

_original_home=None
_bootstrap=None

def pytest_configure(config):
    global _original_home,_bootstrap
    _original_home=os.environ.get('VOICE_STUDIO_HOME')
    _bootstrap=tempfile.TemporaryDirectory(prefix='voice-studio-test-bootstrap-')
    os.environ['VOICE_STUDIO_HOME']=_bootstrap.name

def pytest_unconfigure(config):
    if _original_home is None:os.environ.pop('VOICE_STUDIO_HOME',None)
    else:os.environ['VOICE_STUDIO_HOME']=_original_home
    if _bootstrap:_bootstrap.cleanup()
