"""Хранилища, пути и резервные копии состояния."""
from __future__ import annotations

import atexit
import copy
from datetime import datetime, timedelta, timezone
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
import types
from typing import Any

def base_dir():
    """
    Каталог, рядом с которым живут data/ и uploads/.

    В onefile-сборке PyInstaller __file__ указывает внутрь временной папки
    _MEIPASS, которая удаляется при выходе из программы, поэтому состояние
    нужно хранить рядом с самим .exe. В dev-режиме — рядом с app.py.
    """
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = base_dir()

def resource_path(relative_path):
    """ Возвращает абсолютный путь к ресурсу, работает и для dev, и для PyInstaller """
    # В сборке PyInstaller ресурсы лежат во временной папке _MEIPASS
    base_path = getattr(sys, '_MEIPASS', None) or BASE_DIR
    return os.path.join(base_path, relative_path)

UPLOAD_DIR = os.path.join(BASE_DIR, 'uploads')

DATA_DIR = os.path.join(BASE_DIR, 'data')

MAPS_DIR = os.path.join(BASE_DIR, 'maps')

STATE_FILE = os.path.join(DATA_DIR, 'state.json')

GPON_FILE = os.path.join(DATA_DIR, 'gpon_state.json')

STATE_BACKUP_KEEP = 10

TRASH_KEEP = 500

TRASH_TTL_DAYS = 30

APP_VERSION = '1.0.0'

SCHEMA_VERSION = 1

LOG_FILE = os.path.join(DATA_DIR, 'app.log')

CLOSURE_ROOT = 'Муфты'


def _segments_for_store(route: dict):
    """Ленивый вызов geometry-helper, чтобы не было цикла storage↔validators."""
    from validators import _route_segments
    return _route_segments(route)

def _closure_folder_for_store(folder: str) -> str:
    from validators import _closure_folder
    return _closure_folder(folder)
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

