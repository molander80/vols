"""HTTP-blueprint reports."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file
import io
import json
import math
import os

from services import *

bp = Blueprint('reports', __name__)

@bp.route('/reports/report.xlsx')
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

@bp.route('/reports/summary.pdf')
def reports_pdf() -> Any:
    buf = _build_pdf_report()
    resp = send_file(
        buf, mimetype='application/pdf', as_attachment=True,
        download_name=_report_filename('pdf'),
    )
    resp.headers['Cache-Control'] = 'no-store'
    return resp

@bp.route('/reports/map.pdf', methods=['POST'])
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
