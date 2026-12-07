import pytest
from studio.training_policy import trial_plan


def test_three_trials_are_ordered_independent_and_bound_to_same_revision():
    snapshot={'revision':'synthetic-revision','rows':[{'split':'train'} for _ in range(54)]+[{'split':'val'} for _ in range(6)]}
    plan=trial_plan(snapshot)
    assert len(plan['trials'])==3
    assert [t['steps'] for t in plan['trials']]==[28,56,112]
    assert plan['source_revision']=='synthetic-revision'
    assert all(0<t['valid_interval']<=t['steps'] and 0<t['warmup_steps']<t['steps'] for t in plan['trials'])


def test_missing_validation_is_rejected_without_inventing_training_plan():
    with pytest.raises(ValueError,match='来源分开'):trial_plan({'revision':'x','rows':[{'split':'train'}]})