class RoutesStore:
    """Маршруты KMZ + пользовательские папки."""

    def __init__(self):
        self._lock = threading.RLock()
        self.routes = {}
        self.closures = {}
        self.trash = []
        self.closure_folders = set()
        self.custom_folders = set()
        self._next_id = 1
        self.saver = DebouncedSaver(STATE_FILE, self._payload)

    # --- payload ---
    def _payload(self) -> dict[str, Any]:
        with self._lock:
            # глубокая копия: json.dump идёт уже без лока, а маршруты
            # может править параллельный запрос
            return {
                'schemaVersion': SCHEMA_VERSION,
                'next_id': self._next_id,
                'customFolders': sorted(self.custom_folders),
                'routes': copy.deepcopy(list(self.routes.values())),
                'closures': copy.deepcopy(list(self.closures.values())),
                'trash': copy.deepcopy(self.trash),
                'closureFolders': sorted(
                    set(self.closure_folders)
                    | {c.get('folder') or CLOSURE_ROOT for c in self.closures.values()}
                ),
            }

    def load(self) -> None:
        if not os.path.exists(STATE_FILE):
            return
        try:
            with open(STATE_FILE, 'r', encoding='utf-8') as f:
                payload = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print('state load error:', e)
            return

        with self._lock:
            version = payload.get('schemaVersion', 0)
            try:
                version = int(version)
            except (TypeError, ValueError):
                version = 0
            if version > SCHEMA_VERSION:
                print(f'state: схема {version} новее поддерживаемой '
                      f'{SCHEMA_VERSION}; загружаю как есть')
            self.routes.clear()
            for r in payload.get('routes', []):
                try:
                    rid = int(r['id'])
                except (KeyError, TypeError, ValueError):
                    continue
                self.routes[rid] = {
                    'id': rid,
                    'name': r.get('name', ''),
                    'branch': r.get('branch'),
                    'folder': r.get('folder', ''),
                    'visible': bool(r.get('visible', True)),
                    'segments': _segments_for_store(r),
                }
            self.closure_folders = set()
            for f in payload.get('closureFolders', []) or []:
                if isinstance(f, str) and f.strip().strip('/'):
                    self._ensure_closure_folder(f)
            self.closures = {}
            for c in payload.get('closures', []) or []:
                if not isinstance(c, dict):
                    continue
                try:
                    cid = int(c['id'])
                    lat = float(c['lat'])
                    lng = float(c['lng'])
                except (KeyError, TypeError, ValueError):
                    continue
                folder = self._ensure_closure_folder(c.get('folder'))
                self.closures[cid] = {
                    'id': cid,
                    'name': (c.get('name') or 'Муфта').strip() or 'Муфта',
                    'lat': lat,
                    'lng': lng,
                    'folder': folder,
                }
            self.trash = []
            for t in payload.get('trash', []) or []:
                if not isinstance(t, dict):
                    continue
                try:
                    tid = int(t.get('tid'))
                except (KeyError, TypeError, ValueError):
                    continue
                kind = t.get('type')
                data = t.get('data')
                if kind not in ('route', 'closure') or not isinstance(data, dict):
                    continue
                self.trash.append({
                    'tid': tid,
                    'type': kind,
                    'deletedAt': str(t.get('deletedAt') or ''),
                    'data': data,
                })
            self._trash_trim()

            self.custom_folders = set(payload.get('customFolders', []))
            known_ids = list(self.routes) + list(self.closures) + [
                t['tid'] for t in self.trash
            ]
            default_next = (max(known_ids) + 1) if known_ids else 1
            self._next_id = int(payload.get('next_id', default_next))
            if known_ids and self._next_id <= max(known_ids):
                self._next_id = max(known_ids) + 1

    # --- access ---
    def touch(self):
        self.saver.mark_dirty()

    def all(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.routes.values())

    def get(self, rid) -> dict[str, Any] | None:
        with self._lock:
            return self.routes.get(rid)

    def new_id(self) -> int:
        with self._lock:
            rid = self._next_id
            self._next_id += 1
            return rid

    def put(self, route: dict):
        with self._lock:
            self.routes[route['id']] = route

    def patch(self, rid, data: dict, allowed=('name', 'branch', 'folder', 'visible', 'segments')):
        with self._lock:
            r = self.routes.get(rid)
            if not r:
                return None
            for k in allowed:
                if k in data:
                    r[k] = data[k]
            return r

    def pop(self, rid):
        with self._lock:
            return self.routes.pop(rid, None)

    # --- корзина ---
    def _trash_trim(self):
        cutoff = datetime.now(timezone.utc) - timedelta(days=TRASH_TTL_DAYS)
        kept = []
        for t in self.trash:
            try:
                ts = datetime.fromisoformat(t.get('deletedAt') or '')
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
            except ValueError:
                ts = None
            if ts is not None and ts < cutoff:
                continue
            kept.append(t)
        self.trash = kept[-TRASH_KEEP:]

    def trash_add(self, kind, data):
        with self._lock:
            tid = self._next_id
            self._next_id += 1
            self.trash.append({
                'tid': tid,
                'type': kind,
                'deletedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'data': copy.deepcopy(data),
            })
            self._trash_trim()
            return tid

    def trash_route(self, rid):
        with self._lock:
            route = self.routes.pop(rid, None)
            if route is None:
                return None
            return self.trash_add('route', route)

    def trash_closure(self, cid):
        with self._lock:
            closure = self.closures.pop(cid, None)
            if closure is None:
                return None
            return self.trash_add('closure', closure)

    def trash_list(self):
        with self._lock:
            items = []
            for t in sorted(self.trash, key=lambda x: x['tid'], reverse=True):
                data = t.get('data') or {}
                items.append({
                    'tid': t['tid'],
                    'type': t['type'],
                    'name': data.get('name') or '',
                    'folder': data.get('folder') or '',
                    'deletedAt': t.get('deletedAt') or '',
                })
            return items

    def trash_restore(self, tids=None):
        with self._lock:
            selected = set(tids) if tids is not None else None
            keep = []
            routes = closures = 0
            for t in self.trash:
                if selected is not None and t['tid'] not in selected:
                    keep.append(t)
                    continue
                data = copy.deepcopy(t.get('data') or {})
                if t['type'] == 'route':
                    try:
                        rid = int(data.get('id'))
                    except (TypeError, ValueError):
                        continue
                    if rid in self.routes:
                        rid = self._next_id
                        self._next_id += 1
                    self.routes[rid] = {
                        'id': rid,
                        'name': data.get('name') or '',
                        'branch': data.get('branch'),
                        'folder': data.get('folder') or '',
                        'visible': bool(data.get('visible', True)),
                        'segments': _segments_for_store(data),
                    }
                    routes += 1
                else:
                    try:
                        cid = int(data.get('id'))
                    except (TypeError, ValueError):
                        continue
                    if cid in self.closures:
                        cid = self._next_id
                        self._next_id += 1
                    self.closures[cid] = {
                        'id': cid,
                        'name': (data.get('name') or 'Муфта').strip() or 'Муфта',
                        'lat': float(data.get('lat') or 0),
                        'lng': float(data.get('lng') or 0),
                        'folder': self._ensure_closure_folder(data.get('folder')),
                    }
                    closures += 1
            self.trash = keep
            return routes, closures

    def trash_purge(self, tids=None):
        with self._lock:
            if tids is None:
                n = len(self.trash)
                self.trash = []
                return n
            selected = set(tids)
            before = len(self.trash)
            self.trash = [t for t in self.trash if t['tid'] not in selected]
            return before - len(self.trash)

    # --- муфты (точки) ---
    def closures_list(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.closures.values())

    def closure_get(self, cid):
        with self._lock:
            return self.closures.get(cid)

    def closure_add(self, name, lat, lng, folder=None):
        with self._lock:
            cid = self._next_id
            self._next_id += 1
            folder = self._ensure_closure_folder(folder)
            closure = {'id': cid, 'name': name, 'lat': lat, 'lng': lng, 'folder': folder}
            self.closures[cid] = closure
            return closure

    def closure_patch(self, cid, data):
        with self._lock:
            c = self.closures.get(cid)
            if not c:
                return None
            for key in ('name', 'lat', 'lng'):
                if key in data:
                    c[key] = data[key]
            if 'folder' in data:
                c['folder'] = self._ensure_closure_folder(data['folder'])
            return c

    # --- папки муфт ---
    def _ensure_closure_folder(self, folder):
        folder = _closure_folder_for_store(folder)
        parts = folder.split('/')
        for i in range(1, len(parts) + 1):
            self.closure_folders.add('/'.join(parts[:i]))
        return folder

    def closure_folders_list(self):
        with self._lock:
            return sorted(
                set(self.closure_folders)
                | {c.get('folder') or CLOSURE_ROOT for c in self.closures.values()}
            )

    def closure_folder_add(self, path):
        with self._lock:
            return self._ensure_closure_folder(path)

    def closure_folder_rename(self, old, new):
        old = (old or '').strip().strip('/')
        new = (new or '').strip().strip('/')
        if not old or not new or old == new:
            return 0
        with self._lock:
            moved = 0
            for c in self.closures.values():
                folder = c.get('folder') or CLOSURE_ROOT
                if folder == old or folder.startswith(old + '/'):
                    c['folder'] = new + folder[len(old):]
                    moved += 1
            folders = set()
            for f in self.closure_folders:
                if f == old or f.startswith(old + '/'):
                    folders.add(new + f[len(old):])
                else:
                    folders.add(f)
            self.closure_folders = folders
            self._ensure_closure_folder(new)
            return moved

    def closure_folder_delete(self, path):
        path = (path or '').strip().strip('/')
        if not path:
            return 0
        parent = '/'.join(path.split('/')[:-1]) or CLOSURE_ROOT
        with self._lock:
            moved = 0
            for c in self.closures.values():
                folder = c.get('folder') or CLOSURE_ROOT
                if folder == path or folder.startswith(path + '/'):
                    c['folder'] = parent
                    moved += 1
            self.closure_folders = {
                f for f in self.closure_folders
                if not (f == path or f.startswith(path + '/'))
            }
            self._ensure_closure_folder(parent)
            return moved

    def closure_pop(self, cid):
        with self._lock:
            return self.closures.pop(cid, None)

    # --- folders ---
    def folders_list(self):
        with self._lock:
            return sorted(self.custom_folders)

    def folder_add(self, path):
        with self._lock:
            self.custom_folders.add(path)

    def folder_delete(self, path):
        with self._lock:
            self.custom_folders = {
                f for f in self.custom_folders
                if f != path and not f.startswith(path + '/')
            }

    def folder_rename(self, old, new):
        with self._lock:
            self.custom_folders = {
                (new if f == old else new + f[len(old):])
                if f == old or f.startswith(old + '/') else f
                for f in self.custom_folders
            }

    def folder_move(self, old: str, new: str) -> int:
        """Переносит папку old вместе с вложенными в new одним действием.

        Возвращает число перемещённых маршрутов. new == '' — в корень.
        """
        with self._lock:
            moved = 0
            for r in self.routes.values():
                folder = r.get('folder') or ''
                if folder == old or folder.startswith(old + '/'):
                    tail = folder[len(old):].lstrip('/')
                    r['folder'] = f'{new}/{tail}' if new and tail else (new or tail)
                    moved += 1

            folders = set()
            for f in self.custom_folders:
                if f == old or f.startswith(old + '/'):
                    tail = f[len(old):].lstrip('/')
                    target = f'{new}/{tail}' if new and tail else (new or tail)
                    if target:
                        folders.add(target)
                else:
                    folders.add(f)
            self.custom_folders = folders
            return moved

