"""HTTP-blueprint state."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file
import copy
import io
import json
import os
import shutil

from services import *
import settings
from blueprints.common import _json_upload_payload, _replace_state_file

bp = Blueprint('state', __name__)



@bp.route('/trash', methods=['GET'])
def trash_list_route() -> Any:
    items = _routes.trash_list()
    return jsonify({'items': items, 'count': len(items)})

@bp.route('/trash/restore', methods=['POST'])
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

@bp.route('/trash', methods=['DELETE'])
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

@bp.route('/state/export', methods=['GET'])
def state_export() -> Any:
    if not os.path.exists(settings.STATE_FILE):
        return jsonify({'routes': [], 'customFolders': [], 'next_id': 1})
    return send_file(settings.STATE_FILE, mimetype='application/json',
                     as_attachment=True, download_name='state.json')

@bp.route('/state/import', methods=['POST'])
def state_import() -> Any:
    payload, error = _json_upload_payload()
    if error:
        return error

    problem = _validate_routes_state(payload)
    if problem:
        return jsonify({'error': problem}), 400

    # страховка: перед импортом сохраняем текущее состояние отдельной копией
    _state_backup('import')
    error = _replace_state_file(settings.STATE_FILE, payload, _routes.saver.cancel, _routes.load)
    if error:
        return error

    return jsonify({
        'ok': True,
        'routes': len(_routes.all()),
        'folders': len(_routes.folders_list()),
    })
