"""
KMZ + GPON Viewer — Flask-сервер.

Один файл state.json для маршрутов (KMZ) и один gpon_state.json
для geo + onus. Обе записи — с ленивым сохранением (debounce 0.8 с).
"""
from __future__ import annotations

import atexit
import copy
from datetime import datetime, timedelta, timezone
import glob
import gzip
import hashlib
import io
import json
import logging
import math
from logging.handlers import RotatingFileHandler
import re
import shutil
import socket
import stat
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from flask import Blueprint, Flask, jsonify, render_template, request, send_file, Response
from typing import Any
import sqlite3
import simplekml
import sys
import os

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

# ============================ Paths / app ============================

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

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(MAPS_DIR, exist_ok=True)

app = Flask(
    __name__,
    template_folder=resource_path('templates'),
    static_folder=resource_path('static'),
)
# Лимит на размер загружаемого файла: без него /upload принимал что угодно
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024 * 1024  # 2 ГБ (KMZ и .mbtiles)

# Кириллица в JSON без \uXXXX: /gpon/state отдаёт мегабайты адресов,
# экранирование раздувало ответ примерно в 2.2 раза
app.json.ensure_ascii = False

# Группы маршрутов: раньше это были отдельные секции в одном файле.
pages_bp = Blueprint('pages', __name__)
kmz_bp = Blueprint('kmz', __name__)
closures_bp = Blueprint('closures', __name__)
state_bp = Blueprint('state', __name__)
gpon_bp = Blueprint('gpon', __name__)
maps_bp = Blueprint('maps', __name__)
reports_bp = Blueprint('reports', __name__)


@app.before_request
def _reject_cross_site():
    """Отбивает межсайтовые POST/PATCH/DELETE на localhost (CSRF).

    Без этой проверки любая открытая вкладка могла отправить простой запрос
    (text/plain не требует preflight) и, например, удалить GPON-состояние.
    """
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return None

    site = request.headers.get('Sec-Fetch-Site')
    if site and site not in ('same-origin', 'none'):
        return jsonify({'error': 'cross-site request blocked'}), 403

    origin = request.headers.get('Origin')
    if origin:
        host = request.host_url.rstrip('/')
        if origin.rstrip('/') != host:
            return jsonify({'error': 'cross-site request blocked'}), 403

    # тело, отправленное как text/plain или форма, — типичный обход preflight
    if request.content_length and request.mimetype != 'multipart/form-data' and not request.is_json:
        return jsonify({'error': 'content-type must be application/json'}), 415
    return None


@app.after_request
def _gzip_response(resp):
    """Сжимает JSON/HTML-ответы gzip, если клиент это поддерживает.

    Основная экономия — /gpon/state (несколько мегабайт JSON).
    """
    if resp.direct_passthrough:
        return resp
    if 'gzip' not in request.headers.get('Accept-Encoding', '').lower():
        return resp
    ct = resp.content_type or ''
    if not (ct.startswith('application/json') or ct.startswith('text/html')):
        return resp
    body = resp.get_data()
    if len(body) < 512:
        return resp
    resp.set_data(gzip.compress(body))
    resp.headers['Content-Encoding'] = 'gzip'
    resp.headers['Content-Length'] = str(len(resp.get_data()))
    resp.headers['Vary'] = 'Accept-Encoding'
    return resp


@app.after_request
def _security_headers(resp):
    """Базовые защитные заголовки для всех ответов."""
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'DENY')
    resp.headers.setdefault('Referrer-Policy', 'no-referrer')
    # Метка «это наш сервер»: по ней приложение отличает занятый порт
    # собственным экземпляром от порта, занятого посторонней программой.
    resp.headers.setdefault('X-Vols', '1')
    return resp


@app.after_request
def _static_cache_headers(resp):
    """Кэш статики: вендорные библиотеки надолго, код приложения — нет."""
    path = request.path
    if not path.startswith('/static/'):
        return resp
    if path == '/static/app.js' or path.startswith('/static/js/'):
        resp.headers['Cache-Control'] = 'no-cache'
    else:
        resp.headers['Cache-Control'] = 'public, max-age=2592000'
    return resp


# ============================ Debounced saver ============================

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


# ============================ Routes store ============================

CLOSURE_ROOT = 'Муфты'


def _closure_folder(path):
    """Нормализует папку муфты: пустая -> корневая «Муфты»."""
    path = (path or '').strip().strip('/')
    return path or CLOSURE_ROOT

def _points_to_segments(points):
    """Полилиния -> цепочка отрезков."""
    return [[points[i], points[i + 1]] for i in range(len(points) - 1)]


def _route_segments(route):
    """Геометрия маршрута как список отрезков.

    Новый формат — route['segments'] (сеть отрезков); старый ('points' —
    одна полилиния) конвертируется в цепочку.
    """
    segs = route.get('segments')
    if isinstance(segs, list) and segs:
        return segs
    pts = route.get('points') or []
    if not isinstance(pts, list) or len(pts) < 2:
        return []
    return _points_to_segments(pts)


def _flatten_points(segments):
    """Уникальные вершины всех отрезков — для габаритов и совместимости."""
    out, seen = [], set()
    for seg in segments or []:
        for p in seg:
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                continue
            key = (round(float(p[0]), 7), round(float(p[1]), 7))
            if key in seen:
                continue
            seen.add(key)
            out.append([float(p[0]), float(p[1])])
    return out


def _seg_key(p):
    return (round(float(p[0]), 7), round(float(p[1]), 7))


def _deg_distance(a, b):
    """Приблизительное расстояние в градусах — для сшивки концов."""
    dlat = float(a[0]) - float(b[0])
    dlng = (float(a[1]) - float(b[1])) * 0.7
    return (dlat * dlat + dlng * dlng) ** 0.5


def _walk_chain(segments):
    """Один связный путь из набора отрезков + оставшиеся отрезки."""
    adj = {}
    for i, seg in enumerate(segments):
        a, b = seg
        ka, kb = _seg_key(a), _seg_key(b)
        adj.setdefault(ka, []).append((i, kb, a, b))
        adj.setdefault(kb, []).append((i, ka, b, a))

    if not adj:
        return [], list(segments)

    start = None
    for k, lst in adj.items():
        if len(lst) == 1:
            start = k
            break
    if start is None:
        start = next(iter(adj))

    edge = adj[start][0]
    points = [[float(edge[2][0]), float(edge[2][1])]]
    used = set()
    cur = start
    while True:
        step = None
        for (i, other, from_pt, to_pt) in adj.get(cur, []):
            if i in used:
                continue
            step = (i, other, to_pt)
            break
        if step is None:
            break
        i, other, to_pt = step
        used.add(i)
        points.append([float(to_pt[0]), float(to_pt[1])])
        cur = other

    leftover = [segments[i] for i in range(len(segments)) if i not in used]
    return points, leftover


def _split_chains(segments):
    """Разбивает отрезки на связные цепочки точек."""
    chains = []
    remaining = list(segments or [])
    guard = 0
    while remaining and guard < 10000:
        guard += 1
        pts, rest = _walk_chain(remaining)
        if len(pts) < 2:
            break
        chains.append(pts)
        if len(rest) >= len(remaining):
            break
        remaining = rest
    return chains


def _stitch_routes(routes, tol=1e-6):
    """Собирает отрезки нескольких маршрутов в одну цепочку.

    Цепочки упорядочиваются по ближайшим концам (направление при
    необходимости разворачивается). Соединяются только реально совпадающие
    концы, чтобы не появлялись лишние перемычки.
    """
    chains = []
    for r in routes:
        chains.extend(_split_chains(r.get('segments') or []))
    if not chains:
        return []

    sequences = []
    remaining = sorted(chains, key=len, reverse=True)
    while remaining:
        seq = list(remaining.pop(0))
        changed = True
        while changed:
            changed = False
            best = None
            for idx, ch in enumerate(remaining):
                options = (
                    (_deg_distance(seq[-1], ch[0]), idx, 'end', False),
                    (_deg_distance(seq[-1], ch[-1]), idx, 'end', True),
                    (_deg_distance(seq[0], ch[0]), idx, 'start', True),
                    (_deg_distance(seq[0], ch[-1]), idx, 'start', False),
                )
                for d, i2, where, rev in options:
                    if best is None or d < best[0]:
                        best = (d, i2, where, rev)
            if best is not None and best[0] <= tol:
                _, idx, where, rev = best
                ch = remaining.pop(idx)
                if rev:
                    ch = list(reversed(ch))
                if where == 'end':
                    seq.extend(ch[1:] if _deg_distance(seq[-1], ch[0]) <= tol else ch)
                else:
                    seq = (ch[:-1] if _deg_distance(ch[-1], seq[0]) <= tol else ch) + seq
                changed = True
        sequences.append(seq)

    segments = []
    for seq in sequences:
        for i in range(len(seq) - 1):
            if _deg_distance(seq[i], seq[i + 1]) > 0:
                segments.append([list(seq[i]), list(seq[i + 1])])
    return segments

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
                    'segments': _route_segments(r),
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
        folder = _closure_folder(folder)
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


# ============================ GPON store ============================

# Поля ONU, которые действительно нужно хранить. lat/lng и _statusKey
# выводятся на клиенте из geo и статуса, поэтому в файле это дубли:
# у 8713 ONU они дают сотни килобайт лишнего веса.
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


# ============================ KML parsing ============================

def _strip_ns(tag: str) -> str:
    return tag.split('}', 1)[1] if '}' in tag else tag


