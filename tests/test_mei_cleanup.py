"""Проверки чистки старых каталогов PyInstaller (_MEI*) при запуске.

Запуск из корня проекта:
    python tests/test_mei_cleanup.py
"""

import atexit
import os
import shutil
import stat
import sys
import tempfile
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-mei-')
atexit.register(shutil.rmtree, TMP, True)

failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


def make_dir(name, old=True, read_only_file=False):
    path = os.path.join(TMP, name)
    os.makedirs(path, exist_ok=True)
    file_path = os.path.join(path, 'payload.bin')
    with open(file_path, 'wb') as f:
        f.write(b'x' * 16)
    if read_only_file:
        os.chmod(file_path, stat.S_IREAD)
    stamp = time.time() - 7200 if old else time.time()
    os.utime(path, (stamp, stamp))
    return path


old1 = make_dir('_MEIold111')
old2 = make_dir('_MEIabc123', read_only_file=True)
current = make_dir('_MEIcurrent123')
young = make_dir('_MEIyoung123', old=False)
other = make_dir('other-dir')
no_suffix = make_dir('_MEI')

print('1) удаляются только старые _MEI*')
removed = server._cleanup_stale_mei(
    roots=[TMP], current=current, min_age_sec=600, force=True)

check('удалено 2 каталога', removed == 2, removed)
check('старый обычный удалён', not os.path.exists(old1))
check('старый с read-only файлом удалён', not os.path.exists(old2))
check('текущий не тронут', os.path.isdir(current))
check('свежий не тронут', os.path.isdir(young))
check('посторонний каталог не тронут', os.path.isdir(other))
check('каталог без суффикса не тронут', os.path.isdir(no_suffix))

print('2) режим разработки')
# В исходниках sys.frozen нет — чистка не должна запускаться без force
removed_dev = server._cleanup_stale_mei(
    roots=[TMP], current=current, min_age_sec=0, force=False)
check('в dev-режиме ничего не удаляется', removed_dev == 0, removed_dev)

print('3) отсутствующий каталог не ломает запуск')
removed_missing = server._cleanup_stale_mei(
    roots=[os.path.join(TMP, 'missing')], current=current, force=True)
check('нет ошибки и удалений', removed_missing == 0, removed_missing)

print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
