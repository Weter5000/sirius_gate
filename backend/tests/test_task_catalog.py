from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def auth(token: str) -> dict[str, str]:
    return {'Authorization': f'Bearer {token}'}


def _client(tmp_path) -> TestClient:
    settings = Settings(
        database_url=f'sqlite:///{tmp_path / "catalog.db"}',
        organizer_code='ORBIT-ADMIN',
        security_secret='test-token-secret-that-is-long',
        code_hmac_secret='test-code-secret-that-is-different',
    )
    return TestClient(create_app(settings))


def test_catalog_describes_builtin_families_for_the_builder(tmp_path):
    with _client(tmp_path) as client:
        assert client.get('/api/v1/task-families').status_code == 401
        organizer = client.post('/api/v1/access/redeem', json={'code': 'ORBIT-ADMIN'}).json()['access_token']
        catalog = client.get('/api/v1/task-families', headers=auth(organizer)).json()

    items = {item['key']: item for item in catalog['items']}
    assert set(catalog) == {'items'}
    assert [item['key'] for item in catalog['items'] if item['listed']] == [
        'geo_zendo',
        'token_zendo',
        'point_zendo',
        'grid_zendo',
        'hidden_wiring',
        'machine_reach',
        'fold_punch',
        'battleship',
        'chess_coverage',
        'geo_transform',
        'geo_probability',
    ]
    assert len(items) == 13
    assert all(not {'source', 'module', 'author'} & item.keys() for item in items.values())
    assert all(item['title'] != item['key'] and item['description'] for item in items.values())
    assert sum(item['default_weight'] for item in items.values() if item['listed']) == 106
    assert {key for key, item in items.items() if not item['listed']} == {'dice_chess', 'classic_math'}
    assert items['classic_math']['scripted_only'] is True
    assert [variant['title'] for variant in items['classic_math']['variants']] == [
        'Парадокс долей',
        'Рассадка в баре',
    ]
    assert items['machine_reach']['interactive'] is True
    assert items['geo_probability']['interactive'] is False
    assert (items['geo_zendo']['min_difficulty'], items['geo_zendo']['max_difficulty']) == (1, 5)
    assert (items['battleship']['min_difficulty'], items['battleship']['max_difficulty']) == (1, 5)


def test_external_module_reload_route_is_absent(tmp_path):
    with _client(tmp_path) as client:
        organizer = client.post('/api/v1/access/redeem', json={'code': 'ORBIT-ADMIN'}).json()['access_token']
        assert client.post('/api/v1/task-modules/reload').status_code == 404
        assert client.post('/api/v1/task-modules/reload', headers=auth(organizer)).status_code == 404
        assert '/api/v1/task-modules/reload' not in client.get('/openapi.json').json()['paths']
