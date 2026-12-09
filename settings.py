"""Пути и константы приложения."""
from __future__ import annotations

import os
import sys
import types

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

KMZ_MAX_KML_BYTES = 256 * 1024 * 1024

KMZ_MAX_TOTAL_BYTES = 512 * 1024 * 1024

KMZ_MAX_ENTRIES = 10_000

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
