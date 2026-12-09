"""Проверки корзины: удаление в корзину, восстановление, очистка.

Запуск из корня проекта:
    python tests/test_trash.py
"""

import atexit
import json
import os
import shutil
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server
import storage
import services  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-trash-')
atexit.register(shutil.rmtree, TMP, True)

storage.STATE_FILE = os.path.join(TMP, 'state.json')
storage.UPLOAD_DIR = os.path.join(TMP, 'uploads')
import blueprints.kmz as kmz_mod
kmz_mod.UPLOAD_DIR = storage.UPLOAD_DIR
os.makedirs(storage.UPLOAD_DIR, exist_ok=True)
server._routes.saver.path = storage.STATE_FILE
server._routes.saver.cancel()
with server._routes._lock:
    server._routes.routes.clear()
    server._routes.closures.clear()
    server._routes.trash = []
    server._routes.custom_folders.clear()
    server._routes._next_id = 1

client = server.app.test_client()
failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


def trash_count():
    return len(server._routes.trash)


def make_route(name='Транзит'):
    r = client.post('/routes', json={
        'name': name,
        'segments': [[[45.1, 38.1], [45.2, 38.2]]],
    })
    return r.get_json()


def make_closure(name='Муфта Т'):
    r = client.post('/closures', json={'name': name, 'lat': 45.3, 'lng': 38.3})
    return r.get_json()


print('1) удаление маршрута')
route = make_route()
r = client.delete(f"/route/{route['id']}")
check('200', r.status_code == 200, r.status_code)
check('маршрут убран', all(x['id'] != route['id'] for x in client.get('/routes').get_json()))
body = client.get('/trash').get_json()
check('в корзине 1', body.get('count') == 1, body)
check('тип route', body['items'][0].get('type') == 'route', body['items'][0])
check('имя сохранено', body['items'][0].get('name') == 'Транзит', body['items'][0])

print('2) восстановление маршрута')
r = client.post('/trash/restore', json={'tids': [body['items'][0]['tid']]})
body2 = r.get_json()
check('восстановлен 1', body2.get('routes') == 1, body2)
check('в корзине пусто', trash_count() == 0, trash_count())
restored = [x for x in client.get('/routes').get_json() if x['id'] == route['id']]
check('маршрут вернулся с тем же id', len(restored) == 1, restored)
check('геометрия на месте', bool(restored and restored[0].get('segments')), restored)

print('3) удаление и восстановление муфты')
closure = make_closure()
r = client.delete(f"/closures/{closure['id']}")
check('удалена', r.status_code == 200, r.status_code)
body = client.get('/trash').get_json()
check('в корзине 1', body.get('count') == 1, body)
check('тип closure', body['items'][0].get('type') == 'closure', body['items'][0])
r = client.post('/trash/restore', json={'tids': [body['items'][0]['tid']]})
body2 = r.get_json()
check('восстановлена 1', body2.get('closures') == 1, body2)
found = [c for c in client.get('/closures').get_json() if c['id'] == closure['id']]
check('муфта вернулась', len(found) == 1 and found[0]['lat'] == 45.3, found)

print('4) массовое удаление муфт')
ids = [make_closure(f'Муфта {i}')['id'] for i in range(2)]
r = client.post('/closures/delete', json={'ids': ids})
check('удалено 2', r.get_json().get('deleted') == 2, r.get_json())
check('в корзине 2', trash_count() == 2, trash_count())
r = client.post('/trash/restore', json={})
body2 = r.get_json()
check('восстановлено 2', body2.get('closures') == 2, body2)
check('корзина пуста', trash_count() == 0, trash_count())

print('5) очистка корзины')
route2 = make_route('Удалить навсегда')
client.delete(f"/route/{route2['id']}")
check('в корзине 1', trash_count() == 1, trash_count())
r = client.delete('/trash', json={})
check('очищено 1', r.get_json().get('purged') == 1, r.get_json())
check('корзина пуста', trash_count() == 0, trash_count())
check('маршрут не вернулся',
      all(x['id'] != route2['id'] for x in client.get('/routes').get_json()))

print('6) корзина сохраняется в state.json')
route3 = make_route('Для файла')
client.delete(f"/route/{route3['id']}")
server._routes.saver.flush()
with open(storage.STATE_FILE, encoding='utf-8') as f:
    saved = json.load(f)
check('trash в файле', len(saved.get('trash', [])) == 1, saved.get('trash'))
check('данные удалённого в файле',
      saved['trash'][0]['data'].get('name') == 'Для файла', saved['trash'][0])

print('7) валидатор состояния')
bad = server._validate_routes_state({'routes': [], 'trash': [{'type': 'bad', 'data': {}}]})
check('неверный тип отклоняется', bad is not None, bad)

server._routes.saver.cancel()
print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
