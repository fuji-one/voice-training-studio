from studio.device_assessment import assess_machine
from studio.model_profiles import model_profile


def inventory(**updates):
    value=dict(os='Linux',gpu_query_status='ok',gpus=[dict(name='Synthetic GPU',total_mib=24576,free_mib=21000,compute_capability='8.9')],
        ram_total_bytes=64*1024**3,disk_free_bytes=80*1024**3,
        model_environment=dict(python_exists=False,packages={},cuda_available=None,bf16_supported=None),components_ready=False)
    value.update(updates);return value


def test_gpu_without_model_python_needs_setup_and_is_not_misreported_as_no_gpu():
    report=assess_machine(inventory(),model_profile())
    assert report['hardware_status']=='candidate'
    assert report['status']=='needs_setup' and report['ready_for_training'] is False
    assert any(c['id']=='model_python' and c['status']=='missing' for c in report['checks'])


def test_no_gpu_or_failed_probe_are_not_announced_as_trainable():
    no_gpu=assess_machine(inventory(gpus=[],gpu_query_status='not_available'),model_profile())
    assert no_gpu['hardware_status']=='unavailable' and no_gpu['status']=='needs_gpu'
    failed=assess_machine(inventory(gpus=[],gpu_query_status='error'),model_profile())
    assert failed['hardware_status']=='unknown' and failed['status']=='needs_check'


def test_bf16_gate_and_unimplemented_adapter_are_separate_from_hardware():
    old=assess_machine(inventory(gpus=[dict(name='Synthetic old GPU',total_mib=16000,free_mib=14000,compute_capability='7.5')]),model_profile())
    assert old['status']=='needs_gpu'
    cosy=assess_machine(inventory(),model_profile('cosyvoice3'))
    assert cosy['hardware_status']=='candidate' and cosy['adapter_available'] is False
    assert cosy['ready_for_training'] is False


def test_tight_laptop_vram_gets_cloud_advice_and_complete_setup_still_requires_trial():
    from studio.device_assessment import MODULES
    laptop=inventory(gpus=[dict(name='Synthetic laptop',total_mib=6144,free_mib=4800,compute_capability='8.6')])
    result=assess_machine(laptop,model_profile())
    assert result['status']=='memory_constrained' and 'AutoDL' in result['message']
    ready=inventory(components_ready=True,model_environment=dict(python_exists=True,python_version='3.11.0',cuda_available=True,
        bf16_supported=True,packages={name:'2.5.1' for name in MODULES['voxcpm2']}))
    result=assess_machine(ready,model_profile())
    assert result['status']=='needs_trial' and result['ready_for_training'] is False
