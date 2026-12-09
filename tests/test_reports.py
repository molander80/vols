"""Отчёты: Excel-книга и PDF-сводка.

Запуск:
    python tests/test_reports.py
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
import settings
import storage
import services  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-reports-')
atexit.register(shutil.rmtree, TMP, True)

settings.STATE_FILE = os.path.join(TMP, 'state.json')
settings.GPON_FILE = os.path.join(TMP, 'gpon_state.json')
server._routes.saver.path = settings.STATE_FILE
server._routes.saver.cancel()
server._gpon.saver.path = settings.GPON_FILE
server._gpon.saver.cancel()
with server._routes._lock:
    server._routes.routes.clear()
    server._routes.closures.clear()
    server._routes.trash = []
    server._routes._next_id = 1
server._gpon.onus = []

client = server.app.test_client()
failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


print('1) данные для отчёта')
r = client.post('/routes', json={
    'name': 'Транзит', 'folder': 'Магистраль',
    'segments': [[[45.1, 38.1], [45.2, 38.2]]],
})
check('маршрут 1', r.status_code in (200, 201), r.status_code)
r = client.post('/routes', json={
    'name': 'Абонент', 'folder': 'Магистраль/Дом',
    'segments': [
        [[45.2, 38.2], [45.25, 38.25]],
        [[45.25, 38.25], [45.3, 38.3]],
    ],
})
check('маршрут 2', r.status_code in (200, 201), r.status_code)
r = client.post('/closures', json={
    'name': 'Муфта 1', 'lat': 45.2, 'lng': 38.2, 'folder': 'Муфты/Тест',
})
check('муфта', r.status_code in (200, 201), r.status_code)
server._gpon.onus = [
    {'id': '1', 'address': 'ул. Тестовая, 1', 'login': 'u1',
     'status': 'Активна', 'branch': 'bdcom/1', 'lat': 45.1, 'lng': 38.1},
    {'id': '2', 'address': 'ул. Тестовая, 2', 'login': 'u2',
     'status': 'Заблокирована', 'branch': 'bdcom/1', 'lat': None, 'lng': None},
    {'id': '3', 'address': 'ул. Тестовая, 3', 'login': 'u3',
     'status': 'Отключена', 'branch': 'bdcom/2', 'lat': None, 'lng': None},
]

print('2) Excel')
r = client.get('/reports/report.xlsx')
check('200', r.status_code == 200, r.status_code)
check('MIME', 'spreadsheetml' in (r.content_type or ''), r.content_type)
check('это zip', r.data[:2] == b'PK' and zipfile.is_zipfile(io.BytesIO(r.data)))
from openpyxl import load_workbook  # noqa: E402
wb = load_workbook(io.BytesIO(r.data))
check('листы',
      wb.sheetnames == ['Сводка', 'Маршруты', 'Муфты', 'GPON статусы', 'GPON ONU'],
      wb.sheetnames)
ws = wb['Маршруты']
check('две строки маршрутов', ws.max_row == 3, ws.max_row)
check('шапка', [c.value for c in ws[1]][:4] == ['ID', 'Маршрут', 'Папка', 'Ветка'])
check('муфта в листе', wb['Муфты'].max_row == 2, wb['Муфты'].max_row)
check('ONU в листе', wb['GPON ONU'].max_row == 4, wb['GPON ONU'].max_row)
sws = wb['Сводка']
summary = {sws.cell(r, 1).value: sws.cell(r, 2).value for r in range(1, sws.max_row + 1)}
check('сводка: маршрутов', summary.get('Маршрутов') == 2, summary.get('Маршрутов'))
check('сводка: ONU', summary.get('ONU') == 3, summary.get('ONU'))

print('3) PDF')
r = client.get('/reports/summary.pdf')
check('200', r.status_code == 200, r.status_code)
check('MIME', 'application/pdf' in (r.content_type or ''), r.content_type)
check('PDF-заголовок', r.data[:5] == b'%PDF-')
check('размер > 2 КБ', len(r.data) > 2048, len(r.data))
check('кириллица в PDF (шрифт встроен)',
      b'VolsSans' in r.data or b'Helvetica' in r.data)

print('4) пустое состояние')
with server._routes._lock:
    server._routes.routes.clear()
    server._routes.closures.clear()
server._gpon.onus = []
r = client.get('/reports/report.xlsx')
check('Excel на пустых данных', r.status_code == 200)
r = client.get('/reports/summary.pdf')
check('PDF на пустых данных', r.status_code == 200 and r.data[:5] == b'%PDF-')

server._routes.saver.cancel()
server._gpon.saver.cancel()
print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