def _parse_kml_bytes(data: bytes):
    """Возвращает [(name, [[lat, lon], ...]), ...]."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        print('KML parse error:', e)
        return []

    result = []
    for pm in root.iter():
        if _strip_ns(pm.tag) != 'Placemark':
            continue

        name = 'route'
        for child in pm:
            if _strip_ns(child.tag) == 'name' and child.text:
                name = child.text.strip()
                break

        for ls in pm.iter():
            if _strip_ns(ls.tag) != 'LineString':
                continue
            coords_el = next(
                (c for c in ls.iter() if _strip_ns(c.tag) == 'coordinates' and c.text),
                None,
            )
            if coords_el is None:
                continue
            pts = []
            for token in coords_el.text.split():
                parts = token.split(',')
                if len(parts) < 2:
                    continue
                try:
                    lat, lon = float(parts[1]), float(parts[0])
                except ValueError:
                    continue
                pts.append([lat, lon])
            if pts:
                result.append((name, pts))
    return result


# Защита от zip-bomb: KMZ может распаковываться в гигабайты. Ограничиваем
# размер KML, суммарный объём KML в архиве и число записей.
KMZ_MAX_KML_BYTES = 256 * 1024 * 1024
KMZ_MAX_TOTAL_BYTES = 512 * 1024 * 1024
KMZ_MAX_ENTRIES = 10_000


def parse_route_file(path: str, ext: str):
    if ext == '.kmz':
        try:
            with zipfile.ZipFile(path) as z:
                infos = z.infolist()
                if len(infos) > KMZ_MAX_ENTRIES:
                    print(f'kmz: {os.path.basename(path)}: '
                          f'{len(infos)} записей, лимит {KMZ_MAX_ENTRIES}')
                    return []

                total = 0
                for info in infos:
                    name = info.filename
                    if not name.lower().endswith('.kml'):
                        continue
                    if info.file_size > KMZ_MAX_KML_BYTES:
                        print(f'kmz: {name}: распакованный размер '
                              f'{info.file_size} больше лимита {KMZ_MAX_KML_BYTES}')
                        return []
                    total += info.file_size
                    if total > KMZ_MAX_TOTAL_BYTES:
                        print(f'kmz: суммарный размер KML больше лимита '
                              f'{KMZ_MAX_TOTAL_BYTES}')
                        return []
                    # read на один байт больше лимита: если размер в заголовке
                    # архива подделан, фактическая распаковка всё равно упрётся
                    # в лимит.
                    with z.open(info) as member:
                        data = member.read(KMZ_MAX_KML_BYTES + 1)
                    if len(data) > KMZ_MAX_KML_BYTES:
                        print(f'kmz: {name}: распаковка превысила лимит '
                              f'{KMZ_MAX_KML_BYTES}')
                        return []
                    return _parse_kml_bytes(data)
        except (zipfile.BadZipFile, OSError, RuntimeError) as e:
            print('kmz: не удалось прочитать архив:', e)
            return []
        return []

    try:
        with open(path, 'rb') as f:
            data = f.read(KMZ_MAX_KML_BYTES + 1)
    except OSError as e:
        print('kml: не удалось прочитать файл:', e)
        return []
    if len(data) > KMZ_MAX_KML_BYTES:
        print(f'kml: {os.path.basename(path)}: размер больше лимита '
              f'{KMZ_MAX_KML_BYTES}')
        return []
    return _parse_kml_bytes(data)


# ============================ KMZ export helpers ============================

_SAFE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WIN = {
    'CON', 'PRN', 'AUX', 'NUL',
    *[f'COM{i}' for i in range(1, 10)],
    *[f'LPT{i}' for i in range(1, 10)],
}


def _safe_name(s: str) -> str:
    s = (s or '').strip()
    s = _SAFE_RE.sub('_', s).rstrip(' .')
    if not s:
        s = 'unnamed'
    if s.upper() in _RESERVED_WIN:
        s = '_' + s
    return s


def _tree_route_relative_path(r: dict) -> str:
    parts = []
    folder = (r.get('folder') or '').strip()
    if folder:
        parts.extend(_safe_name(p) for p in folder.split('/') if p.strip())
    base = r.get('branch') or r.get('name') or f'route_{r.get("id")}'
    parts.append(_safe_name(base) + '.kmz')
    return os.path.join(*parts)


def _route_hue(name: str) -> int:
    """Тот же оттенок, что и в интерфейсе: hash*31, abs % 360."""
    h = 0
    for ch in name or '':
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    if h >= 0x80000000:
        h -= 0x100000000
    return abs(h) % 360


def _hsl_to_kml(hue: int, saturation: float = 0.70, lightness: float = 0.45) -> str:
    c = (1 - abs(2 * lightness - 1)) * saturation
    x = c * (1 - abs((hue / 60.0) % 2 - 1))
    m = lightness - c / 2
    if hue < 60:
        r, g, b = c, x, 0
    elif hue < 120:
        r, g, b = x, c, 0
    elif hue < 180:
        r, g, b = 0, c, x
    elif hue < 240:
        r, g, b = 0, x, c
    elif hue < 300:
        r, g, b = x, 0, c
    else:
        r, g, b = c, 0, x
    r, g, b = (int(round((v + m) * 255)) for v in (r, g, b))
    return f'ff{b:02x}{g:02x}{r:02x}'


def _route_kml_color(name: str) -> str:
    """Цвет линии в формате KML (aabbggrr)."""
    return _hsl_to_kml(_route_hue(name))


def _write_route_kmz_to_file(r: dict, path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    kml = simplekml.Kml()
    segments = r.get('segments') or []
    name = r.get('name') or ''
    color = _route_kml_color(name)
    if len(segments) <= 1:
        ls = kml.newlinestring(name=name)
        ls.coords = [(p[1], p[0]) for p in (segments[0] if segments else [])]
        ls.style.linestyle.color = color
        ls.style.linestyle.width = 3
    else:
        mg = kml.newmultigeometry(name=name)
        for seg in segments:
            ls = mg.newlinestring()
            ls.coords = [(p[1], p[0]) for p in seg]
            ls.style.linestyle.color = color
            ls.style.linestyle.width = 3
    kml.savekmz(path)


# ============================ Routes API ============================

@pages_bp.route('/')
def index() -> Any:
    return render_template('index.html')


@pages_bp.route('/version')
def version_route() -> Any:
    return jsonify({
        'name': 'VOLS — KMZ + GPON Viewer',
        'version': APP_VERSION,
        'schema': SCHEMA_VERSION,
        'python': sys.version.split()[0],
        'frozen': bool(getattr(sys, 'frozen', False)),
    })


def _route_signature(name: str, segments) -> str:
    """SHA-256 от имени и геометрии маршрута (координаты — до 7 знаков)."""
    normalized = []
    for seg in segments or []:
        normalized.append([
            [round(float(p[0]), 7), round(float(p[1]), 7)] for p in seg
        ])
    payload = json.dumps([name or '', normalized], ensure_ascii=False,
                         separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


@kmz_bp.route('/upload', methods=['POST'])
def upload() -> Any:
    files = request.files.getlist('files[]')
    paths = request.form.getlist('paths[]')
    added = 0
    skipped = 0
    existing = {
        _route_signature(r.get('name') or '', _route_segments(r))
        for r in _routes.all()
    }

    for i, f in enumerate(files):
        fname = f.filename or f'file_{i}'
        ext = os.path.splitext(fname)[1].lower()
        if ext not in ('.kmz', '.kml'):
            continue

        rel = paths[i] if i < len(paths) else fname
        parts = [p for p in rel.split('/') if p]
        folder = '/'.join(parts[1:-1]) if len(parts) > 1 else ''
        safe = fname.replace('/', '_').replace('\\', '_')
        tmp = os.path.join(UPLOAD_DIR, f'{_routes.new_id()}_{safe}')
        f.save(tmp)

        parsed = parse_route_file(tmp, ext)
        if not parsed:
            # файл не дал ни одного маршрута — не оставляем мусор в uploads/
            try:
                os.remove(tmp)
            except OSError:
                pass
            continue
        multi = len(parsed) > 1
        base = os.path.splitext(fname)[0]

        for name, pts in parsed:
            final_name = f'{base} — {name}' if multi else name
            segments = _points_to_segments(pts)
            signature = _route_signature(final_name, segments)
            if signature in existing:
                skipped += 1
                continue
            existing.add(signature)
            rid = _routes.new_id()
            _routes.put({
                'id': rid,
                'name': final_name,
                'branch': None,
                'folder': folder,
                'visible': True,
                'segments': segments,
            })
            added += 1

    if added:
        _routes.touch()
    return jsonify({'added': added, 'skipped': skipped})


@kmz_bp.route('/routes')
def routes_list() -> Any:
    return jsonify(_routes.all())


POINT_LIMIT = 100_000


def _validate_points(points):
    """Проверяет геометрию маршрута. Возвращает (clean_points, error)."""
    if not isinstance(points, list):
        return None, 'points must be a list'
    if not 2 <= len(points) <= POINT_LIMIT:
        return None, f'points must contain 2..{POINT_LIMIT} items'

    clean = []
    for i, p in enumerate(points):
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            return None, f'points[{i}] must be [lat, lon]'
        try:
            lat, lng = float(p[0]), float(p[1])
        except (TypeError, ValueError):
            return None, f'points[{i}] must contain numbers'
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
            return None, f'points[{i}] out of range'
        clean.append([lat, lng])
    return clean, None


def _validate_segments(segments):
    """Проверяет геометрию-сеть: список отрезков [[lat, lon], [lat, lon]]."""
    if not isinstance(segments, list):
        return None, 'segments must be a list'
    if not 1 <= len(segments) <= POINT_LIMIT:
        return None, f'segments must contain 1..{POINT_LIMIT} items'

    clean = []
    for i, seg in enumerate(segments):
        if not isinstance(seg, (list, tuple)) or len(seg) != 2:
            return None, f'segments[{i}] must be [[lat, lon], [lat, lon]]'
        pair = []
        for j, p in enumerate(seg):
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                return None, f'segments[{i}][{j}] must be [lat, lon]'
            try:
                lat, lng = float(p[0]), float(p[1])
            except (TypeError, ValueError):
                return None, f'segments[{i}][{j}] must contain numbers'
            if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
                return None, f'segments[{i}][{j}] out of range'
            pair.append([lat, lng])
        clean.append(pair)
    return clean, None


@kmz_bp.route('/routes', methods=['POST'])
def routes_create() -> Any:
    """Создаёт маршрут, нарисованный на карте."""
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip() or 'Новый маршрут'
    folder = (data.get('folder') or '').strip().strip('/')
    branch = data.get('branch')

    if branch is not None and not isinstance(branch, str):
        return jsonify({'error': 'branch must be a string or null'}), 400

    error = None
    if 'segments' in data:
        segments, error = _validate_segments(data['segments'])
    else:
        points, error = _validate_points(data.get('points'))
        segments = _points_to_segments(points) if points else None
    if error:
        return jsonify({'error': error}), 400

    rid = _routes.new_id()
    route = {
        'id': rid,
        'name': name,
        'branch': branch,
        'folder': folder,
        'visible': True,
        'segments': segments,
    }
    _routes.put(route)
    _routes.touch()
    return jsonify(route), 201


@kmz_bp.route('/route/<int:rid>', methods=['PATCH'])
def patch_route(rid) -> Any:
    data = request.get_json() or {}
    if 'segments' in data:
        segments, error = _validate_segments(data['segments'])
        if error:
            return jsonify({'error': error}), 400
        data = dict(data, segments=segments)
    elif 'points' in data:
        # совместимость: полилиния превращается в цепочку отрезков
        points, error = _validate_points(data['points'])
        if error:
            return jsonify({'error': error}), 400
        data = dict(data, segments=_points_to_segments(points))
    r = _routes.patch(rid, data)
    if r is None:
        return jsonify({'error': 'not found'}), 404
    _routes.touch()
    return jsonify(r)


@kmz_bp.route('/routes/bulk', methods=['PATCH'])
def patch_routes_bulk() -> Any:
    data = request.get_json(silent=True) or {}
    ids = data.get('ids', [])
    patch = data.get('patch', {})

    if not isinstance(ids, list) or not isinstance(patch, dict):
        return jsonify({'error': 'bad payload'}), 400

    allowed = {'name', 'branch', 'folder', 'visible'}
    patch = {k: v for k, v in patch.items() if k in allowed}
    if not patch:
        return jsonify({'error': 'no valid keys'}), 400

    applied, updated = 0, []
    for rid in ids:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        if _routes.patch(rid, patch) is None:
            continue
        applied += 1
        updated.append(rid)

    if applied:
        _routes.touch()
    return jsonify({'ok': True, 'applied': applied, 'ids': updated})


@kmz_bp.route('/routes/rename', methods=['POST'])
def rename_routes() -> Any:
    """Массовое переименование по шаблону: '#' заменяется на номер по порядку."""
    data = request.get_json() or {}
    ids = data.get('ids')
    template = (data.get('template') or '').strip()

    if not isinstance(ids, list):
        return jsonify({'error': 'ids must be a list'}), 400
    if not template:
        return jsonify({'error': 'template must not be empty'}), 400
    if len(ids) > 5000:
        return jsonify({'error': 'too many ids'}), 400

    renamed, seen, n = 0, set(), 0
    for rid in ids:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        if rid in seen:
            continue
        seen.add(rid)
        n += 1
        name = template.replace('#', str(n))
        if _routes.patch(rid, {'name': name}) is None:
            n -= 1
            continue
        renamed += 1

    if renamed:
        _routes.touch()
    return jsonify({'ok': True, 'renamed': renamed})


@kmz_bp.route('/routes/bulk', methods=['DELETE'])
def delete_routes_bulk() -> Any:
    data = request.get_json(silent=True) or {}
    ids = data.get('ids', [])
    if not isinstance(ids, list):
        return jsonify({'error': 'bad payload'}), 400

    removed = 0
    for rid in ids:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        if _routes.trash_route(rid) is not None:
            removed += 1

    if removed:
        _routes.touch()
    return jsonify({'ok': True, 'removed': removed})


@kmz_bp.route('/route/<int:rid>', methods=['DELETE'])
def delete_route(rid) -> Any:
    if _routes.trash_route(rid) is not None:
        _routes.touch()
    return jsonify({'ok': True})


def _validate_closure(data):
    """Проверяет точку муфты: имя, широта, долгота."""
    try:
        lat = float(data.get('lat'))
        lng = float(data.get('lng'))
    except (TypeError, ValueError):
        return None, 'lat/lng must be numbers'
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        return None, 'lat/lng out of range'
    name = (data.get('name') or '').strip() or 'Муфта'
    return (name, lat, lng), None


@closures_bp.route('/closures', methods=['GET'])
def closures_list_route() -> Any:
    return jsonify(_routes.closures_list())


@closures_bp.route('/closures', methods=['POST'])
def closure_create() -> Any:
    data = request.get_json() or {}
    parsed, error = _validate_closure(data)
    if error:
        return jsonify({'error': error}), 400
    name, lat, lng = parsed
    folder = data.get('folder')
    if folder is not None and not isinstance(folder, str):
        return jsonify({'error': 'folder must be a string'}), 400
    closure = _routes.closure_add(name, lat, lng, folder)
    _routes.touch()
    return jsonify(closure), 201


@closures_bp.route('/closures/<int:cid>', methods=['PATCH'])
def closure_update(cid) -> Any:
    current = _routes.closure_get(cid)
    if not current:
        return jsonify({'error': 'not found'}), 404

    data = request.get_json() or {}
    merged = {
        'name': data.get('name', current['name']),
        'lat': data.get('lat', current['lat']),
        'lng': data.get('lng', current['lng']),
    }
    parsed, error = _validate_closure(merged)
    if error:
        return jsonify({'error': error}), 400

    name, lat, lng = parsed
    patch = {'name': name, 'lat': lat, 'lng': lng}
    if 'folder' in data:
        if not isinstance(data['folder'], str):
            return jsonify({'error': 'folder must be a string'}), 400
        patch['folder'] = data['folder']
    closure = _routes.closure_patch(cid, patch)
    _routes.touch()
    return jsonify(closure)


@closures_bp.route('/closures/<int:cid>', methods=['DELETE'])
def closure_delete(cid) -> Any:
    if _routes.trash_closure(cid) is not None:
        _routes.touch()
    return jsonify({'ok': True})


@closures_bp.route('/closures/move', methods=['POST'])
def closures_move() -> Any:
    data = request.get_json() or {}
    ids = data.get('ids')
    folder = data.get('folder')
    if not isinstance(ids, list):
        return jsonify({'error': 'ids must be a list'}), 400
    if not isinstance(folder, str) or not folder.strip():
        return jsonify({'error': 'folder must be a non-empty string'}), 400

    target = _closure_folder(folder)
    moved = 0
    for cid in ids:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if _routes.closure_get(cid) is None:
            continue
        _routes.closure_patch(cid, {'folder': target})
        moved += 1
    _routes.touch()
    return jsonify({'ok': True, 'moved': moved, 'folder': target})


@closures_bp.route('/closures/delete', methods=['POST'])
def closures_delete() -> Any:
    data = request.get_json() or {}
    ids = data.get('ids')
    if not isinstance(ids, list):
        return jsonify({'error': 'ids must be a list'}), 400

    deleted = 0
    seen = set()
    for cid in ids:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if cid in seen:
            continue
        seen.add(cid)
        if _routes.trash_closure(cid) is not None:
            deleted += 1

    if deleted:
        _routes.touch()
    return jsonify({'ok': True, 'deleted': deleted})


@state_bp.route('/trash', methods=['GET'])
def trash_list_route() -> Any:
    items = _routes.trash_list()
    return jsonify({'items': items, 'count': len(items)})


@state_bp.route('/trash/restore', methods=['POST'])
def trash_restore_route() -> Any:
    data = request.get_json(silent=True) or {}
    tids = data.get('tids')
    if tids is not None and not isinstance(tids, list):
        return jsonify({'error': 'tids must be a list'}), 400
    if tids is not None:
        try:
            tids = [int(x) for x in tids]
        except (TypeError, ValueError):
            return jsonify({'error': 'tids must be integers'}), 400

    routes, closures = _routes.trash_restore(tids)
    if routes or closures:
        _routes.touch()
    return jsonify({'ok': True, 'routes': routes, 'closures': closures})


@state_bp.route('/trash', methods=['DELETE'])
def trash_purge_route() -> Any:
    data = request.get_json(silent=True) or {}
    tids = data.get('tids')
    if tids is not None and not isinstance(tids, list):
        return jsonify({'error': 'tids must be a list'}), 400
    if tids is not None:
        try:
            tids = [int(x) for x in tids]
        except (TypeError, ValueError):
            return jsonify({'error': 'tids must be integers'}), 400

    purged = _routes.trash_purge(tids)
    if purged:
        _routes.touch()
    return jsonify({'ok': True, 'purged': purged})


@closures_bp.route('/closures/rename', methods=['POST'])
def closures_rename() -> Any:
    """Массовое переименование муфт: '#' заменяется на номер по порядку."""
    data = request.get_json() or {}
    ids = data.get('ids')
    template = (data.get('template') or '').strip()

    if not isinstance(ids, list):
        return jsonify({'error': 'ids must be a list'}), 400
    if not template:
        return jsonify({'error': 'template must not be empty'}), 400
    if len(ids) > 5000:
        return jsonify({'error': 'too many ids'}), 400

    renamed, seen, n = 0, set(), 0
    for cid in ids:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if cid in seen:
            continue
        seen.add(cid)
        if _routes.closure_get(cid) is None:
            continue
        n += 1
        _routes.closure_patch(cid, {'name': template.replace('#', str(n))})
        renamed += 1

    if renamed:
        _routes.touch()
    return jsonify({'ok': True, 'renamed': renamed})


@closures_bp.route('/closures/folders', methods=['GET'])
def closure_folders_list_route() -> Any:
    return jsonify(_routes.closure_folders_list())


@closures_bp.route('/closures/folders', methods=['POST'])
def closure_folder_create() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty path'}), 400
    _routes.closure_folder_add(path)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.closure_folders_list()})


@closures_bp.route('/closures/folders', methods=['DELETE'])
def closure_folder_remove() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty path'}), 400
    moved = _routes.closure_folder_delete(path)
    _routes.touch()
    return jsonify({'ok': True, 'moved': moved, 'folders': _routes.closure_folders_list()})


@closures_bp.route('/closures/folders/rename', methods=['POST'])
def closure_folder_rename_route() -> Any:
    data = request.get_json() or {}
    old = (data.get('old') or '').strip().strip('/')
    new = (data.get('new') or '').strip().strip('/')
    if not old or not new:
        return jsonify({'error': 'empty path'}), 400
    if new == old or new.startswith(old + '/'):
        return jsonify({'error': 'bad target'}), 400
    moved = _routes.closure_folder_rename(old, new)
    _routes.touch()
    return jsonify({'ok': True, 'moved': moved,
                    'folders': _routes.closure_folders_list()})


@kmz_bp.route('/merge', methods=['POST'])
def merge() -> Any:
    data = request.get_json() or {}
    name = (data.get('name') or '').strip() or 'Объединённый маршрут'
    raw_ids = data.get('ids')
    if not isinstance(raw_ids, list):
        return jsonify({'error': 'ids must be a list'}), 400

    routes, seen = [], set()
    for rid in raw_ids:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        if rid in seen:
            continue
        seen.add(rid)
        r = _routes.get(rid)
        if r:
            routes.append(r)

    if len(routes) < 2:
        return jsonify({'error': 'need at least 2 routes'}), 400

    segments = _stitch_routes(routes)
    if not segments:
        return jsonify({'error': 'no geometry'}), 400

    # папку сохраняем, если все части лежали в одной
    folders = {(r.get('folder') or '') for r in routes}
    folder = next(iter(folders)) if len(folders) == 1 else ''
    visible = any(r.get('visible') for r in routes)

    rid = _routes.new_id()
    _routes.put({
        'id': rid, 'name': name, 'branch': name,
        'folder': folder, 'visible': visible, 'segments': segments,
    })
    for r in routes:
        _routes.pop(r['id'])

    _routes.touch()
    return jsonify(_routes.get(rid)), 201


@kmz_bp.route('/export', methods=['POST'])
def export() -> Any:
    data = request.get_json() or {}
    ids = data.get('ids', [])
    group_by_branch = bool(data.get('group_by_branch'))

    kml = simplekml.Kml()
    folders = {}
    for rid in ids:
        r = _routes.get(rid)
        if not r:
            continue
        if group_by_branch and r.get('branch'):
            container = folders.setdefault(
                r['branch'], kml.newfolder(name=r['branch'])
            )
        else:
            container = kml
        segments = r.get('segments') or []
        color = _route_kml_color(r.get('name') or '')
        if len(segments) == 1:
            ls = container.newlinestring(name=r['name'])
            ls.coords = [(p[1], p[0]) for p in segments[0]]
            ls.style.linestyle.color = color
            ls.style.linestyle.width = 3
        elif segments:
            mg = container.newmultigeometry(name=r['name'])
            for seg in segments:
                ls = mg.newlinestring()
                ls.coords = [(p[1], p[0]) for p in seg]
                ls.style.linestyle.color = color
                ls.style.linestyle.width = 3

    closures = _routes.closures_list()
    if closures:
        cfol = kml.newfolder(name='Муфты')
        for c in closures:
            pt = cfol.newpoint(name=c['name'])
            pt.coords = [(c['lng'], c['lat'])]
            pt.style.iconstyle.color = _route_kml_color(c['name'])

    buf = io.BytesIO()
    kml.savekmz(buf)
    buf.seek(0)
    return send_file(
        buf,
        mimetype='application/vnd.google-earth.kmz',
        as_attachment=True,
        download_name='routes.kmz',
    )


@kmz_bp.route('/export_tree', methods=['POST'])
def export_tree() -> Any:
    data = request.get_json(silent=True) or {}
    only_visible = bool(data.get('only_visible'))

    tree_root = os.path.join(UPLOAD_DIR, 'tree')
    if os.path.exists(tree_root):
        try:
            shutil.rmtree(tree_root)
        except OSError as e:
            print('export_tree: rmtree failed:', e)
    os.makedirs(tree_root, exist_ok=True)

    used_paths = set()
    written = skipped = 0

    for r in _routes.all():
        if only_visible and not r.get('visible'):
            skipped += 1
            continue

        rel = _tree_route_relative_path(r)
        full = os.path.join(tree_root, rel)
        if full in used_paths:
            base, ext = os.path.splitext(full)
            i = 2
            while f'{base}__{i}{ext}' in used_paths:
                i += 1
            full = f'{base}__{i}{ext}'
        used_paths.add(full)

        try:
            _write_route_kmz_to_file(r, full)
            written += 1
        except OSError as e:
            print('export_tree: write failed for', r.get('id'), e)
            skipped += 1

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(tree_root):
            for fn in files:
                full = os.path.join(root, fn)
                z.write(full, os.path.relpath(full, tree_root))
    buf.seek(0)

    return send_file(buf, mimetype='application/zip',
                     as_attachment=True, download_name='routes_tree.zip')


# ============================ Folders API ============================

@kmz_bp.route('/folders', methods=['GET'])
def folders_get() -> Any:
    return jsonify(_routes.folders_list())


@kmz_bp.route('/folders', methods=['POST'])
def folders_add() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty'}), 400
    _routes.folder_add(path)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.folders_list()})


@kmz_bp.route('/folders', methods=['DELETE'])
def folders_delete() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty'}), 400
    _routes.folder_delete(path)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.folders_list()})


@kmz_bp.route('/folders/rename', methods=['POST'])
def folders_rename() -> Any:
    data = request.get_json() or {}
    old = (data.get('old') or '').strip().strip('/')
    new = (data.get('new') or '').strip().strip('/')
    if not old or not new:
        return jsonify({'error': 'empty'}), 400
    _routes.folder_rename(old, new)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.folders_list()})


@kmz_bp.route('/folders/move', methods=['POST'])
def folders_move() -> Any:
    """Переносит папку со всем содержимым одним запросом вместо N+1 PATCH."""
    data = request.get_json(silent=True) or {}
    old = (data.get('old') or '').strip().strip('/')
    new = (data.get('new') or '').strip().strip('/')

    if not old:
        return jsonify({'error': 'empty old'}), 400
    if new == old or new.startswith(old + '/'):
        return jsonify({'error': 'bad target'}), 400

    moved = _routes.folder_move(old, new)
    if moved:
        _routes.touch()
    return jsonify({'ok': True, 'routes': moved, 'folders': _routes.folders_list()})


# ============================ JSON state import helpers ============================

def _json_upload_payload(field: str = 'file'):
    """Читает JSON из multipart-загрузки. Возвращает (payload, ready_response)."""
    f = request.files.get(field)
    if not f:
        return None, (jsonify({'error': 'no file'}), 400)
    try:
        payload = json.loads(f.read().decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, (jsonify({'error': f'bad json: {e}'}), 400)
    if not isinstance(payload, dict):
        return None, (jsonify({'error': 'json must be an object'}), 400)
    return payload, None


def _atomic_write_json(path: str, payload: dict):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, path)


_MEI_DIR_RE = re.compile(r'^_MEI[0-9A-Za-z]+$')


def _rmtree_force(path: str):
    """rmtree, который снимает read-only и не падает на занятых файлах."""

    def _on_error(func, target, _exc_info):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    try:
        shutil.rmtree(path, onexc=_on_error)
    except TypeError:  # Python < 3.12
        shutil.rmtree(path, onerror=_on_error)


def _cleanup_stale_mei(roots=None, current=None, min_age_sec: float = 600.0,
                       force: bool = False) -> int:
    """Удаляет старые каталоги распаковки PyInstaller (_MEI*).

    PyInstaller onefile распаковывается в текущую папку; после падений и
    обновлений там остаются каталоги _MEI*. Чистим только в собранной версии,
    только по шаблону имени, не трогая текущий sys._MEIPASS, каталоги моложе
    min_age_sec и занятые запущенным экземпляром (Windows не даст удалить
    загруженные DLL — ошибка игнорируется).
    """
    if not force and not getattr(sys, 'frozen', False):
        return 0

    current = current if current is not None else getattr(sys, '_MEIPASS', None)
    current_real = os.path.normcase(os.path.realpath(current)) if current else None

    if roots is None:
        roots = [BASE_DIR, os.getcwd()]
        if current:
            roots.append(os.path.dirname(os.path.abspath(current)))

    seen = set()
    cutoff = time.time() - min_age_sec
    removed = 0

    for root in roots:
        if not root:
            continue
        real_root = os.path.normcase(os.path.realpath(root))
        if real_root in seen:
            continue
        seen.add(real_root)
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for entry in entries:
            if not _MEI_DIR_RE.match(entry.name):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if entry.stat(follow_symlinks=False).st_mtime > cutoff:
                    continue
            except OSError:
                continue
            path = os.path.abspath(entry.path)
            if current_real and os.path.normcase(os.path.realpath(path)) == current_real:
                continue
            try:
                _rmtree_force(path)
                removed += 1
            except OSError:
                continue

    if removed:
        print(f'cleanup: removed {removed} stale _MEI dir(s)')
    return removed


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


def _replace_state_file(path: str, payload: dict, cancel_pending, reload_fn):
    """
    Заменяет файл состояния с бэкапом и откатом.

    Возвращает None при успехе или ответ (jsonify, код) при ошибке, чтобы
    на диске не остался нечитаемый файл.
    """
    backup = None
    if os.path.exists(path):
        backup = path + '.bak'
        try:
            shutil.copy2(path, backup)
        except OSError as e:
            print('import: backup failed:', e)
            backup = None

    # отложенная запись старого состояния не должна перетереть импорт
    cancel_pending()
    _atomic_write_json(path, payload)

    try:
        reload_fn()
    except Exception as e:
        print('import: reload failed:', e)
        if backup:
            try:
                os.replace(backup, path)
            except OSError as e2:
                print('import: rollback failed:', e2)
        try:
            reload_fn()
        except Exception:
            pass
        return jsonify({'error': f'import failed: {e}'}), 500
    return None


def _validate_routes_state(payload: dict):
    if not isinstance(payload, dict):
        return 'state must be an object'
    routes = payload.get('routes', [])
    if not isinstance(routes, list):
        return 'routes must be a list'
    for i, r in enumerate(routes):
        if not isinstance(r, dict):
            return f'routes[{i}] must be an object'
        try:
            int(r['id'])
        except (KeyError, TypeError, ValueError):
            return f'routes[{i}].id must be an integer'
        if 'segments' in r:
            _, seg_err = _validate_segments(r['segments'])
            if seg_err:
                return f'routes[{i}].{seg_err}'
        if 'points' in r and not isinstance(r['points'], list):
            return f'routes[{i}].points must be a list'
        for key in ('name', 'folder'):
            if key in r and not isinstance(r[key], str):
                return f'routes[{i}].{key} must be a string'
        if r.get('branch') is not None and not isinstance(r['branch'], str):
            return f'routes[{i}].branch must be a string or null'

    schema = payload.get('schemaVersion', SCHEMA_VERSION)
    if not isinstance(schema, int) or isinstance(schema, bool):
        return 'schemaVersion must be an integer'
    if schema > SCHEMA_VERSION:
        return f'unsupported schemaVersion {schema}'

    folders = payload.get('customFolders', [])
    if not isinstance(folders, list) or any(not isinstance(x, str) for x in folders):
        return 'customFolders must be a list of strings'

    closures = payload.get('closures', [])
    if not isinstance(closures, list):
        return 'closures must be a list'
    for i, c in enumerate(closures):
        if not isinstance(c, dict):
            return f'closures[{i}] must be an object'
        try:
            float(c['lat'])
            float(c['lng'])
        except (KeyError, TypeError, ValueError):
            return f'closures[{i}] must have numeric lat/lng'
        if 'folder' in c and not isinstance(c['folder'], str):
            return f'closures[{i}].folder must be a string'

    closure_folders = payload.get('closureFolders', [])
    if not isinstance(closure_folders, list) or any(
        not isinstance(x, str) for x in closure_folders
    ):
        return 'closureFolders must be a list of strings'

    trash = payload.get('trash', [])
    if not isinstance(trash, list):
        return 'trash must be a list'
    for i, item in enumerate(trash):
        if not isinstance(item, dict):
            return f'trash[{i}] must be an object'
        if item.get('type') not in ('route', 'closure'):
            return f'trash[{i}].type must be route or closure'
        if not isinstance(item.get('data'), dict):
            return f'trash[{i}].data must be an object'
    return None


def _validate_gpon_state(payload: dict):
    if not isinstance(payload, dict):
        return 'state must be an object'
    geo = payload.get('geo')
    if geo is not None:
        if not isinstance(geo, dict):
            return 'geo must be an object'
        for key, value in geo.items():
            if not isinstance(value, dict):
                return f'geo[{key!r}] must be an object'
            for axis in ('lat', 'lng'):
                try:
                    float(value[axis])
                except (KeyError, TypeError, ValueError):
                    return f'geo[{key!r}].{axis} must be a number'

    onus = payload.get('onus')
    if onus is not None and not isinstance(onus, list):
        return 'onus must be a list'

    files = payload.get('geoFiles')
    if files is not None and (
        not isinstance(files, list) or any(not isinstance(x, str) for x in files)
    ):
        return 'geoFiles must be a list of strings'

    vg = payload.get('vgFile')
    if vg is not None and not isinstance(vg, str):
        return 'vgFile must be a string'
    return None


# ============================ KMZ state export/import ============================

@state_bp.route('/state/export', methods=['GET'])
def state_export() -> Any:
    if not os.path.exists(STATE_FILE):
        return jsonify({'routes': [], 'customFolders': [], 'next_id': 1})
    return send_file(STATE_FILE, mimetype='application/json',
                     as_attachment=True, download_name='state.json')


@state_bp.route('/state/import', methods=['POST'])
def state_import() -> Any:
    payload, error = _json_upload_payload()
    if error:
        return error

    problem = _validate_routes_state(payload)
    if problem:
        return jsonify({'error': problem}), 400

    # страховка: перед импортом сохраняем текущее состояние отдельной копией
    _state_backup('import')
    error = _replace_state_file(STATE_FILE, payload, _routes.saver.cancel, _routes.load)
    if error:
        return error

    return jsonify({
        'ok': True,
        'routes': len(_routes.all()),
        'folders': len(_routes.folders_list()),
    })


# ============================ GPON API ============================

@gpon_bp.route('/gpon/geo', methods=['POST'])
def gpon_geo_save() -> Any:
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get('geo'), dict):
        return jsonify({'error': 'geo must be dict'}), 400

    _gpon.set_geo(data['geo'], files=data.get('geoFiles'))
    _gpon.touch()
    return jsonify({'ok': True, 'geo': len(_gpon.geo)})


@gpon_bp.route('/gpon/onus', methods=['POST'])
def gpon_onus_save() -> Any:
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get('onus'), list):
        return jsonify({'error': 'onus must be list'}), 400

    _gpon.set_onus(data['onus'], vg_file=data.get('vgFile'))
    _gpon.touch()
    return jsonify({'ok': True, 'onus': len(_gpon.onus)})


@gpon_bp.route('/gpon/geo/point', methods=['POST'])
def gpon_geo_point_edit() -> Any:
    data = request.get_json(silent=True) or {}
    addr = (data.get('addr') or '').strip()
    if not addr:
        return jsonify({'error': 'empty addr'}), 400

    try:
        lat = float(data.get('lat'))
        lng = float(data.get('lng'))
    except (TypeError, ValueError):
        return jsonify({'error': 'bad lat/lng'}), 400

    _gpon.set_geo_point(addr, lat, lng, data.get('address') or addr)
    _gpon.touch()
    return jsonify({'ok': True, 'addr': addr, 'lat': lat, 'lng': lng})


@gpon_bp.route('/gpon/state', methods=['GET'])
def gpon_state_get() -> Any:
    return jsonify(_gpon.snapshot())


@gpon_bp.route('/gpon/state', methods=['POST'])
def gpon_state_post() -> Any:
    data = request.get_json(silent=True) or {}
    if isinstance(data.get('geo'), dict):
        _gpon.set_geo(data['geo'], files=data.get('geoFiles'))
    if isinstance(data.get('onus'), list):
        _gpon.set_onus(data['onus'], vg_file=data.get('vgFile'))
    _gpon.touch()
    return jsonify({'ok': True, 'geo': len(_gpon.geo), 'onus': len(_gpon.onus)})


@gpon_bp.route('/gpon/state', methods=['DELETE'])
def gpon_state_delete() -> Any:
    _gpon.reset()
    _gpon.touch()
    return jsonify({'ok': True})


@gpon_bp.route('/gpon/state/export', methods=['GET'])
def gpon_state_export() -> Any:
    if not os.path.exists(GPON_FILE):
        return jsonify({'geo': {}, 'onus': [], 'geoFiles': [], 'vgFile': None})
    return send_file(GPON_FILE, mimetype='application/json',
                     as_attachment=True, download_name='gpon_state.json')


@gpon_bp.route('/gpon/state/import', methods=['POST'])
def gpon_state_import() -> Any:
    payload, error = _json_upload_payload()
    if error:
        return error

    problem = _validate_gpon_state(payload)
    if problem:
        return jsonify({'error': problem}), 400

    error = _replace_state_file(GPON_FILE, payload, _gpon.saver.cancel, _gpon.load)
    if error:
        return error

    return jsonify({
        'ok': True,
        'geo': len(_gpon.geo),
        'onus': len(_gpon.onus),
        'geoFiles': _gpon.geo_files,
        'vgFile': _gpon.vg_file,
    })


# ============================ Offline maps (MBTiles) ============================

MAP_NAME_RE = re.compile(r'^[^\x00-\x1f/\\:*?"<>|]+\.mbtiles$', re.IGNORECASE)


def _safe_map_filename(name):
    """Только имя файла .mbtiles без путей и служебных символов."""
    name = os.path.basename((name or '').strip())
    if not name.lower().endswith('.mbtiles') or name.startswith('.'):
        return None
    if not MAP_NAME_RE.match(name):
        return None
    return name


def _mbtiles_info(path):
    """Читает метаданные MBTiles; None, если файл не похож на MBTiles."""
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=3)
    except sqlite3.Error:
        return None
    try:
        try:
            meta = {str(k): str(v) for k, v in
                    conn.execute('SELECT name, value FROM metadata').fetchall()}
        except sqlite3.Error:
            meta = {}

        try:
            has_tiles = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='tiles'"
            ).fetchone() is not None
        except sqlite3.Error:
            return None
        if not has_tiles:
            return None

        def _int(value):
            try:
                return int(float(value))
            except (TypeError, ValueError):
                return None

        minzoom = _int(meta.get('minzoom'))
        maxzoom = _int(meta.get('maxzoom'))
        if minzoom is None or maxzoom is None:
            try:
                row = conn.execute(
                    'SELECT MIN(zoom_level), MAX(zoom_level) FROM tiles'
                ).fetchone()
                if row:
                    if minzoom is None:
                        minzoom = _int(row[0])
                    if maxzoom is None:
                        maxzoom = _int(row[1])
            except sqlite3.Error:
                pass

        bounds = None
        if meta.get('bounds'):
            try:
                parts = [float(x) for x in meta['bounds'].split(',')]
                if len(parts) == 4:
                    bounds = parts
            except ValueError:
                bounds = None

        return {
            'file': os.path.basename(path),
            'name': os.path.splitext(os.path.basename(path))[0],
            'size': os.path.getsize(path),
            'minzoom': minzoom,
            'maxzoom': maxzoom,
            'scheme': 'xyz' if meta.get('scheme', '').lower() == 'xyz' else 'tms',
            'bounds': bounds,
            'center': meta.get('center'),
        }
    finally:
        conn.close()


def _maps_list():
    items = []
    try:
        names = sorted(os.listdir(MAPS_DIR))
    except OSError:
        return items
    for fn in names:
        path = os.path.join(MAPS_DIR, fn)
        if os.path.isfile(path) and fn.lower().endswith('.mbtiles'):
            info = _mbtiles_info(path)
            if info:
                items.append(info)
    return items


def _map_file(name):
    safe = _safe_map_filename(name)
    if not safe:
        return None
    path = os.path.join(MAPS_DIR, safe)
    return path if os.path.isfile(path) else None


@maps_bp.route('/maps', methods=['GET'])
def maps_list_route() -> Any:
    return jsonify(_maps_list())


@maps_bp.route('/maps', methods=['POST'])
def maps_upload_route() -> Any:
    upload = request.files.get('file')
    if upload is None or not upload.filename:
        return jsonify({'error': 'file is required'}), 400
    name = _safe_map_filename(upload.filename)
    if not name:
        return jsonify({'error': 'only .mbtiles files are supported'}), 400

    dest = os.path.join(MAPS_DIR, name)
    tmp = dest + '.part'
    upload.save(tmp)
    try:
        if _mbtiles_info(tmp) is None:
            return jsonify({'error': 'not a valid MBTiles file'}), 400
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return jsonify(_mbtiles_info(dest)), 201


@maps_bp.route('/maps/<name>', methods=['DELETE'])
def maps_delete_route(name) -> Any:
    path = _map_file(name)
    if not path:
        return jsonify({'error': 'not found'}), 404
    try:
        os.remove(path)
    except OSError as exc:
        return jsonify({'error': str(exc)}), 500
    return jsonify({'ok': True})


@maps_bp.route('/maps/<name>/tile/<int:z>/<int:x>/<int:y>')
def maps_tile_route(name, z, x, y) -> Any:
    path = _map_file(name)
    if not path or z < 0 or x < 0 or y < 0:
        return ('', 404)
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=3)
    except sqlite3.Error:
        return ('', 500)
    try:
        row = conn.execute(
            'SELECT tile_data FROM tiles '
            'WHERE zoom_level=? AND tile_column=? AND tile_row=?',
            (z, x, y),
        ).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        conn.close()

    if not row:
        return ('', 204)
    data = row[0]
    if isinstance(data, memoryview):
        data = data.tobytes()
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        mime = 'image/png'
    elif data[:2] == b'\xff\xd8':
        mime = 'image/jpeg'
    elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        mime = 'application/octet-stream'
    return Response(data, mimetype=mime,
                    headers={'Cache-Control': 'public, max-age=86400'})


# ============================ Запуск сервера ============================

def _setup_logging():
    """Пишет логи приложения и waitress в data/app.log с ротацией."""
    formatter = logging.Formatter(
        '%(asctime)s %(levelname)s %(name)s: %(message)s')
    try:
        handler = RotatingFileHandler(
            LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding='utf-8')
        handler.setFormatter(formatter)
    except OSError as exc:
        print('log: не удалось открыть файл лога:', exc)
        return

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    app.logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in app.logger.handlers):
        app.logger.addHandler(handler)
    logging.getLogger('waitress').setLevel(logging.INFO)

def _port_is_busy(host: str, port: int) -> bool:
    """Проверяет, можно ли занять порт (без реального запуска сервера)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # SO_REUSEADDR на Windows позволяет «сесть» на уже занятый порт,
        # поэтому для проверки занятости его не ставим.
        try:
            sock.bind((host, port))
        except OSError:
            return True
        return False


