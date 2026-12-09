"""VOLS — KMZ + GPON Viewer: точка входа и HTTP-обвязка."""

from __future__ import annotations

import atexit
import glob
import gzip
import re
import shutil
import logging
from logging.handlers import RotatingFileHandler
import os
import socket
import stat
import sys
import time

from flask import Flask, Response, jsonify, request

from services import *
import settings
from services import resource_path

from blueprints.pages import bp as pages_bp
from blueprints.kmz import bp as kmz_bp
from blueprints.closures import bp as closures_bp
from blueprints.state import bp as state_bp
from blueprints.gpon import bp as gpon_bp
from blueprints.maps import bp as maps_bp
from blueprints.reports import bp as reports_bp

os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
os.makedirs(settings.DATA_DIR, exist_ok=True)
os.makedirs(settings.MAPS_DIR, exist_ok=True)

app = Flask(
    __name__,
    template_folder=resource_path('templates'),
    static_folder=resource_path('static'),
)
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024 * 1024
app.json.ensure_ascii = False

@app.before_request
def _reject_cross_site():
    """Отбивает межсайтовые POST/PATCH/DELETE на localhost (CSRF).

    Без этой проверки любая открытая вкладка могла отправить простой запрос
    (text/plain не требует preflight) и, например, удалить GPON-состояние.
    """
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return None

    site = request.headers.get('Sec-Fetch-Site')
    if site and site not in ('same-origin', 'none'):
        return jsonify({'error': 'cross-site request blocked'}), 403

    origin = request.headers.get('Origin')
    if origin:
        host = request.host_url.rstrip('/')
        if origin.rstrip('/') != host:
            return jsonify({'error': 'cross-site request blocked'}), 403

    # тело, отправленное как text/plain или форма, — типичный обход preflight
    if request.content_length and request.mimetype != 'multipart/form-data' and not request.is_json:
        return jsonify({'error': 'content-type must be application/json'}), 415
    return None

@app.after_request
def _gzip_response(resp):
    """Сжимает JSON/HTML-ответы gzip, если клиент это поддерживает.

    Основная экономия — /gpon/state (несколько мегабайт JSON).
    """
    if resp.direct_passthrough:
        return resp
    if 'gzip' not in request.headers.get('Accept-Encoding', '').lower():
        return resp
    ct = resp.content_type or ''
    if not (ct.startswith('application/json') or ct.startswith('text/html')):
        return resp
    body = resp.get_data()
    if len(body) < 512:
        return resp
    resp.set_data(gzip.compress(body))
    resp.headers['Content-Encoding'] = 'gzip'
    resp.headers['Content-Length'] = str(len(resp.get_data()))
    resp.headers['Vary'] = 'Accept-Encoding'
    return resp

@app.after_request
def _security_headers(resp):
    """Базовые защитные заголовки для всех ответов."""
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'DENY')
    resp.headers.setdefault('Referrer-Policy', 'no-referrer')
    # Метка «это наш сервер»: по ней приложение отличает занятый порт
    # собственным экземпляром от порта, занятого посторонней программой.
    resp.headers.setdefault('X-Vols', '1')
    return resp

@app.after_request
def _static_cache_headers(resp):
    """Кэш статики: вендорные библиотеки надолго, код приложения — нет."""
    path = request.path
    if not path.startswith('/static/'):
        return resp
    if path == '/static/app.js' or path.startswith('/static/js/'):
        resp.headers['Cache-Control'] = 'no-cache'
    else:
        resp.headers['Cache-Control'] = 'public, max-age=2592000'
    return resp

for _bp in (pages_bp, kmz_bp, closures_bp, state_bp, gpon_bp, maps_bp, reports_bp):
    app.register_blueprint(_bp)

def _setup_logging():
    """Пишет логи приложения и waitress в data/app.log с ротацией."""
    formatter = logging.Formatter(
        '%(asctime)s %(levelname)s %(name)s: %(message)s')
    try:
        handler = RotatingFileHandler(
            settings.LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding='utf-8')
        handler.setFormatter(formatter)
    except OSError as exc:
        print('log: не удалось открыть файл лога:', exc)
        return

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    app.logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in app.logger.handlers):
        app.logger.addHandler(handler)
    logging.getLogger('waitress').setLevel(logging.INFO)

