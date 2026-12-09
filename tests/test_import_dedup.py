"""Проверки дедупликации при импорте KMZ: хэш «имя + геометрия».

Запуск из корня проекта:
    python tests/test_import_dedup.py
"""

import atexit
import io
import os
import shutil
import sys
import tempfile
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server
import storage
import services  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-dedup-')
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
    server._routes.custom_folders.clear()
    server._routes._next_id = 1

client = server.app.test_client()
failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


def kml_doc(items):
    parts = []
    for name, lat, lng in items:
        parts.append(
            '<Placemark><name>' + name + '</name><LineString><coordinates>'
            + f'{lng:.9f},{lat:.9f},0 {lng + 0.001:.9f},{lat + 0.001:.9f},0'
            + '</coordinates></LineString></Placemark>'
        )
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            + ''.join(parts) + '</Document></kml>')


def make_kmz(items):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('doc.kml', kml_doc(items))
    return buf.getvalue()


def upload(items, fname='x.kmz', rel=None):
    data = {
        'files[]': (io.BytesIO(make_kmz(items)), fname),
        'paths[]': rel or fname,
    }
    return client.post('/upload', data=data, content_type='multipart/form-data')


def counts():
    return len(server._routes.all())


print('1) первая загрузка')
r = upload([('R1', 45.3, 38.1)])
body = r.get_json()
check('200', r.status_code == 200, r.status_code)
check('добавлен 1', body.get('added') == 1, body)
check('пропусков нет', body.get('skipped') == 0, body)
check('в базе 1 маршрут', counts() == 1, counts())

print('2) повторная загрузка того же файла')
r = upload([('R1', 45.3, 38.1)])
body = r.get_json()
check('добавлено 0', body.get('added') == 0, body)
check('пропущен 1', body.get('skipped') == 1, body)
check('в базе по-прежнему 1', counts() == 1, counts())

print('3) другое имя — не дубликат')
r = upload([('R2', 45.3, 38.1)])
body = r.get_json()
check('добавлен 1', body.get('added') == 1 and body.get('skipped') == 0, body)
check('в базе 2', counts() == 2, counts())

print('4) шум в координатах ниже 7 знаков')
r = upload([('R1', 45.30000001, 38.10000001)])
body = r.get_json()
check('считается дубликатом', body.get('added') == 0 and body.get('skipped') == 1, body)
check('в базе 2', counts() == 2, counts())

print('5) другая папка, но те же имя и геометрия')
r = upload([('R1', 45.3, 38.1)], rel='parent/A/x.kmz')
body = r.get_json()
check('пропущен', body.get('added') == 0 and body.get('skipped') == 1, body)
check('в базе 2', counts() == 2, counts())
first = [x for x in server._routes.all() if x.get('name') == 'R1'][0]
check('папка не появилась', first.get('folder') == '', first.get('folder'))

print('6) дубликаты внутри одного файла')
r = upload([('R1', 45.3, 38.1), ('R1', 45.3, 38.1)], fname='dup.kmz')
body = r.get_json()
check('добавлен 1', body.get('added') == 1, body)
check('второй пропущен', body.get('skipped') == 1, body)
check('в базе 3', counts() == 3, counts())

print('7) ответ всегда содержит оба счётчика')
r = upload([('R3', 45.5, 38.5)])
body = r.get_json()
check('keys', 'added' in body and 'skipped' in body, body)

server._routes.saver.cancel()
print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