def _looks_like_vols(port: int, timeout: float = 1.5) -> bool:
    """Отвечает ли на порту это же приложение (заголовок X-Vols или HTML)."""
    try:
        import urllib.request
        with urllib.request.urlopen(
                f'http://127.0.0.1:{port}/', timeout=timeout) as resp:
            if resp.headers.get('X-Vols') == '1':
                return True
            body = resp.read(4096).decode('utf-8', 'ignore')
            return 'KMZ + GPON' in body
    except Exception:
        return False


def _find_free_port(host: str = '127.0.0.1',
                    start: int = 5001, end: int = 5100):
    """Первый свободный порт в диапазоне; иначе — выданный системой."""
    for port in range(start, end + 1):
        if not _port_is_busy(host, port):
            return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, 0))
            return sock.getsockname()[1]
        except OSError:
            return None


def _console_pause(message: str = 'Нажмите Enter, чтобы закрыть окно...') -> None:
    """Пауза, чтобы окно консоли не исчезло до прочтения сообщения."""
    try:
        input(message)
    except (EOFError, KeyboardInterrupt):
        time.sleep(5)


def _console_ask(prompt: str, default: str = 'n') -> str:
    try:
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    return answer or default


def _serve_app(host: str, port: int, debug: bool) -> None:
    """Запускает HTTP-сервер: waitress в обычном режиме, Flask в отладке."""
    if debug:
        app.run(debug=True, host=host, port=port)
        return
    try:
        from waitress import serve
    except ImportError:
        print('[ВНИМАНИЕ] waitress не установлен — используется dev-сервер.')
        app.run(debug=False, host=host, port=port)
        return
    print('Сервер: waitress')
    serve(app, host=host, port=port, threads=8)