def _port_is_busy(host: str, port: int) -> bool:
    """Проверяет, можно ли занять порт (без реального запуска сервера)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # SO_REUSEADDR на Windows позволяет «сесть» на уже занятый порт,
        # поэтому для проверки занятости его не ставим.
        try:
            sock.bind((host, port))
        except OSError:
            return True
        return False

def _looks_like_vols(port: int, timeout: float = 1.5) -> bool:
    """Отвечает ли на порту это же приложение (заголовок X-Vols или HTML)."""
    try:
        import urllib.request
        with urllib.request.urlopen(
                f'http://127.0.0.1:{port}/', timeout=timeout) as resp:
            if resp.headers.get('X-Vols') == '1':
                return True
            body = resp.read(4096).decode('utf-8', 'ignore')
            return 'KMZ + GPON' in body
    except Exception:
        return False

def _find_free_port(host: str = '127.0.0.1',
                    start: int = 5001, end: int = 5100):
    """Первый свободный порт в диапазоне; иначе — выданный системой."""
    for port in range(start, end + 1):
        if not _port_is_busy(host, port):
            return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, 0))
            return sock.getsockname()[1]
        except OSError:
            return None

def _console_pause(message: str = 'Нажмите Enter, чтобы закрыть окно...') -> None:
    """Пауза, чтобы окно консоли не исчезло до прочтения сообщения."""
    try:
        input(message)
    except (EOFError, KeyboardInterrupt):
        time.sleep(5)

def _console_ask(prompt: str, default: str = 'n') -> str:
    try:
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    return answer or default

def _serve_app(host: str, port: int, debug: bool) -> None:
    """Запускает HTTP-сервер: waitress в обычном режиме, Flask в отладке."""
    if debug:
        app.run(debug=True, host=host, port=port)
        return
    try:
        from waitress import serve
    except ImportError:
        print('[ВНИМАНИЕ] waitress не установлен — используется dev-сервер.')
        app.run(debug=False, host=host, port=port)
        return
    print('Сервер: waitress')
    serve(app, host=host, port=port, threads=8)

def _start_server(debug: bool) -> None:
    """Запускает Flask на 5000 или предлагает свободный порт."""
    host = '127.0.0.1'
    port = 5000

    if _port_is_busy(host, port):
        if _looks_like_vols(port):
            print()
            print('=' * 64)
            print('Приложение уже запущено.')
            print(f'Откройте в браузере: http://{host}:{port}')
            print('Если старая копия не отвечает — закройте процесс app.exe')
            print('в диспетчере задач и запустите программу снова.')
            print('=' * 64)
            _console_pause()
            return

        print()
        print('=' * 64)
        print(f'Порт {port} занят другой программой.')
        print('Можно запустить на свободном порту, но не запускайте')
        print('одновременно два экземпляра приложения: они делят одни')
        print('и те же файлы данных.')
        print('=' * 64)
        answer = _console_ask('Занять свободный порт? [y/N]: ', 'n')
        if answer not in ('y', 'yes', 'д', 'да', '1'):
            _console_pause('Работа завершена. Нажмите Enter...')
            return
        free = _find_free_port(host)
        if free is None:
            print('Свободный порт не найден. Закройте лишние программы.')
            _console_pause()
            return
        port = free
        print(f'Использую свободный порт {port}.')

    print(f'Откройте в браузере: http://{host}:{port}')
    try:
        _serve_app(host, port, debug)
    except KeyboardInterrupt:
        print('Остановлено.')
    except OSError as exc:
        print()
        print(f'[ОШИБКА] Не удалось запустить сервер: {exc}')
        _console_pause()

_MEI_DIR_RE = re.compile(r'^_MEI[0-9A-Za-z]+$')

def _rmtree_force(path: str):
    """rmtree, который снимает read-only и не падает на занятых файлах."""

    def _on_error(func, target, _exc_info):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    try:
        shutil.rmtree(path, onexc=_on_error)
    except TypeError:  # Python < 3.12
        shutil.rmtree(path, onerror=_on_error)

def _cleanup_stale_mei(roots=None, current=None, min_age_sec: float = 600.0,
                       force: bool = False) -> int:
    """Удаляет старые каталоги распаковки PyInstaller (_MEI*).

    PyInstaller onefile распаковывается в текущую папку; после падений и
    обновлений там остаются каталоги _MEI*. Чистим только в собранной версии,
    только по шаблону имени, не трогая текущий sys._MEIPASS, каталоги моложе
    min_age_sec и занятые запущенным экземпляром (Windows не даст удалить
    загруженные DLL — ошибка игнорируется).
    """
    if not force and not getattr(sys, 'frozen', False):
        return 0

    current = current if current is not None else getattr(sys, '_MEIPASS', None)
    current_real = os.path.normcase(os.path.realpath(current)) if current else None

    if roots is None:
        roots = [settings.BASE_DIR, os.getcwd()]
        if current:
            roots.append(os.path.dirname(os.path.abspath(current)))

    seen = set()
    cutoff = time.time() - min_age_sec
    removed = 0

    for root in roots:
        if not root:
            continue
        real_root = os.path.normcase(os.path.realpath(root))
        if real_root in seen:
            continue
        seen.add(real_root)
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for entry in entries:
            if not _MEI_DIR_RE.match(entry.name):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if entry.stat(follow_symlinks=False).st_mtime > cutoff:
                    continue
            except OSError:
                continue
            path = os.path.abspath(entry.path)
            if current_real and os.path.normcase(os.path.realpath(path)) == current_real:
                continue
            try:
                _rmtree_force(path)
                removed += 1
            except OSError:
                continue

    if removed:
        print(f'cleanup: removed {removed} stale _MEI dir(s)')
    return removed

_routes.load()
_gpon.load()

if __name__ == '__main__':
    _setup_logging()

    # Подчищаем каталоги распаковки от прошлых запусков/падений.
    _cleanup_stale_mei()

    # Снимок состояния на старте: если следующая сессия что-то испортит,
    # будет к чему вернуться (в data/backups хранятся 10 последних копий).
    _state_backup('startup')

    # В сборке PyInstaller отладчик и reloader только вредят: reloader
    # запускает второй процесс с другим _MEIPASS, а Werkzeug-отладчик
    # открывает интерактивное выполнение кода на локальном порту.
    debug = not getattr(sys, 'frozen', False) and os.environ.get('VOLS_DEBUG') == '1'
    _start_server(debug)
