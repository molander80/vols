"""PDF-фрагмент карты: маршрут, буфер, GPON и муфты.

Запуск:
    python tests/test_map_report.py
"""

import atexit
import io
import os
import shutil
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server
import settings
import storage
import map_render
import services  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-map-pdf-')
atexit.register(shutil.rmtree, TMP, True)

settings.STATE_FILE = os.path.join(TMP, 'state.json')
server._routes.saver.path = settings.STATE_FILE
server._routes.saver.cancel()
with server._routes._lock:
    server._routes.routes.clear()
    server._routes.closures.clear()
    server._routes.trash = []
    server._routes._next_id = 1

client = server.app.test_client()
failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


print('1) геометрия кадра')
bbox = (45.0, 38.0, 45.02, 38.02)
expanded = server._expand_bbox(bbox, 200)
check('буфер расширяет bbox',
      expanded[0] < bbox[0] and expanded[1] < bbox[1]
      and expanded[2] > bbox[2] and expanded[3] > bbox[3], expanded)
zoom = server._zoom_for_bbox(bbox)
check('зум в разумных пределах', 11 <= zoom <= 18, zoom)
check('пиксели обратимы',
      abs(server._px_to_lat(server._lat_to_px(45.01, 15), 15) - 45.01) < 1e-6)

print('2) данные')
route = client.post('/routes', json={
    'name': 'Участок оптики', 'folder': 'Магистраль',
    'segments': [
        [[45.0, 38.0], [45.01, 38.01]],
        [[45.01, 38.01], [45.02, 38.02]],
    ],
}).get_json()
check('маршрут создан', route and route.get('id'), route)
r = client.post('/closures', json={
    'name': 'Муфта A', 'lat': 45.01, 'lng': 38.01, 'folder': 'Муфты',
})
check('муфта создана', r.status_code in (200, 201), r.status_code)

onus = [
    {'address': 'ул. Тестовая, 1', 'login': 'u1', 'branch': 'bdcom/1',
     'status': 'Активна', 'lat': 45.005, 'lng': 38.005},
    {'address': 'ул. Тестовая, 2', 'login': 'u2', 'branch': 'bdcom/1',
     'status': 'Заблокирована', 'lat': 45.015, 'lng': 38.015},
]

print('2б) сортировка ONU по веткам')
mixed = [
    {'branch': 'bdcom/GPON0/10', 'address': 'дом 10'},
    {'branch': 'bdcom/GPON0/2', 'address': 'дом 2'},
    {'branch': 'bdcom/GPON0/10', 'address': 'дом 2'},
    {'branch': 'bdcom/GPON0/2', 'address': 'дом 10'},
]
ordered = server._sort_onus_for_report(mixed)
check('сначала ветка, потом адрес',
      [(o['branch'], o['address']) for o in ordered] == [
          ('bdcom/GPON0/2', 'дом 2'),
          ('bdcom/GPON0/2', 'дом 10'),
          ('bdcom/GPON0/10', 'дом 2'),
          ('bdcom/GPON0/10', 'дом 10'),
      ], [(o['branch'], o['address']) for o in ordered])

print('3) PDF по маршруту')
r = client.post('/reports/map.pdf', json={
    'route_ids': [route['id']],
    'buffer_m': 150,
    'include_gpon': True,
    'include_list': True,
    'onus': onus,
    'base': {'kind': 'none'},
    'title': 'PDF участка: <Тест> & "кавычки"',
})
check('200', r.status_code == 200, r.status_code)
check('MIME', 'application/pdf' in (r.content_type or ''), r.content_type)
check('PDF-заголовок', r.data[:5] == b'%PDF-')
check('размер > 5 КБ', len(r.data) > 5000, len(r.data))

print('4) PDF по bbox без маршрута')
r = client.post('/reports/map.pdf', json={
    'bbox': [45.0, 38.0, 45.02, 38.02],
    'buffer_m': 0,
    'include_gpon': True,
    'include_list': False,
    'onus': onus,
    'base': {'kind': 'none'},
})
check('200', r.status_code == 200, r.status_code)
check('PDF', r.data[:5] == b'%PDF-')

print('5) ошибки и границы')
r = client.post('/reports/map.pdf', json={})
check('без bbox и маршрутов — 400', r.status_code == 400, r.status_code)
r = client.post('/reports/map.pdf', json={
    'bbox': [10, 10, 5, 5],
    'base': {'kind': 'none'},
})
check('неверный bbox — 400', r.status_code == 400, r.status_code)
r = client.post('/reports/map.pdf', json={
    'route_ids': [route['id']], 'buffer_m': -100,
    'include_gpon': False, 'onus': onus, 'base': {'kind': 'none'},
})
check('GPON отключён, буфер 0 — 200', r.status_code == 200, r.status_code)


print('6) локальный MBTiles')
import sqlite3  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

maps_dir = os.path.join(TMP, 'maps')
os.makedirs(maps_dir, exist_ok=True)
settings.MAPS_DIR = maps_dir
mbtiles = os.path.join(maps_dir, 'test.mbtiles')
conn = sqlite3.connect(mbtiles)
conn.execute('CREATE TABLE metadata (name TEXT, value TEXT)')
conn.execute('CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, '
             'tile_row INTEGER, tile_data BLOB)')
conn.executemany('INSERT INTO metadata VALUES (?, ?)',
                 [('minzoom', '14'), ('maxzoom', '16'), ('name', 'Тестовая карта')])
z = 15
tx = int(server._lon_to_px(38.05, z) // 256)
ty = int(server._lat_to_px(45.31, z) // 256)
tile = Image.new('RGB', (256, 256), '#dbeafe')
d = ImageDraw.Draw(tile)
d.rectangle((10, 10, 246, 246), outline='#2563eb', width=3)
buf = io.BytesIO()
tile.save(buf, format='PNG')
conn.execute('INSERT INTO tiles VALUES (?, ?, ?, ?)',
             (z, tx, 2 ** z - 1 - ty, buf.getvalue()))
conn.commit()
conn.close()
r = client.post('/reports/map.pdf', json={
    'route_ids': [route['id']], 'buffer_m': 0,
    'include_gpon': False, 'include_list': False,
    'base': {'kind': 'local', 'name': 'test.mbtiles'},
})
check('локальный MBTiles — 200', r.status_code == 200, r.status_code)
check('локальный PDF', r.data[:5] == b'%PDF-')
server._routes.saver.cancel()
print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
