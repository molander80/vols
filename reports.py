"""Excel- и PDF-отчёты."""
from __future__ import annotations

import io
import math
import os
import re
import types
from datetime import datetime

import settings
from routes_store import _routes
from gpon_store import _gpon
from validators import *
from gpon_status import *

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
        ('Версия приложения', settings.APP_VERSION),
        ('Схема данных', settings.SCHEMA_VERSION),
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
            f'Сформирован {generated} · версия {settings.APP_VERSION} · '
            f'схема данных {settings.SCHEMA_VERSION}', subtitle),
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

__all__ = [name for name, value in globals().items()
           if not name.startswith('__') and not isinstance(value, types.ModuleType)]
