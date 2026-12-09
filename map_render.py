"""Подложка MBTiles/OSM и PDF-фрагмент карты."""
from __future__ import annotations

import io
import math
import os
import re
import sqlite3
import threading
import types
import urllib.request
from datetime import datetime

import settings
from validators import *
from kmz_export import *
from gpon_status import *
from reports import _pdf_fonts, _route_length_m, _sort_onus_for_report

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
        names = sorted(os.listdir(settings.MAPS_DIR))
    except OSError:
        return items
    for fn in names:
        path = os.path.join(settings.MAPS_DIR, fn)
        if os.path.isfile(path) and fn.lower().endswith('.mbtiles'):
            info = _mbtiles_info(path)
            if info:
                items.append(info)
    return items

def _map_file(name):
    safe = _safe_map_filename(name)
    if not safe:
        return None
    path = os.path.join(settings.MAPS_DIR, safe)
    return path if os.path.isfile(path) else None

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

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
