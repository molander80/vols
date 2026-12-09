"""Муфты и папки муфт (миксин RoutesStore)."""
from __future__ import annotations

import types
from typing import Any

import settings


def _closure_folder_for_store(folder: str) -> str:
    from validators import _closure_folder
    return _closure_folder(folder)


class ClosuresMixin:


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


__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
