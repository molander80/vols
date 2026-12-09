"""HTTP-blueprint closures."""

from __future__ import annotations

from flask import Blueprint, jsonify, request
import json
import os
import time

from services import *

bp = Blueprint('closures', __name__)

@bp.route('/closures', methods=['GET'])
def closures_list_route() -> Any:
    return jsonify(_routes.closures_list())

@bp.route('/closures', methods=['POST'])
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

@bp.route('/closures/<int:cid>', methods=['PATCH'])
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

@bp.route('/closures/<int:cid>', methods=['DELETE'])
def closure_delete(cid) -> Any:
    if _routes.trash_closure(cid) is not None:
        _routes.touch()
    return jsonify({'ok': True})

@bp.route('/closures/move', methods=['POST'])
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

@bp.route('/closures/delete', methods=['POST'])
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

@bp.route('/closures/rename', methods=['POST'])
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

@bp.route('/closures/folders', methods=['GET'])
def closure_folders_list_route() -> Any:
    return jsonify(_routes.closure_folders_list())

@bp.route('/closures/folders', methods=['POST'])
def closure_folder_create() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty path'}), 400
    _routes.closure_folder_add(path)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.closure_folders_list()})

@bp.route('/closures/folders', methods=['DELETE'])
def closure_folder_remove() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty path'}), 400
    moved = _routes.closure_folder_delete(path)
    _routes.touch()
    return jsonify({'ok': True, 'moved': moved, 'folders': _routes.closure_folders_list()})

@bp.route('/closures/folders/rename', methods=['POST'])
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