def _start_server(debug: bool) -> None:
    """Запускает Flask на 5000 или предлагает свободный порт."""
    host = '127.0.0.1'
    port = 5000

    if _port_is_busy(host, port):
        if _looks_like_vols(port):
            print()
            print('=' * 64)
            print('Приложение уже запущено.')
            print(f'Откройте в браузере: http://{host}:{port}')
            print('Если старая копия не отвечает — закройте процесс app.exe')
            print('в диспетчере задач и запустите программу снова.')
            print('=' * 64)
            _console_pause()
            return

        print()
        print('=' * 64)
        print(f'Порт {port} занят другой программой.')
        print('Можно запустить на свободном порту, но не запускайте')
        print('одновременно два экземпляра приложения: они делят одни')
        print('и те же файлы данных.')
        print('=' * 64)
        answer = _console_ask('Занять свободный порт? [y/N]: ', 'n')
        if answer not in ('y', 'yes', 'д', 'да', '1'):
            _console_pause('Работа завершена. Нажмите Enter...')
            return
        free = _find_free_port(host)
        if free is None:
            print('Свободный порт не найден. Закройте лишние программы.')
            _console_pause()
            return
        port = free
        print(f'Использую свободный порт {port}.')

    print(f'Откройте в браузере: http://{host}:{port}')
    try:
        _serve_app(host, port, debug)
    except KeyboardInterrupt:
        print('Остановлено.')
    except OSError as exc:
        print()
        print(f'[ОШИБКА] Не удалось запустить сервер: {exc}')
        _console_pause()


