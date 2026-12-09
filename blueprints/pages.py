"""HTTP-blueprint pages."""

from __future__ import annotations

import sys

from flask import Blueprint, jsonify, render_template
from services import *

bp = Blueprint('pages', __name__)

@bp.route('/')
def index() -> Any:
    return render_template('index.html')

@bp.route('/version')
def version_route() -> Any:
    return jsonify({
        'name': 'VOLS — KMZ + GPON Viewer',
        'version': APP_VERSION,
        'schema': SCHEMA_VERSION,
        'python': sys.version.split()[0],
        'frozen': bool(getattr(sys, 'frozen', False)),
    })
