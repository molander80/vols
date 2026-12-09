"""Фасад хранилищ и настроек (обратная совместимость)."""
from __future__ import annotations

import atexit
import types

from settings import *
from backups import *
from routes_store import *
from gpon_store import *


@atexit.register
def _flush_all():
    for saver in (_routes.saver, _gpon.saver):
        try:
            saver.flush()
        except Exception as exc:
            print('flush failed:', exc)


__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