# ============================ Отчёты ============================

REPORT_STATUS_LABELS = {
    'active': 'Активна',
    'off': 'Отключена',
    'block': 'Заблокирована',
    'other': 'Другое',
}


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * radius * math.asin(math.sqrt(a))


def _route_length_m(route: dict) -> float:
    total = 0.0
    for seg in _route_segments(route):
        for (lat1, lon1), (lat2, lon2) in zip(seg, seg[1:]):
            total += _haversine_m(lat1, lon1, lat2, lon2)
    return total


def _gpon_status_key(status: Any) -> str:
    text = str(status or '').strip().lower()
    if not text:
        return 'other'
    if re.search(r'активн', text):
        return 'active'
    if re.search(r'отключ|неактивн|отсутств|нет сигнала', text):
        return 'off'
    if re.search(r'заблокир|блок|недостат|приостанов|заморож|не ?оплач|долг', text):
        return 'block'
    if re.search(r'active|online|up\b|вкл', text):
        return 'active'
    if re.search(r'off|disabled|down\b|откл', text):
        return 'off'
    if re.search(r'block|suspend|freeze|неоплач', text):
        return 'block'
    return 'other'


def _natural_key(value: Any) -> list:
    text = str(value or '')
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r'(\d+)', text)]


def _sort_onus_for_report(onus: list[dict]) -> list[dict]:
    """ONU по веткам, внутри ветки — по адресу (числа естественно)."""
    return sorted(
        onus,
        key=lambda o: (
            _natural_key(o.get('branch')),
            _natural_key(o.get('address')),
        ),
    )


