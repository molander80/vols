"""HTTP-blueprint gpon."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file
import copy
import io
import json
import os

from services import *
import settings
from blueprints.common import _json_upload_payload, _replace_state_file

bp = Blueprint('gpon', __name__)

@bp.route('/gpon/geo', methods=['POST'])
def gpon_geo_save() -> Any:
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get('geo'), dict):
        return jsonify({'error': 'geo must be dict'}), 400

    _gpon.set_geo(data['geo'], files=data.get('geoFiles'))
    _gpon.touch()
    return jsonify({'ok': True, 'geo': len(_gpon.geo)})

@bp.route('/gpon/onus', methods=['POST'])
def gpon_onus_save() -> Any:
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get('onus'), list):
        return jsonify({'error': 'onus must be list'}), 400

    _gpon.set_onus(data['onus'], vg_file=data.get('vgFile'))
    _gpon.touch()
    return jsonify({'ok': True, 'onus': len(_gpon.onus)})

@bp.route('/gpon/geo/point', methods=['POST'])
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

@bp.route('/gpon/state', methods=['GET'])
def gpon_state_get() -> Any:
    return jsonify(_gpon.snapshot())

@bp.route('/gpon/state', methods=['POST'])
def gpon_state_post() -> Any:
    data = request.get_json(silent=True) or {}
    if isinstance(data.get('geo'), dict):
        _gpon.set_geo(data['geo'], files=data.get('geoFiles'))
    if isinstance(data.get('onus'), list):
        _gpon.set_onus(data['onus'], vg_file=data.get('vgFile'))
    _gpon.touch()
    return jsonify({'ok': True, 'geo': len(_gpon.geo), 'onus': len(_gpon.onus)})

@bp.route('/gpon/state', methods=['DELETE'])
def gpon_state_delete() -> Any:
    _gpon.reset()
    _gpon.touch()
    return jsonify({'ok': True})

@bp.route('/gpon/state/export', methods=['GET'])
def gpon_state_export() -> Any:
    if not os.path.exists(settings.GPON_FILE):
        return jsonify({'geo': {}, 'onus': [], 'geoFiles': [], 'vgFile': None})
    return send_file(settings.GPON_FILE, mimetype='application/json',
                     as_attachment=True, download_name='gpon_state.json')

@bp.route('/gpon/state/import', methods=['POST'])
def gpon_state_import() -> Any:
    payload, error = _json_upload_payload()
    if error:
        return error

    problem = _validate_gpon_state(payload)
    if problem:
        return jsonify({'error': problem}), 400

    error = _replace_state_file(settings.GPON_FILE, payload, _gpon.saver.cancel, _gpon.load)
    if error:
        return error

    return jsonify({
        'ok': True,
        'geo': len(_gpon.geo),
        'onus': len(_gpon.onus),
        'geoFiles': _gpon.geo_files,
        'vgFile': _gpon.vg_file,
    })
