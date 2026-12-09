"""Атомарная запись, резервные копии и DebouncedSaver."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import glob
import hashlib
import json
import os
import shutil
import threading
import time
import types

import settings

class DebouncedSaver:
    """
    Ленивая запись JSON-файла:
      - mark_dirty()  ставит флаг и запускает таймер (если ещё не запущен);
      - flush()       сбрасывает флаг и пишет на диск;
      - save_now()    пишет принудительно;
      - _payload_fn() возвращает dict, который будет сериализован.

    Все методы потокобезопасны.
    """

    def __init__(self, path: str, payload_fn, debounce_sec: float = 0.8):
        self.path = path
        self.payload_fn = payload_fn
        self.debounce_sec = debounce_sec
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._dirty = False
        self._timer = None

    def _write(self):
        # таймер и save_now могут прийти одновременно — пишем строго по
        # очереди, иначе два потока делят один .tmp и файл получается битым
        with self._write_lock:
            tmp = self.path + '.tmp'
            payload = self.payload_fn()
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, self.path)

    def save_now(self):
        with self._lock:
            self._dirty = False
        self._write()

    def flush(self):
        with self._lock:
            if not self._dirty:
                self._timer = None
                return
            self._dirty = False
        try:
            self._write()
        finally:
            with self._lock:
                self._timer = None

    def cancel(self):
        """Отменяет отложенную запись (нужно при импорте состояния)."""
        with self._lock:
            self._dirty = False
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def mark_dirty(self):
        with self._lock:
            self._dirty = True
            if self._timer is not None:
                return
            self._timer = threading.Timer(self.debounce_sec, self.flush)
            self._timer.daemon = True
            self._timer.start()

def _atomic_write_json(path: str, payload: dict):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, path)

def _state_backup(reason: str = 'startup'):
    """Снимок state.json в data/backups с ротацией (не более 10 копий).

    Копия не создаётся, если файла состояния ещё нет или он побайтно совпадает
    с самой свежей копией. Возвращает путь новой копии или None.
    """
    try:
        with open(settings.STATE_FILE, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if not data.strip():
        return None

    # Папка бэкапов — рядом с самим файлом состояния. Так тесты с временным
    # settings.STATE_FILE не пишут в рабочий data/backups, а перенос data/ сохраняет
    # и копии.
    backup_dir = os.path.join(os.path.dirname(os.path.abspath(settings.STATE_FILE)), 'backups')
    try:
        os.makedirs(backup_dir, exist_ok=True)
    except OSError as e:
        print('backup: cannot create dir:', e)
        return None

    digest = hashlib.sha256(data).hexdigest()
    existing = sorted(glob.glob(os.path.join(backup_dir, 'state-*.json')))
    if existing:
        try:
            with open(existing[-1], 'rb') as f:
                if hashlib.sha256(f.read()).hexdigest() == digest:
                    return None
        except OSError:
            pass

    # Микросекунды + сквозной номер: имена монотонны, и после ротации
    # освободившееся имя не переиспользуется (иначе новая копия сразу
    # считалась бы самой старой и удалялась).
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    seq = 1
    path = os.path.join(backup_dir, f'state-{stamp}-{seq:03d}.json')
    while os.path.exists(path):
        seq += 1
        path = os.path.join(backup_dir, f'state-{stamp}-{seq:03d}.json')

    try:
        with open(path, 'wb') as f:
            f.write(data)
    except OSError as e:
        print('backup: write failed:', e)
        return None

    existing = sorted(glob.glob(os.path.join(backup_dir, 'state-*.json')))
    for old in existing[:-settings.STATE_BACKUP_KEEP]:
        try:
            os.remove(old)
        except OSError as e:
            print('backup: rotate failed:', e)

    print(f'backup: {reason} -> {os.path.basename(path)}')
    return path

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