def _report_data() -> dict[str, Any]:
    routes = []
    folder_stats: dict[str, dict[str, float]] = {}
    for r in _routes.all():
        segments = _route_segments(r)
        length = _route_length_m(r)
        points = sum(len(seg) for seg in segments)
        row = {
            'id': r.get('id'),
            'name': r.get('name') or '',
            'folder': r.get('folder') or '',
            'branch': r.get('branch') or '',
            'points': points,
            'segments': len(segments),
            'length_m': length,
            'visible': bool(r.get('visible', True)),
        }
        routes.append(row)
        key = row['folder'] or '(без папки)'
        stat = folder_stats.setdefault(key, {'routes': 0, 'length_m': 0.0})
        stat['routes'] += 1
        stat['length_m'] += length

    closures = [
        {
            'id': c.get('id'),
            'name': c.get('name') or '',
            'folder': c.get('folder') or '',
            'lat': c.get('lat'),
            'lng': c.get('lng'),
        }
        for c in _routes.closures_list()
    ]
    closure_folders: dict[str, int] = {}
    for c in closures:
        closure_folders[c['folder']] = closure_folders.get(c['folder'], 0) + 1

    onus = [dict(o) for o in _gpon.onus]
    status_counts = {key: 0 for key in REPORT_STATUS_LABELS}
    for o in onus:
        status_counts[_gpon_status_key(o.get('status'))] += 1
    with_coords = sum(1 for o in onus if o.get('lat') is not None and o.get('lng') is not None)

    return {
        'routes': routes,
        'closures': closures,
        'onus': onus,
        'folder_stats': folder_stats,
        'closure_folders': closure_folders,
        'status_counts': status_counts,
        'with_coords': with_coords,
        'total_length_m': sum(r['length_m'] for r in routes),
        'visible_routes': sum(1 for r in routes if r['visible']),
    }


def _xlsx_safe(value: Any) -> Any:
    """Не даёт пользовательским строкам стать формулами в Excel."""
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@'):
        return "'" + value
    return value


def _xlsx_sheet(ws, headers, rows, widths):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws.append(headers)
    fill = PatternFill('solid', fgColor='1F2937')
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = fill
        cell.alignment = Alignment(horizontal='center', vertical='center')
    for row in rows:
        ws.append([_xlsx_safe(value) for value in row])
    ws.freeze_panes = 'A2'
    if ws.max_row >= 1:
        ws.auto_filter.ref = ws.dimensions
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width


def _build_xlsx_report() -> io.BytesIO:
    from openpyxl import Workbook

    data = _report_data()
    wb = Workbook()
    ws = wb.active
    ws.title = 'Сводка'

    generated = datetime.now().strftime('%d.%m.%Y %H:%M')
    summary = [
        ('Сформирован', generated),
        ('Версия приложения', APP_VERSION),
        ('Схема данных', SCHEMA_VERSION),
        ('Маршрутов', len(data['routes'])),
        ('Видимых маршрутов', data['visible_routes']),
        ('Суммарная длина, км', round(data['total_length_m'] / 1000, 2)),
        ('Муфт', len(data['closures'])),
        ('Папок маршрутов', len(data['folder_stats'])),
        ('Папок муфт', len(data['closure_folders'])),
        ('ONU', len(data['onus'])),
        ('ONU с координатами', data['with_coords']),
        ('ONU без координат', len(data['onus']) - data['with_coords']),
        ('Активных', data['status_counts']['active']),
        ('Отключённых', data['status_counts']['off']),
        ('Заблокированных', data['status_counts']['block']),
        ('Других', data['status_counts']['other']),
    ]
    _xlsx_sheet(ws, ['Показатель', 'Значение'], summary, [32, 24])

    ws = wb.create_sheet('Маршруты')
    route_rows = [
        (
            r['id'], r['name'], r['folder'], r['branch'], r['points'],
            r['segments'], round(r['length_m'] / 1000, 3),
            'да' if r['visible'] else 'нет',
        )
        for r in sorted(data['routes'], key=lambda x: (x['folder'], x['name'].lower()))
    ]
    _xlsx_sheet(
        ws, ['ID', 'Маршрут', 'Папка', 'Ветка', 'Точек', 'Сегментов', 'Длина, км', 'Видим'],
        route_rows, [7, 42, 30, 26, 8, 10, 12, 8])

    ws = wb.create_sheet('Муфты')
    closure_rows = [
        (c['id'], c['name'], c['folder'], c['lat'], c['lng'])
        for c in sorted(data['closures'], key=lambda x: (x['folder'], x['name'].lower()))
    ]
    _xlsx_sheet(ws, ['ID', 'Муфта', 'Папка', 'Широта', 'Долгота'],
                closure_rows, [7, 36, 28, 12, 12])

    ws = wb.create_sheet('GPON статусы')
    total = len(data['onus']) or 1
    status_rows = [
        (label, data['status_counts'][key], round(data['status_counts'][key] * 100 / total, 1))
        for key, label in REPORT_STATUS_LABELS.items()
    ]
    _xlsx_sheet(ws, ['Статус', 'Количество', 'Доля, %'], status_rows, [24, 14, 12])

    ws = wb.create_sheet('GPON ONU')
    onu_rows = [
        (
            o.get('address') or '', o.get('login') or '', o.get('branch') or '',
            REPORT_STATUS_LABELS[_gpon_status_key(o.get('status'))],
            o.get('lat'), o.get('lng'),
        )
        for o in _sort_onus_for_report(data['onus'])
    ]
    _xlsx_sheet(ws, ['Адрес', 'Логин', 'Ветка', 'Статус', 'Широта', 'Долгота'],
                onu_rows, [42, 24, 28, 16, 12, 12])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


_PDF_FONTS: tuple[str, str] | None = None


def _pdf_fonts() -> tuple[str, str]:
    global _PDF_FONTS
    if _PDF_FONTS:
        return _PDF_FONTS
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    candidates = [
        (r'C:\Windows\Fonts\arial.ttf', r'C:\Windows\Fonts\arialbd.ttf'),
        (r'C:\Windows\Fonts\segoeui.ttf', r'C:\Windows\Fonts\segoeuib.ttf'),
        (r'C:\Windows\Fonts\tahoma.ttf', r'C:\Windows\Fonts\tahomabd.ttf'),
    ]
    for regular, bold in candidates:
        if not (os.path.exists(regular) and os.path.exists(bold)):
            continue
        try:
            pdfmetrics.registerFont(TTFont('VolsSans', regular))
            pdfmetrics.registerFont(TTFont('VolsSans-Bold', bold))
            _PDF_FONTS = ('VolsSans', 'VolsSans-Bold')
            return _PDF_FONTS
        except Exception as exc:  # noqa: BLE001 - шрифт может быть занят
            print('report font:', exc)
    _PDF_FONTS = ('Helvetica', 'Helvetica-Bold')
    return _PDF_FONTS


