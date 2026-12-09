"""Хранилище маршрутов, муфт и корзины."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
import os
import threading
import time
import types
from typing import Any

import settings
from backups import DebouncedSaver

def _segments_for_store(route: dict):
    """Ленивый вызов geometry-helper, чтобы не было цикла storage↔validators."""
    from validators import _route_segments
    return _route_segments(route)

def _closure_folder_for_store(folder: str) -> str:
    from validators import _closure_folder
    return _closure_folder(folder)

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
        self.saver = DebouncedSaver(settings.STATE_FILE, self._payload)

    # --- payload ---
    def _payload(self) -> dict[str, Any]:
        with self._lock:
            # глубокая копия: json.dump идёт уже без лока, а маршруты
            # может править параллельный запрос
            return {
                'schemaVersion': settings.SCHEMA_VERSION,
                'next_id': self._next_id,
                'customFolders': sorted(self.custom_folders),
                'routes': copy.deepcopy(list(self.routes.values())),
                'closures': copy.deepcopy(list(self.closures.values())),
                'trash': copy.deepcopy(self.trash),
                'closureFolders': sorted(
                    set(self.closure_folders)
                    | {c.get('folder') or settings.CLOSURE_ROOT for c in self.closures.values()}
                ),
            }

    def load(self) -> None:
        if not os.path.exists(settings.STATE_FILE):
            return
        try:
            with open(settings.STATE_FILE, 'r', encoding='utf-8') as f:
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
            if version > settings.SCHEMA_VERSION:
                print(f'state: схема {version} новее поддерживаемой '
                      f'{settings.SCHEMA_VERSION}; загружаю как есть')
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
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.TRASH_TTL_DAYS)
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
        self.trash = kept[-settings.TRASH_KEEP:]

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
                | {c.get('folder') or settings.CLOSURE_ROOT for c in self.closures.values()}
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
                folder = c.get('folder') or settings.CLOSURE_ROOT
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
        parent = '/'.join(path.split('/')[:-1]) or settings.CLOSURE_ROOT
        with self._lock:
            moved = 0
            for c in self.closures.values():
                folder = c.get('folder') or settings.CLOSURE_ROOT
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

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
