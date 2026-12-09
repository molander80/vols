"""HTTP-blueprint kmz."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file, Response
import io
import json
import os
import re
import shutil
import zipfile

import simplekml

from services import *
import settings

bp = Blueprint('kmz', __name__)

@bp.route('/upload', methods=['POST'])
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
        tmp = os.path.join(settings.UPLOAD_DIR, f'{_routes.new_id()}_{safe}')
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

@bp.route('/routes')
def routes_list() -> Any:
    return jsonify(_routes.all())

@bp.route('/routes', methods=['POST'])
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

@bp.route('/route/<int:rid>', methods=['PATCH'])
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

@bp.route('/routes/bulk', methods=['PATCH'])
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

@bp.route('/routes/rename', methods=['POST'])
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

@bp.route('/routes/bulk', methods=['DELETE'])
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

@bp.route('/route/<int:rid>', methods=['DELETE'])
def delete_route(rid) -> Any:
    if _routes.trash_route(rid) is not None:
        _routes.touch()
    return jsonify({'ok': True})

@bp.route('/merge', methods=['POST'])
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

@bp.route('/export', methods=['POST'])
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

@bp.route('/export_tree', methods=['POST'])
def export_tree() -> Any:
    data = request.get_json(silent=True) or {}
    only_visible = bool(data.get('only_visible'))

    tree_root = os.path.join(settings.UPLOAD_DIR, 'tree')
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

@bp.route('/folders', methods=['GET'])
def folders_get() -> Any:
    return jsonify(_routes.folders_list())

@bp.route('/folders', methods=['POST'])
def folders_add() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty'}), 400
    _routes.folder_add(path)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.folders_list()})

@bp.route('/folders', methods=['DELETE'])
def folders_delete() -> Any:
    data = request.get_json() or {}
    path = (data.get('path') or '').strip().strip('/')
    if not path:
        return jsonify({'error': 'empty'}), 400
    _routes.folder_delete(path)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.folders_list()})

@bp.route('/folders/rename', methods=['POST'])
def folders_rename() -> Any:
    data = request.get_json() or {}
    old = (data.get('old') or '').strip().strip('/')
    new = (data.get('new') or '').strip().strip('/')
    if not old or not new:
        return jsonify({'error': 'empty'}), 400
    _routes.folder_rename(old, new)
    _routes.touch()
    return jsonify({'ok': True, 'folders': _routes.folders_list()})

@bp.route('/folders/move', methods=['POST'])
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