def _build_pdf_report() -> io.BytesIO:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )
    from xml.sax.saxutils import escape as xml_escape

    data = _report_data()
    font, font_bold = _pdf_fonts()
    page = landscape(A4)
    generated = datetime.now().strftime('%d.%m.%Y %H:%M')
    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor('#64748b'))
        canvas.drawString(15 * mm, 9 * mm, f'VOLS · отчёт от {generated}')
        canvas.drawRightString(page[0] - 15 * mm, 9 * mm, f'стр. {doc.page}')
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf, pagesize=page,
        leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=14 * mm, bottomMargin=16 * mm,
        title='VOLS — отчёт', author='VOLS',
    )
    title = ParagraphStyle(
        'title', fontName=font_bold, fontSize=18, leading=22,
        textColor=colors.HexColor('#0f172a'), spaceAfter=4)
    subtitle = ParagraphStyle(
        'subtitle', fontName=font, fontSize=9, leading=12,
        textColor=colors.HexColor('#475569'), spaceAfter=10)
    heading = ParagraphStyle(
        'heading', fontName=font_bold, fontSize=12, leading=15,
        textColor=colors.HexColor('#0f172a'), spaceBefore=10, spaceAfter=6)
    note = ParagraphStyle(
        'note', fontName=font, fontSize=8, leading=11,
        textColor=colors.HexColor('#475569'), spaceBefore=4)

    def table(rows, widths, align_right=()):
        t = Table(rows, colWidths=widths, repeatRows=1)
        style = [
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTNAME', (0, 0), (-1, 0), font_bold),
            ('FONTSIZE', (0, 0), (-1, -1), 8.5),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f2937')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cbd5e1')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1),
             [colors.white, colors.HexColor('#f1f5f9')]),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ]
        for col in align_right:
            style.append(('ALIGN', (col, 1), (col, -1), 'RIGHT'))
        t.setStyle(TableStyle(style))
        return t

    story = [
        Paragraph('VOLS — отчёт', title),
        Paragraph(
            f'Сформирован {generated} · версия {APP_VERSION} · '
            f'схема данных {SCHEMA_VERSION}', subtitle),
    ]

    summary_rows = [
        ['Показатель', 'Значение'],
        ['Маршрутов', str(len(data['routes']))],
        ['Видимых маршрутов', str(data['visible_routes'])],
        ['Суммарная длина', f"{data['total_length_m'] / 1000:.2f} км"],
        ['Муфт', str(len(data['closures']))],
        ['Папок маршрутов / муфт',
         f"{len(data['folder_stats'])} / {len(data['closure_folders'])}"],
        ['ONU', str(len(data['onus']))],
        ['ONU с координатами', f"{data['with_coords']} "
                               f"({data['with_coords'] * 100 / (len(data['onus']) or 1):.1f}%)"],
        ['ONU без координат', str(len(data['onus']) - data['with_coords'])],
    ]
    story.append(table(summary_rows, [70 * mm, 45 * mm], align_right=(1,)))

    story.append(Paragraph('Маршруты по папкам', heading))
    folder_rows = [['Папка', 'Маршрутов', 'Длина, км']]
    folders = sorted(
        data['folder_stats'].items(),
        key=lambda item: (-item[1]['length_m'], item[0].lower()))
    for name, stat in folders[:25]:
        folder_rows.append([
            xml_escape(name), str(stat['routes']),
            f"{stat['length_m'] / 1000:.2f}",
        ])
    if len(folders) > 25:
        folder_rows.append(['… и ещё папок', str(len(folders) - 25), ''])
    story.append(table(folder_rows, [130 * mm, 30 * mm, 35 * mm], align_right=(1, 2)))
    story.append(Paragraph(
        'PDF содержит сводку; полные списки всех маршрутов — в Excel-отчёте.', note))

    story.append(Paragraph('Самые длинные маршруты', heading))
    route_rows = [['Маршрут', 'Папка', 'Длина, км']]
    for r in sorted(data['routes'], key=lambda x: -x['length_m'])[:15]:
        route_rows.append([
            xml_escape(r['name']), xml_escape(r['folder'] or '—'),
            f"{r['length_m'] / 1000:.2f}",
        ])
    story.append(table(route_rows, [110 * mm, 80 * mm, 35 * mm], align_right=(2,)))

    story.append(Paragraph('Муфты по папкам', heading))
    closure_rows = [['Папка', 'Муфт']]
    cfolders = sorted(data['closure_folders'].items(), key=lambda x: (-x[1], x[0].lower()))
    for name, count in cfolders[:20]:
        closure_rows.append([xml_escape(name), str(count)])
    if len(cfolders) > 20:
        closure_rows.append(['… и ещё папок', str(len(cfolders) - 20)])
    story.append(table(closure_rows, [130 * mm, 30 * mm], align_right=(1,)))

    story.append(Paragraph('GPON по статусам', heading))
    total = len(data['onus']) or 1
    status_rows = [['Статус', 'Количество', 'Доля']]
    for key, label in REPORT_STATUS_LABELS.items():
        count = data['status_counts'][key]
        status_rows.append([label, str(count), f'{count * 100 / total:.1f}%'])
    story.append(table(status_rows, [80 * mm, 40 * mm, 40 * mm], align_right=(1, 2)))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    buf.seek(0)
    return buf


def _report_filename(suffix: str) -> str:
    return f'VOLS_report_{datetime.now().strftime("%Y-%m-%d")}.{suffix}'


@reports_bp.route('/reports/report.xlsx')
def reports_xlsx() -> Any:
    buf = _build_xlsx_report()
    resp = send_file(
        buf,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=_report_filename('xlsx'),
    )
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@reports_bp.route('/reports/summary.pdf')
def reports_pdf() -> Any:
    buf = _build_pdf_report()
    resp = send_file(
        buf, mimetype='application/pdf', as_attachment=True,
        download_name=_report_filename('pdf'),
    )
    resp.headers['Cache-Control'] = 'no-store'
    return resp
# ============================ PDF-фрагмент карты ============================

MAP_PDF_WIDTH = 2400
MAP_PDF_HEIGHT = 1500
MAP_TILE_LIMIT = 160


def _lon_to_px(lon: float, zoom: int) -> float:
    n = 256 * (2 ** zoom)
    return (lon + 180.0) / 360.0 * n


def _lat_to_px(lat: float, zoom: int) -> float:
    lat = max(-85.05112878, min(85.05112878, lat))
    n = 256 * (2 ** zoom)
    s = math.sin(math.radians(lat))
    y = 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)
    return y * n


def _px_to_lat(y: float, zoom: int) -> float:
    n = 256 * (2 ** zoom)
    g = 0.5 - y / n
    return 90.0 - 360.0 * math.atan(math.exp(-g * 2 * math.pi)) / math.pi


def _zoom_for_bbox(bbox, width: int = MAP_PDF_WIDTH,
                   height: int = MAP_PDF_HEIGHT) -> int:
    south, west, north, east = bbox
    for zoom in range(18, 10, -1):
        w = _lon_to_px(east, zoom) - _lon_to_px(west, zoom)
        h = _lat_to_px(south, zoom) - _lat_to_px(north, zoom)
        if w <= width * 0.92 and h <= height * 0.92:
            return zoom
    return 11


def _expand_bbox(bbox, meters: float):
    south, west, north, east = bbox
    lat_pad = meters / 111320.0
    mid = (south + north) / 2
    lon_pad = meters / (111320.0 * max(0.2, math.cos(math.radians(mid))))
    return (
        max(-85.0, south - lat_pad),
        max(-180.0, west - lon_pad),
        min(85.0, north + lat_pad),
        min(180.0, east + lon_pad),
    )


def _bbox_from_routes(routes):
    lats, lons = [], []
    for r in routes:
        for seg in _route_segments(r):
            for lat, lon in seg:
                lats.append(float(lat))
                lons.append(float(lon))
    if not lats:
        return None
    return (min(lats), min(lons), max(lats), max(lons))


def _bbox_from_payload(payload, routes):
    raw = payload.get('bbox')
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            south, west, north, east = (float(v) for v in raw)
        except (TypeError, ValueError):
            return None
        if south < north and west < east:
            return (south, west, north, east)
        return None
    return _bbox_from_routes(routes)


def _kml_rgb(color: str) -> tuple[int, int, int]:
    # KML: aabbggrr
    if len(color) != 8:
        return (37, 99, 235)
    b = int(color[2:4], 16)
    g = int(color[4:6], 16)
    r = int(color[6:8], 16)
    return (r, g, b)


def _kml_hex(color: str) -> str:
    r, g, b = _kml_rgb(color)
    return f'#{r:02x}{g:02x}{b:02x}'


def _tile_from_mbtiles(path: str, zoom: int, x: int, y: int):
    n = 2 ** zoom
    row = n - 1 - y
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=3)
    except sqlite3.Error:
        return None
    try:
        row_data = conn.execute(
            'SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?',
            (zoom, x, row),
        ).fetchone()
        return row_data[0] if row_data else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


_TILE_CACHE: dict[tuple, bytes] = {}
_TILE_CACHE_LOCK = threading.Lock()
_TILE_CACHE_LIMIT = 512


def _online_tile_url(provider: str, zoom: int, x: int, y: int) -> str:
    if provider == 'OSM DE':
        return f'https://tile.openstreetmap.de/{zoom}/{x}/{y}.png'
    if provider.startswith('Esri'):
        service = {
            'Esri Улицы': 'World_Street_Map',
            'Esri Спутник': 'World_Imagery',
            'Esri Топо': 'World_Topo_Map',
        }.get(provider, 'World_Street_Map')
        return (f'https://server.arcgisonline.com/ArcGIS/rest/services/'
                f'{service}/MapServer/tile/{zoom}/{y}/{x}')
    if provider.startswith('Carto'):
        style = 'dark_all' if 'Тёмная' in provider else 'light_all'
        return f'https://a.basemaps.cartocdn.com/{style}/{zoom}/{x}/{y}.png'
    return f'https://tile.openstreetmap.org/{zoom}/{x}/{y}.png'


def _tile_from_osm(provider: str, zoom: int, x: int, y: int):
    key = ('online', provider, zoom, x, y)
    with _TILE_CACHE_LOCK:
        cached = _TILE_CACHE.get(key)
    if cached is not None:
        return cached
    url = _online_tile_url(provider, zoom, x, y)
    try:
        req = urllib.request.Request(
            url, headers={'User-Agent': 'VOLS-local-viewer/1.0'})
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            data = resp.read()
    except Exception:
        return None
    with _TILE_CACHE_LOCK:
        if len(_TILE_CACHE) < _TILE_CACHE_LIMIT:
            _TILE_CACHE[key] = data
    return data


def _map_tile_source(base):
    """('mbtiles', path, info) | ('online', provider, None) | ('none', ...)."""
    if isinstance(base, dict):
        kind = base.get('kind')
        if kind == 'none':
            return ('none', None, None)
        if kind == 'local':
            path = _map_file(base.get('name') or '')
            if path:
                return ('mbtiles', path, _mbtiles_info(path))
            return ('none', None, None)
        if kind == 'online':
            return ('online', str(base.get('name') or ''), None)
    return ('online', '', None)


