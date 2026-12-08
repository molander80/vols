"""Проверки запуска сервера: занятость порта, поиск свободного, метка X-Vols.

Запуск из корня проекта:
    python tests/test_port.py
"""

import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server  # noqa: E402

failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


print('1) занятость порта')
free = free_port()
check('свободный порт не занят', not server._port_is_busy('127.0.0.1', free))

busy_port = free_port()
listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
listener.bind(('127.0.0.1', busy_port))
listener.listen(1)
check('занятый порт определяется', server._port_is_busy('127.0.0.1', busy_port))
check('чужой порт свободен по-прежнему', not server._port_is_busy('127.0.0.1', free))
listener.close()

print('2) поиск свободного порта')
occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
occupied.bind(('127.0.0.1', 0))
occupied.listen(1)
occupied_port = occupied.getsockname()[1]
found = server._find_free_port('127.0.0.1', start=occupied_port, end=occupied_port)
check('обход занятого порта', found is not None and found != occupied_port, found)
check('найденный порт свободен', found is not None and not server._port_is_busy('127.0.0.1', found))
occupied.close()

print('3) определение «нашего» сервера')


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'<html><title>KMZ + GPON Viewer</title></html>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('X-Vols', '1')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


httpd = HTTPServer(('127.0.0.1', 0), Handler)
http_port = httpd.server_address[1]
threading.Thread(target=httpd.serve_forever, daemon=True).start()
check('метка X-Vols распознаётся', server._looks_like_vols(http_port))
httpd.shutdown()
httpd.server_close()
check('после остановки сервера метки нет', not server._looks_like_vols(http_port, timeout=0.5))

print('4) заголовок X-Vols у приложения')
client = server.app.test_client()
resp = client.get('/')
check('GET / отдаёт X-Vols', resp.headers.get('X-Vols') == '1', resp.headers.get('X-Vols'))

print('5) сценарии запуска')
from unittest import mock  # noqa: E402


def run_start(answer='n', looks_ours=False, busy=True):
    calls = []
    holder = None
    if busy:
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.bind(('127.0.0.1', 5000))
        holder.listen(1)
    try:
        with mock.patch.object(server, '_looks_like_vols', return_value=looks_ours), \
             mock.patch.object(server, '_console_ask', return_value=answer), \
             mock.patch.object(server, '_console_pause'), \
             mock.patch.object(server, '_serve_app',
                               side_effect=lambda host, port, debug: calls.append({
                                   'host': host, 'port': port, 'debug': debug,
                               })):
            server._start_server(False)
    finally:
        if holder:
            holder.close()
    return calls


if server._port_is_busy('127.0.0.1', 5000):
    print('  SKIP  порт 5000 занят посторонним процессом — сценарии пропущены')
else:
    calls = run_start(answer='n', busy=True)
    check('при отказе сервер не стартует', calls == [], calls)

    calls = run_start(answer='y', busy=True)
    check('при согласии стартует', len(calls) == 1, calls)
    check('выбран не 5000', calls and calls[0]['port'] != 5000, calls[0]['port'] if calls else None)
    check('порт свободен',
          calls and not server._port_is_busy('127.0.0.1', calls[0]['port']))

    calls = run_start(looks_ours=True, busy=True)
    check('свой экземпляр: второй не стартует', calls == [], calls)

print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
