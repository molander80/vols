"""Общие HTTP-помощники blueprints."""

from __future__ import annotations

import io
import json
import os
import shutil

from flask import jsonify, request

from services import _atomic_write_json

def _replace_state_file(path: str, payload: dict, cancel_pending, reload_fn):
    """
    Заменяет файл состояния с бэкапом и откатом.

    Возвращает None при успехе или ответ (jsonify, код) при ошибке, чтобы
    на диске не остался нечитаемый файл.
    """
    backup = None
    if os.path.exists(path):
        backup = path + '.bak'
        try:
            shutil.copy2(path, backup)
        except OSError as e:
            print('import: backup failed:', e)
            backup = None

    # отложенная запись старого состояния не должна перетереть импорт
    cancel_pending()
    _atomic_write_json(path, payload)

    try:
        reload_fn()
    except Exception as e:
        print('import: reload failed:', e)
        if backup:
            try:
                os.replace(backup, path)
            except OSError as e2:
                print('import: rollback failed:', e2)
        try:
            reload_fn()
        except Exception:
            pass
        return jsonify({'error': f'import failed: {e}'}), 500
    return None

def _json_upload_payload(field: str = 'file'):
    """Читает JSON из multipart-загрузки. Возвращает (payload, ready_response)."""
    f = request.files.get(field)
    if not f:
        return None, (jsonify({'error': 'no file'}), 400)
    try:
        payload = json.loads(f.read().decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, (jsonify({'error': f'bad json: {e}'}), 400)
    if not isinstance(payload, dict):
        return None, (jsonify({'error': 'json must be an object'}), 400)
    return payload, None
