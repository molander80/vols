"""Маршруты, папки и сборка состояния (RoutesStore)."""
from __future__ import annotations

import copy
import json
import os
import threading
import types
from typing import Any

import settings
from backups import DebouncedSaver
from closures_store import ClosuresMixin
from trash_store import TrashMixin


def _segments_for_store(route: dict):
    from validators import _route_segments
    return _route_segments(route)


class RoutesStore(ClosuresMixin, TrashMixin):


    def __init__(self):
        self._lock = threading.RLock()
        self.routes = {}
        self.closures = {}
        self.trash = []
        self.closure_folders = set()
        self.custom_folders = set()
        self._next_id = 1
        self.saver = DebouncedSaver(settings.STATE_FILE, self._payload)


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
