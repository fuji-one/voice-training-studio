import json
from pathlib import Path

import pytest

from studio.engines.voxcpm_bridge import BestCheckpoint,verify_checkpoint,normalize_tts_text


def save_fake(folder,step):
    checkpoint=folder/f'step_{step:07d}';checkpoint.mkdir(parents=True)
    (checkpoint/'lora_weights.safetensors').write_bytes(b'synthetic-test-weights-'+str(step).encode())
    (checkpoint/'lora_config.json').write_text(json.dumps({'base_model':'openbmb/VoxCPM2','lora_config':{'r':32}}))
    return checkpoint


def test_middle_best_is_saved_and_final_worse_loss_does_not_replace_it(tmp_path):
    best=BestCheckpoint(tmp_path,'protocol-one')
    assert best.consider(.9,10,lambda folder:save_fake(folder,10))
    assert best.consider(.7,20,lambda folder:save_fake(folder,20))
    assert not best.consider(.8,30,lambda folder:save_fake(folder,30))
    manifest=json.loads((tmp_path/'best.json').read_text())
    assert manifest['completed_updates']==20 and manifest['loss']==.7
    assert verify_checkpoint(tmp_path,manifest)
    resumed=BestCheckpoint(tmp_path,'protocol-one')
    assert resumed.best['completed_updates']==20


def test_corrupt_or_missing_weights_cannot_be_declared_a_best_candidate(tmp_path):
    best=BestCheckpoint(tmp_path,'protocol-one')
    with pytest.raises(ValueError):best.consider(float('nan'),10,lambda folder:save_fake(folder,10))
    best.consider(.7,20,lambda folder:save_fake(folder,20))
    manifest=best.best
    weight=next(p for p in manifest['files'] if p.endswith('.safetensors'))
    (tmp_path/weight).write_bytes(b'corrupted')
    with pytest.raises(ValueError):verify_checkpoint(tmp_path,manifest)


def test_tts_number_normalization_keeps_punctuation_and_english():
    result=normalize_tts_text('2026年，OpenAI 的预算是2026元，效率提高15%。')
    assert result=='二零二六年，OpenAI 的预算是二千零二十六元，效率提高百分之十五。'
