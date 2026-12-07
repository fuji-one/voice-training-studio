from urllib.parse import urlsplit

import httpx
from fastapi.testclient import TestClient

from studio.app import create_app
from tests.test_workflow import HEADERS, tone


def test_isolated_mobile_upload_and_revocation(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.headers.update(HEADERS)
        ds = c.post('/api/datasets', json={'name': 'Pair target'}).json()['id']
        r = c.post('/api/mobile/pairings', json={'dataset_id': ds, 'advertised_host': '127.0.0.1'})
        assert r.status_code == 200, r.text
        p = r.json()
        assert p['url'].startswith('http://127.0.0.1:')
        assert c.get('/api/mobile/pairings/'+p['id']+'/qr').headers['content-type'].startswith('image/svg+xml')
        url = urlsplit(p['url'])
        base = f'{url.scheme}://{url.netloc}'
        with httpx.Client(base_url=base, trust_env=False, timeout=5) as phone:
            assert phone.get('/').status_code == 200
            assert phone.get('/api/state').status_code == 404
            assert phone.get('/api/api-profiles').status_code == 404
            assert phone.get('/docs').status_code == 404
            token = url.fragment
            assert token and token not in url.query
            assert phone.post('/upload', files={'audio': ('phone.wav', tone())}).status_code == 401
            assert phone.post('/upload', headers={'Authorization': 'Bearer '+token, 'Origin': 'https://evil.invalid'},
                files={'audio': ('phone.wav', tone())}).status_code == 403
            response = phone.post('/upload', headers={'Authorization': 'Bearer '+token},
                files={'audio': ('phone.wav', tone())})
            assert response.status_code == 200, response.text
            assert response.json()['received'] is True
            assert 'raw_file' not in response.json()
            assert c.get('/api/datasets/'+ds+'/sources').json()[0]['origin'] == 'phone'
        assert c.post('/api/mobile/pairings/'+p['id']+'/stop').status_code == 200
        assert c.get('/api/mobile/pairings/'+p['id']+'/qr').status_code == 410
        assert token.encode() not in c.app.state.store.root.joinpath('studio.sqlite3').read_bytes()
