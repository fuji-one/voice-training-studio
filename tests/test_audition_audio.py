import io
import math
import struct
import wave

from studio.engines.audition_worker import match_audio_levels


def write_tone(path,amplitude):
    with wave.open(str(path),'wb') as w:
        w.setparams((1,2,48000,0,'NONE','not compressed'))
        w.writeframes(b''.join(struct.pack('<h',int(amplitude*math.sin(2*math.pi*220*i/48000))) for i in range(4800)))


def rms(path):
    with wave.open(str(path),'rb') as w:values=struct.unpack('<'+'h'*w.getnframes(),w.readframes(w.getnframes()))
    return math.sqrt(sum(v*v for v in values)/len(values))


def test_audio_comparison_uses_one_level_policy_and_retains_originals(tmp_path):
    raw=[]
    for index,amplitude in enumerate([2000,5000,10000]):
        path=tmp_path/f'raw-{index}.wav';write_tone(path,amplitude);raw.append(path)
    before=[p.read_bytes() for p in raw]
    normalized=match_audio_levels(raw,tmp_path/'normalized')
    values=[rms(p) for p in normalized]
    assert max(values)-min(values)<2
    assert [p.read_bytes() for p in raw]==before