_routes = RoutesStore()

_ONU_FIELDS = ('id', 'login', 'address', 'status', 'branch')

def _slim_onu(o):
    if not isinstance(o, dict):
        return None
    return {k: o.get(k) for k in _ONU_FIELDS}

def _slim_onus(onus):
    return [x for x in (_slim_onu(o) for o in onus) if x is not None]

def _slim_geo(geo):
    """Оставляет в geo только координаты.

    Ключ и так является нормализованным адресом, а строка адреса для
    отображения берётся из ONU — хранить её копию в geo избыточно.
    """
    if not isinstance(geo, dict):
        return {}
    out = {}
    for key, value in geo.items():
        if not isinstance(value, dict):
            continue
        try:
            out[key] = {'lat': float(value['lat']), 'lng': float(value['lng'])}
        except (KeyError, TypeError, ValueError):
            continue
    return out

class GponStore:
    """geo + onus + имена файлов."""

    def __init__(self):
        self._lock = threading.RLock()
        self.geo = {}
        self.onus = []
        self.geo_files = []
        self.vg_file = None
        self.saver = DebouncedSaver(GPON_FILE, self._payload)

    def _payload(self) -> dict[str, Any]:
        with self._lock:
            return {
                'geo': self.geo,
                'onus': self.onus,
                'geoFiles': self.geo_files,
                'vgFile': self.vg_file,
            }

    def load(self) -> None:
        self.reset()
        if not os.path.exists(GPON_FILE):
            return
        try:
            with open(GPON_FILE, 'r', encoding='utf-8') as f:
                payload = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print('gpon state load error:', e)
            return
        with self._lock:
            self.geo = _slim_geo(payload.get('geo') or {})
            self.onus = _slim_onus(payload.get('onus') or [])
            self.geo_files = payload.get('geoFiles') or []
            self.vg_file = payload.get('vgFile')

    def reset(self):
        with self._lock:
            self.geo = {}
            self.onus = []
            self.geo_files = []
            self.vg_file = None

    def touch(self):
        self.saver.mark_dirty()

    # --- updates ---
    def set_geo(self, geo: dict, files=None):
        clean = _slim_geo(geo)
        with self._lock:
            self.geo = clean
            if files is not None:
                self.geo_files = list(files)

    def set_onus(self, onus: list, vg_file=None):
        clean = _slim_onus(onus)
        with self._lock:
            self.onus = clean
            if vg_file is not None:
                self.vg_file = vg_file

    def set_geo_point(self, addr: str, lat: float, lng: float, display: str):
        # display оставлен в сигнатуре для совместимости, но в файл не пишется
        with self._lock:
            self.geo[addr] = {'lat': lat, 'lng': lng}

    def snapshot(self):
        # копия под локом: jsonify сериализует уже без блокировки,
        # иначе параллельная правка координаты ломает ответ
        with self._lock:
            return {
                'geo': copy.deepcopy(self.geo),
                'onus': copy.deepcopy(self.onus),
                'geoFiles': list(self.geo_files),
                'vgFile': self.vg_file,
            }

_gpon = GponStore()

@atexit.register
def _flush_all():
    for s in (_routes.saver, _gpon.saver):
        try:
            s.flush()
        except Exception as e:
            print('flush failed:', e)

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
        with open(STATE_FILE, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if not data.strip():
        return None

    # Папка бэкапов — рядом с самим файлом состояния. Так тесты с временным
    # STATE_FILE не пишут в рабочий data/backups, а перенос data/ сохраняет
    # и копии.
    backup_dir = os.path.join(os.path.dirname(os.path.abspath(STATE_FILE)), 'backups')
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
    for old in existing[:-STATE_BACKUP_KEEP]:
        try:
            os.remove(old)
        except OSError as e:
            print('backup: rotate failed:', e)

    print(f'backup: {reason} -> {os.path.basename(path)}')
    return path

KMZ_MAX_KML_BYTES = 256 * 1024 * 1024

KMZ_MAX_TOTAL_BYTES = 512 * 1024 * 1024

KMZ_MAX_ENTRIES = 10_000

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
