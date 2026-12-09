"""Проверки версии, схемы состояния и цветов в экспорте KMZ.

Запуск из корня проекта:
    python tests/test_meta.py
"""

import atexit
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server
import settings
import storage
import services  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-meta-')
atexit.register(shutil.rmtree, TMP, True)

settings.STATE_FILE = os.path.join(TMP, 'state.json')
server._routes.saver.path = settings.STATE_FILE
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


print('1) версия приложения')
r = client.get('/version')
body = r.get_json()
check('200', r.status_code == 200, r.status_code)
check('version', isinstance(body.get('version'), str) and body['version'], body)
check('schema = 1', body.get('schema') == 1, body.get('schema'))
check('python указан', bool(body.get('python')), body.get('python'))
check('frozen — bool', isinstance(body.get('frozen'), bool), body.get('frozen'))

print('2) схема состояния')
check('payload содержит schemaVersion',
      server._routes._payload().get('schemaVersion') == server.SCHEMA_VERSION)
check('схема 1 принимается',
      server._validate_routes_state({'routes': [], 'schemaVersion': 1}) is None)
check('дробная схема отклоняется',
      server._validate_routes_state({'routes': [], 'schemaVersion': 'x'}) is not None)
check('будущая схема отклоняется',
      server._validate_routes_state({'routes': [], 'schemaVersion': 99}) is not None)

print('3) цвета линий для KML')
color = server._route_kml_color('Тестовый маршрут')
check('формат aabbggrr', bool(re.match(r'^ff[0-9a-f]{6}$', color)), color)
check('детерминирован',
      color == server._route_kml_color('Тестовый маршрут'))
red = server._route_kml_color('')
check('пустое имя — валидный цвет', bool(re.match(r'^ff[0-9a-f]{6}$', red)), red)
b_ch = int(red[2:4], 16)
g_ch = int(red[4:6], 16)
r_ch = int(red[6:8], 16)
check('оттенок 0 — красный', r_ch > g_ch and abs(g_ch - b_ch) <= 1,
      (r_ch, g_ch, b_ch))

print('4) стили в экспорте KMZ')
route = client.post('/routes', json={
    'name': 'Цветной маршрут',
    'segments': [[[45.1, 38.1], [45.2, 38.2]]],
}).get_json()
r = client.post('/export', json={'ids': [route['id']], 'group_by_branch': False})
check('экспорт 200', r.status_code == 200, r.status_code)
with zipfile.ZipFile(io.BytesIO(r.data)) as z:
    kml = z.read('doc.kml').decode('utf-8')
check('есть LineStyle', bool(re.search(r'<LineStyle\b', kml)))
check('есть цвет', '<color>ff' in kml, kml[:80])

print('5) состояние без schemaVersion читается')
with open(settings.STATE_FILE, 'w', encoding='utf-8') as f:
    json.dump({'routes': [], 'customFolders': [], 'closures': []}, f)
server._routes.load()
check('схема подставлена при загрузке',
      server._routes._payload().get('schemaVersion') == server.SCHEMA_VERSION)

print('5б) защита Excel от формул')
check('= экранируется', server._xlsx_safe('=SUM(A1)') == "'=SUM(A1)")
check('+ экранируется', server._xlsx_safe('+1') == "'+1")
check('обычный текст не меняется', server._xlsx_safe('Дом 1') == 'Дом 1')

print('6) blueprints')
check('семь blueprints',
      sorted(server.app.blueprints) == ['closures', 'gpon', 'kmz', 'maps', 'pages', 'reports', 'state'],
      sorted(server.app.blueprints))
check('маршруты зарегистрированы',
      len([r for r in server.app.url_map.iter_rules() if r.endpoint != 'static']) >= 40)

server._routes.saver.cancel()
print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
