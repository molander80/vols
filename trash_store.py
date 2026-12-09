"""Корзина удалённых объектов (миксин RoutesStore)."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import types
from typing import Any

import settings
from validators import _route_segments


class TrashMixin:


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
                        'segments': _route_segments(data),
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


__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
