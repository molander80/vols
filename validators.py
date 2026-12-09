"""Валидация и геометрия маршрутов."""
from __future__ import annotations

import hashlib
import json
import math
import re
import types

import settings

def _closure_folder(path):
    """Нормализует папку муфты: пустая -> корневая «Муфты»."""
    path = (path or '').strip().strip('/')
    return path or settings.CLOSURE_ROOT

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

    schema = payload.get('schemaVersion', settings.SCHEMA_VERSION)
    if not isinstance(schema, int) or isinstance(schema, bool):
        return 'schemaVersion must be an integer'
    if schema > settings.SCHEMA_VERSION:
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

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
