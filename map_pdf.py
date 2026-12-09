"""Сборка PDF-фрагмента карты."""
from __future__ import annotations

from datetime import datetime
import io
import types
from xml.sax.saxutils import escape as xml_escape

from map_tiles import _kml_hex, _render_map_image
from reports import _pdf_fonts, _route_length_m, _sort_onus_for_report
from kmz_export import _route_kml_color
from gpon_status import REPORT_STATUS_LABELS, _gpon_status_key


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
