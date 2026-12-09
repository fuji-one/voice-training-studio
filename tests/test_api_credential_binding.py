import pytest
from fastapi.testclient import TestClient
from studio.app import create_app

@pytest.mark.parametrize('audio',[False,True])
@pytest.mark.parametrize('change_address',[False,True])
def test_saved_session_key_is_bound_to_its_service_address(tmp_path,audio,change_address):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update({'X-Studio-Request':'1'})
        route='/api/audio-profiles' if audio else '/api/api-profiles'
        body={'name':'Synthetic service','base_url':'https://one.invalid/v1','model':'demo','api_key':'synthetic-key'}
        if audio:body['protocol']='transcriptions'
        row=c.post(route,json=body).json();assert row['has_key']
        body.update(api_key='',base_url='https://two.invalid/v1' if change_address else 'https://one.invalid/v1/chat/completions')
        updated=c.put(route+'/'+row['id'],json=body)
        assert updated.status_code==200
        assert updated.json()['has_key'] is (not change_address)