def _render_map_image(bbox, routes, closures, onus, base, zoom_offset=0):
    from PIL import Image, ImageDraw, ImageFont

    width, height = MAP_PDF_WIDTH, MAP_PDF_HEIGHT
    south, west, north, east = bbox
    zoom = _zoom_for_bbox(bbox, width, height)

    source, path, info = _map_tile_source(base)
    provider = path or ''
    if source == 'mbtiles' and info:
        max_zoom = info.get('maxzoom')
        if isinstance(max_zoom, int):
            zoom = min(zoom, max_zoom)
    if source in ('online', 'osm'):
        zoom = min(zoom, 19)
    zoom = max(10, min(19, zoom + int(zoom_offset)))

    left = (_lon_to_px(west, zoom) + _lon_to_px(east, zoom)) / 2 - width / 2
    top = (_lat_to_px(north, zoom) + _lat_to_px(south, zoom)) / 2 - height / 2

    img = Image.new('RGB', (width, height), '#e9eef5')
    draw = ImageDraw.Draw(img)
    try:
        label_font = ImageFont.truetype(r'C:\Windows\Fonts\arial.ttf', 18)
    except Exception:
        label_font = ImageFont.load_default()

    def px(lat, lon):
        return (_lon_to_px(lon, zoom) - left, _lat_to_px(lat, zoom) - top)

    # --- подложка ---
    def load_and_paste(src_kind, src_path, src_provider, z, left_px, top_px):
        x0 = int(math.floor(left_px / 256))
        y0 = int(math.floor(top_px / 256))
        x1 = int(math.floor((left_px + width) / 256))
        y1 = int(math.floor((top_px + height) / 256))
        max_index = 2 ** z - 1
        tile_list = [
            (tx, ty)
            for tx in range(x0, x1 + 1)
            for ty in range(y0, y1 + 1)
            if 0 <= tx <= max_index and 0 <= ty <= max_index
        ]
        if len(tile_list) > MAP_TILE_LIMIT:
            return 0

        def load_one(tx, ty):
            if src_kind == 'mbtiles' and src_path:
                return tx, ty, _tile_from_mbtiles(src_path, z, tx, ty)
            if src_kind == 'online':
                return tx, ty, _tile_from_osm(src_provider, z, tx, ty)
            return tx, ty, None

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            loaded = list(pool.map(lambda pos: load_one(*pos), tile_list))
        placed = 0
        for tx, ty, data in loaded:
            if not data:
                continue
            try:
                tile = Image.open(io.BytesIO(data)).convert('RGB')
            except Exception:
                continue
            img.paste(tile, (int(tx * 256 - left_px), int(ty * 256 - top_px)))
            placed += 1
        return placed

    for _ in range(3):
        left = (_lon_to_px(west, zoom) + _lon_to_px(east, zoom)) / 2 - width / 2
        top = (_lat_to_px(north, zoom) + _lat_to_px(south, zoom)) / 2 - height / 2
        x0 = int(math.floor(left / 256))
        y0 = int(math.floor(top / 256))
        x1 = int(math.floor((left + width) / 256))
        y1 = int(math.floor((top + height) / 256))
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= MAP_TILE_LIMIT:
            break
        zoom -= 1
    placed = load_and_paste(source, path, provider, zoom, left, top)

    # Если выбранная подложка не дала ни одного тайла (нет файла/зума/сети),
    # пробуем онлайн-OSM — лучше карта, чем пустой фон.
    if placed == 0:
        for fallback in ('OSM.org', 'OSM DE', 'Esri Улицы', 'Carto Светлая'):
            if fallback == provider:
                continue
            placed = load_and_paste('online', None, fallback, zoom, left, top)
            if placed:
                source, provider, path = 'online', fallback, None
                break

    if placed == 0:
        draw.text((24, 24), 'Подложка недоступна', fill=(100, 116, 139),
                  font=label_font)

    # --- маршруты ---
    for r in routes:
        color = _kml_rgb(_route_kml_color(r.get('name') or ''))
        for seg in _route_segments(r):
            pts = [px(lat, lon) for lat, lon in seg]
            if len(pts) < 2:
                continue
            draw.line(pts, fill=(255, 255, 255), width=9, joint='curve')
            draw.line(pts, fill=color, width=5, joint='curve')
        bbox_route = _bbox_from_routes([r])
        if bbox_route:
            lat = (bbox_route[0] + bbox_route[2]) / 2
            lon = (bbox_route[1] + bbox_route[3]) / 2
            draw.text(px(lat, lon), r.get('name') or '', fill=(15, 23, 42), font=label_font)

    # --- муфты ---
    for c in closures:
        try:
            x, y = px(float(c['lat']), float(c['lng']))
        except (KeyError, TypeError, ValueError):
            continue
        if -20 <= x <= width + 20 and -20 <= y <= height + 20:
            draw.ellipse((x - 8, y - 8, x + 8, y + 8), fill=(255, 255, 255))
            draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(37, 99, 235))

    # --- GPON ---
    status_colors = {
        'active': (34, 197, 94),
        'off': (148, 163, 184),
        'block': (239, 68, 68),
        'other': (148, 163, 184),
    }
    for o in onus:
        try:
            lat = float(o['lat'])
            lon = float(o['lng'])
        except (KeyError, TypeError, ValueError):
            continue
        if not (south <= lat <= north and west <= lon <= east):
            continue
        x, y = px(lat, lon)
        color = status_colors.get(_gpon_status_key(o.get('status')), status_colors['other'])
        draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=(255, 255, 255))
        draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=color)

    # --- масштабная линейка ---
    meters_per_px = 156543.03392 * math.cos(math.radians((south + north) / 2)) / (2 ** zoom)
    bar_m = 100 if meters_per_px < 2 else 500 if meters_per_px < 8 else 1000
    bar_px = max(30, int(bar_m / meters_per_px))
    draw.rectangle((24, height - 42, 24 + bar_px, height - 36), fill=(15, 23, 42))
    draw.text((24, height - 32), f'{bar_m} м', fill=(15, 23, 42))

    if source == 'online':
        attribution = ('© OpenStreetMap contributors' if provider in ('', 'OSM DE')
                       else f'© {provider}')
    elif path:
        attribution = f'Локальная карта: {os.path.basename(path)}'
    else:
        attribution = 'Без подложки'
    return img, {
        'zoom': zoom,
        'source': source,
        'attribution': attribution,
        'meters_per_px': meters_per_px,
    }


def _clean_map_onus(raw, bbox):
    south, west, north, east = bbox
    out = []
    if not isinstance(raw, list):
        return out
    for o in raw[:5000]:
        if not isinstance(o, dict):
            continue
        try:
            lat = float(o.get('lat'))
            lon = float(o.get('lng'))
        except (TypeError, ValueError):
            continue
        if not (south <= lat <= north and west <= lon <= east):
            continue
        out.append({
            'address': str(o.get('address') or ''),
            'login': str(o.get('login') or ''),
            'branch': str(o.get('branch') or ''),
            'status': o.get('status') or '',
            'lat': lat,
            'lng': lon,
        })
    return out


def _build_map_pdf(bbox, routes, closures, onus, base, title, include_list, zoom_offset=0):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )
    from xml.sax.saxutils import escape as xml_escape

    img, meta = _render_map_image(bbox, routes, closures, onus, base, zoom_offset=zoom_offset)
    png = io.BytesIO()
    img.save(png, format='PNG')
    png.seek(0)

    font, font_bold = _pdf_fonts()
    page = landscape(A4)
    generated = datetime.now().strftime('%d.%m.%Y %H:%M')
    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor('#64748b'))
        canvas.drawString(15 * mm, 9 * mm,
                          f'{meta["attribution"]} · VOLS · {generated}')
        canvas.drawRightString(page[0] - 15 * mm, 9 * mm, f'стр. {doc.page}')
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf, pagesize=page, leftMargin=12 * mm, rightMargin=12 * mm,
        topMargin=8 * mm, bottomMargin=14 * mm,
        title=title, author='VOLS',
    )
    title_style = ParagraphStyle(
        'title', fontName=font_bold, fontSize=16, leading=20,
        textColor=colors.HexColor('#0f172a'), spaceAfter=2)
    sub = ParagraphStyle(
        'sub', fontName=font, fontSize=8.5, leading=11,
        textColor=colors.HexColor('#475569'), spaceAfter=6)
    h2 = ParagraphStyle(
        'h2', fontName=font_bold, fontSize=10.5, leading=13,
        textColor=colors.HexColor('#0f172a'), spaceBefore=8, spaceAfter=4)
    small = ParagraphStyle(
        'small', fontName=font, fontSize=7, leading=9)

    story = [
        Paragraph(xml_escape(title), title_style),
        Paragraph(
            f'{generated} · маршрутов: {len(routes)} · муфт: {len(closures)} · '
            f'GPON: {len(onus)} · масштаб: z{meta["zoom"]}', sub),
    ]

    max_w = page[0] - 24 * mm
    ratio = img.height / img.width
    img_w = max_w
    img_h = img_w * ratio
    max_h = 165 * mm
    if img_h > max_h:
        img_h = max_h
        img_w = img_h / ratio
    story.append(Image(png, width=img_w, height=img_h))

    legend_rows = [['Маршрут', 'Длина']]
    for r in routes:
        legend_rows.append([
            Paragraph(
                f'<font color="{_kml_hex(_route_kml_color(r.get("name") or ""))}">■</font> '
                f'{xml_escape(r.get("name") or "")}',
                small),
            f'{_route_length_m(r) / 1000:.2f} км',
        ])
    if legend_rows:
        t = Table(legend_rows, colWidths=[120 * mm, 25 * mm], repeatRows=1)
        t.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTNAME', (0, 0), (-1, 0), font_bold),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f2937')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#cbd5e1')),
            ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))
        story.append(Spacer(1, 4 * mm))
        story.append(t)

    counts = {key: 0 for key in REPORT_STATUS_LABELS}
    for o in onus:
        counts[_gpon_status_key(o.get('status'))] += 1
    story.append(Paragraph(
        'GPON: ' + ' · '.join(
            f'{label}: {counts[key]}' for key, label in REPORT_STATUS_LABELS.items())
        + f' · Муфт в кадре: {len(closures)}', small))

    if include_list and onus:
        story.append(PageBreak())
        story.append(Paragraph('GPON в кадре — по веткам', h2))
        rows = [['Ветка', 'Адрес']]
        for o in _sort_onus_for_report(onus)[:1000]:
            rows.append([
                Paragraph(xml_escape(o['branch'] or '—'), small),
                Paragraph(xml_escape(o['address']), small),
            ])
        t = Table(rows, colWidths=[85 * mm, 175 * mm], repeatRows=1)
        t.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTNAME', (0, 0), (-1, 0), font_bold),
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f2937')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#cbd5e1')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))
        story.append(t)
        if len(onus) > 1000:
            story.append(Paragraph(
                f'Показаны первые 1000 из {len(onus)} ONU.', small))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    buf.seek(0)
    return buf


@reports_bp.route('/reports/map.pdf', methods=['POST'])
def reports_map_pdf() -> Any:
    payload = request.get_json(silent=True) or {}
    raw_ids = payload.get('route_ids') or []
    if not isinstance(raw_ids, list):
        return jsonify({'error': 'route_ids must be a list'}), 400
    routes = []
    for rid in raw_ids[:50]:
        try:
            route = _routes.get(int(rid))
        except (TypeError, ValueError):
            continue
        if route:
            routes.append(route)

    bbox = _bbox_from_payload(payload, routes)
    if not bbox:
        return jsonify({'error': 'route_ids or bbox required'}), 400

    try:
        buffer_m = float(payload.get('buffer_m', 200))
    except (TypeError, ValueError):
        buffer_m = 200
    buffer_m = max(0.0, min(2000.0, buffer_m))
    bbox = _expand_bbox(bbox, buffer_m)

    closures = [
        c for c in _routes.closures_list()
        if bbox[0] <= float(c.get('lat') or 0) <= bbox[2]
        and bbox[1] <= float(c.get('lng') or 0) <= bbox[3]
    ]
    try:
        zoom_offset = int(payload.get('zoom_offset', 0))
    except (TypeError, ValueError):
        zoom_offset = 0
    zoom_offset = max(-2, min(2, zoom_offset))

    onus = (_clean_map_onus(payload.get('onus'), bbox)
            if payload.get('include_gpon', True) else [])
    include_list = bool(payload.get('include_list', True))
    title = str(payload.get('title') or 'Фрагмент карты')
    base = payload.get('base') if isinstance(payload.get('base'), dict) else None

    buf = _build_map_pdf(
        bbox, routes, closures, onus, base, title, include_list,
        zoom_offset=zoom_offset)
    resp = send_file(
        buf, mimetype='application/pdf', as_attachment=True,
        download_name=f'VOLS_map_{datetime.now().strftime("%Y-%m-%d")}.pdf',
    )
    resp.headers['Cache-Control'] = 'no-store'
    return resp
# ============================ Boot ============================

for _bp in (pages_bp, kmz_bp, closures_bp, state_bp, gpon_bp, maps_bp, reports_bp):
    app.register_blueprint(_bp)

_routes.load()
_gpon.load()

if __name__ == '__main__':
    _setup_logging()

    # Подчищаем каталоги распаковки от прошлых запусков/падений.
    _cleanup_stale_mei()

    # Снимок состояния на старте: если следующая сессия что-то испортит,
    # будет к чему вернуться (в data/backups хранятся 10 последних копий).
    _state_backup('startup')

    # В сборке PyInstaller отладчик и reloader только вредят: reloader
    # запускает второй процесс с другим _MEIPASS, а Werkzeug-отладчик
    # открывает интерактивное выполнение кода на локальном порту.
    debug = not getattr(sys, 'frozen', False) and os.environ.get('VOLS_DEBUG') == '1'
    _start_server(debug)