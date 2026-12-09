"""Хранилище GPON-состояния."""
from __future__ import annotations

import copy
import json
import os
import threading
import types
from typing import Any

import settings
from backups import DebouncedSaver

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
        self.saver = DebouncedSaver(settings.GPON_FILE, self._payload)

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
        if not os.path.exists(settings.GPON_FILE):
            return
        try:
            with open(settings.GPON_FILE, 'r', encoding='utf-8') as f:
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

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
