import pytest

from studio.engines.campaign_worker import validate_experiments


def request(tmp_path):
    root=tmp_path/'campaign'
    return dict(mode='training',model_id='voxcpm2',base_root=str(tmp_path/'base'),root=str(root),
        trials=[dict(index=i,model_id='voxcpm2',config=dict(num_iters=(i+1)*10,
            pretrained_path=str(tmp_path/'base'),train_manifest=str(root/'data/train.jsonl'),val_manifest=str(root/'data/val.jsonl'),
            save_path=str(root/f'trial_{i}'/'checkpoints'))) for i in range(3)])


def test_only_one_model_same_base_and_same_data_in_three_independent_outputs(tmp_path):
    validate_experiments(request(tmp_path))


@pytest.mark.parametrize('change',[
    lambda r:r['trials'][1].update(model_id='cosyvoice3'),
    lambda r:r['trials'][1]['config'].update(pretrained_path=r['trials'][0]['config']['save_path']),
    lambda r:r['trials'][1]['config'].update(train_manifest='other-data.jsonl'),
    lambda r:r['trials'][1]['config'].update(save_path=r['trials'][0]['config']['save_path']),
    lambda r:r['trials'].pop(),
])
def test_mixed_models_cross_trial_continuation_or_shared_outputs_are_rejected(tmp_path,change):
    r=request(tmp_path);change(r)
    with pytest.raises(ValueError):validate_experiments(r)
