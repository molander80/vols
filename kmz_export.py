"""Разбор и экспорт KMZ/KML."""
from __future__ import annotations

import io
import math
import os
import re
import shutil
import types
import zipfile
import xml.etree.ElementTree as ET

import simplekml

import settings
from validators import *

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

def parse_route_file(path: str, ext: str):
    if ext == '.kmz':
        try:
            with zipfile.ZipFile(path) as z:
                infos = z.infolist()
                if len(infos) > settings.KMZ_MAX_ENTRIES:
                    print(f'kmz: {os.path.basename(path)}: '
                          f'{len(infos)} записей, лимит {settings.KMZ_MAX_ENTRIES}')
                    return []

                total = 0
                for info in infos:
                    name = info.filename
                    if not name.lower().endswith('.kml'):
                        continue
                    if info.file_size > settings.KMZ_MAX_KML_BYTES:
                        print(f'kmz: {name}: распакованный размер '
                              f'{info.file_size} больше лимита {settings.KMZ_MAX_KML_BYTES}')
                        return []
                    total += info.file_size
                    if total > settings.KMZ_MAX_TOTAL_BYTES:
                        print(f'kmz: суммарный размер KML больше лимита '
                              f'{settings.KMZ_MAX_TOTAL_BYTES}')
                        return []
                    # read на один байт больше лимита: если размер в заголовке
                    # архива подделан, фактическая распаковка всё равно упрётся
                    # в лимит.
                    with z.open(info) as member:
                        data = member.read(settings.KMZ_MAX_KML_BYTES + 1)
                    if len(data) > settings.KMZ_MAX_KML_BYTES:
                        print(f'kmz: {name}: распаковка превысила лимит '
                              f'{settings.KMZ_MAX_KML_BYTES}')
                        return []
                    return _parse_kml_bytes(data)
        except (zipfile.BadZipFile, OSError, RuntimeError) as e:
            print('kmz: не удалось прочитать архив:', e)
            return []
        return []

    try:
        with open(path, 'rb') as f:
            data = f.read(settings.KMZ_MAX_KML_BYTES + 1)
    except OSError as e:
        print('kml: не удалось прочитать файл:', e)
        return []
    if len(data) > settings.KMZ_MAX_KML_BYTES:
        print(f'kml: {os.path.basename(path)}: размер больше лимита '
              f'{settings.KMZ_MAX_KML_BYTES}')
        return []
    return _parse_kml_bytes(data)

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

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
