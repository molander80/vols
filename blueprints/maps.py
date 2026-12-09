"""HTTP-blueprint maps."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file, Response
import io
import os
import shutil
import sqlite3
import zipfile

from services import *
import settings

bp = Blueprint('maps', __name__)

@bp.route('/maps', methods=['GET'])
def maps_list_route() -> Any:
    return jsonify(_maps_list())

@bp.route('/maps', methods=['POST'])
def maps_upload_route() -> Any:
    upload = request.files.get('file')
    if upload is None or not upload.filename:
        return jsonify({'error': 'file is required'}), 400
    name = _safe_map_filename(upload.filename)
    if not name:
        return jsonify({'error': 'only .mbtiles files are supported'}), 400

    dest = os.path.join(settings.MAPS_DIR, name)
    tmp = dest + '.part'
    upload.save(tmp)
    try:
        if _mbtiles_info(tmp) is None:
            return jsonify({'error': 'not a valid MBTiles file'}), 400
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return jsonify(_mbtiles_info(dest)), 201

@bp.route('/maps/<name>', methods=['DELETE'])
def maps_delete_route(name) -> Any:
    path = _map_file(name)
    if not path:
        return jsonify({'error': 'not found'}), 404
    try:
        os.remove(path)
    except OSError as exc:
        return jsonify({'error': str(exc)}), 500
    return jsonify({'ok': True})

@bp.route('/maps/<name>/tile/<int:z>/<int:x>/<int:y>')
def maps_tile_route(name, z, x, y) -> Any:
    path = _map_file(name)
    if not path or z < 0 or x < 0 or y < 0:
        return ('', 404)
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=3)
    except sqlite3.Error:
        return ('', 500)
    try:
        row = conn.execute(
            'SELECT tile_data FROM tiles '
            'WHERE zoom_level=? AND tile_column=? AND tile_row=?',
            (z, x, y),
        ).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        conn.close()

    if not row:
        return ('', 204)
    data = row[0]
    if isinstance(data, memoryview):
        data = data.tobytes()
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        mime = 'image/png'
    elif data[:2] == b'\xff\xd8':
        mime = 'image/jpeg'
    elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        mime = 'application/octet-stream'
    return Response(data, mimetype=mime,
                    headers={'Cache-Control': 'public, max-age=86400'})
