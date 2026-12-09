"""Проверки автобэкапа state.json: старт, дедупликация, ротация, импорт.

Запуск из корня проекта:
    python tests/test_backups.py
"""

import atexit
import glob
import io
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
import services
import blueprints.state as state_mod  # noqa: E402

failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


def write_state(path, marker):
    payload = {
        'next_id': marker,
        'routes': [],
        'customFolders': [f'папка-{marker}'],
        'closures': [],
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)


print('1) снимок при старте')
TMP = tempfile.mkdtemp(prefix='vols-backup-')
atexit.register(shutil.rmtree, TMP, True)
storage.STATE_FILE = os.path.join(TMP, 'state.json')
state_mod.STATE_FILE = storage.STATE_FILE
BACKUP1 = os.path.join(TMP, 'backups')

check('нет файла — нет копии', server._state_backup('startup') is None)

write_state(storage.STATE_FILE, 1)
first = server._state_backup('startup')
check('копия создана', bool(first) and os.path.isfile(first), first)
check('копия в data/backups', first and os.path.dirname(first) == BACKUP1)
check('содержимое совпадает',
      open(first, 'rb').read() == open(storage.STATE_FILE, 'rb').read())

print('2) без дублей')
again = server._state_backup('startup')
check('повторный снимок не создаётся', again is None, again)
check('файлов ровно один', len(glob.glob(os.path.join(BACKUP1, 'state-*.json'))) == 1)

print('3) ротация до 10 копий')
for marker in range(2, 16):
    write_state(storage.STATE_FILE, marker)
    server._state_backup('startup')

backups = sorted(glob.glob(os.path.join(BACKUP1, 'state-*.json')))
check('осталось 10 копий', len(backups) == 10, len(backups))
check('самая свежая — последнее состояние',
      json.load(open(backups[-1], encoding='utf-8'))['next_id'] == 15,
      json.load(open(backups[-1], encoding='utf-8'))['next_id'])
check('старые удалены',
      json.load(open(backups[0], encoding='utf-8'))['next_id'] == 6,
      json.load(open(backups[0], encoding='utf-8'))['next_id'])

print('4) бэкап перед импортом')
TMP2 = tempfile.mkdtemp(prefix='vols-backup-import-')
atexit.register(shutil.rmtree, TMP2, True)
storage.STATE_FILE = os.path.join(TMP2, 'state.json')
state_mod.STATE_FILE = storage.STATE_FILE
BACKUP2 = os.path.join(TMP2, 'backups')
write_state(storage.STATE_FILE, 42)
old_bytes = open(storage.STATE_FILE, 'rb').read()

client = server.app.test_client()
new_payload = {'next_id': 7, 'routes': [], 'customFolders': ['Импорт'], 'closures': []}
r = client.post(
    '/state/import',
    data={'file': (io.BytesIO(json.dumps(new_payload).encode('utf-8')), 'state.json')},
    content_type='multipart/form-data',
)
check('импорт принят', r.status_code == 200, r.get_json())

backups = sorted(glob.glob(os.path.join(BACKUP2, 'state-*.json')))
check('бэкап создан', len(backups) == 1, backups)
check('в бэкапе прежнее состояние', open(backups[0], 'rb').read() == old_bytes)
check('состояние заменено',
      json.load(open(storage.STATE_FILE, encoding='utf-8'))['next_id'] == 7)

shutil.rmtree(TMP, ignore_errors=True)
shutil.rmtree(TMP2, ignore_errors=True)

print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
