"""Проверки защиты KMZ от zip-bomb: лимиты распаковки и числа записей.

Запуск из корня проекта:
    python tests/test_kmz_limits.py
"""

import atexit
import os
import shutil
import sys
import tempfile
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app as server
import settings
import kmz_export
import services  # noqa: E402

TMP = tempfile.mkdtemp(prefix='vols-kmz-')
atexit.register(shutil.rmtree, TMP, True)

failures = []


def check(name, cond, detail=''):
    print(('  OK  ' if cond else ' FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        failures.append(name)


KML = '''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
<Placemark><name>R1</name><LineString>
<coordinates>38.10,45.30,0 38.20,45.40,0</coordinates>
</LineString></Placemark>
</Document></kml>'''


def make_kmz(name, kml_text=KML, entries=1):
    path = os.path.join(TMP, name)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('doc.kml', kml_text)
        for i in range(entries - 1):
            z.writestr(f'extra_{i}.txt', 'x')
    return path


class limits:
    def __init__(self, kml=None, total=None, entries=None):
        self.values = {}
        if kml is not None:
            self.values['KMZ_MAX_KML_BYTES'] = kml
        if total is not None:
            self.values['KMZ_MAX_TOTAL_BYTES'] = total
        if entries is not None:
            self.values['KMZ_MAX_ENTRIES'] = entries

    def __enter__(self):
        self.saved = {k: getattr(settings, k) for k in self.values}
        for k, v in self.values.items():
            setattr(settings, k, v)

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(settings, k, v)


print('1) обычный KMZ')
ok = server.parse_route_file(make_kmz('ok.kmz'), '.kmz')
check('маршрут прочитан', len(ok) == 1, len(ok))
check('есть точки', bool(ok and ok[0][1] and len(ok[0][1]) == 2), ok[0] if ok else None)

print('2) распакованный KML больше лимита')
big = KML + ' ' * 5000
with limits(kml=1024):
    result = server.parse_route_file(make_kmz('big.kmz', big), '.kmz')
check('отклонён', result == [], result)

print('3) суммарный размер KML больше лимита')
with limits(kml=100_000, total=500):
    result = server.parse_route_file(make_kmz('total.kmz', big), '.kmz')
check('отклонён по суммарному лимиту', result == [], result)

print('4) слишком много записей в архиве')
with limits(entries=10):
    result = server.parse_route_file(make_kmz('many.kmz', KML, entries=50), '.kmz')
check('отклонён по числу записей', result == [], result)

print('5) обычный .kml больше лимита')
plain = os.path.join(TMP, 'big.kml')
with open(plain, 'w', encoding='utf-8') as f:
    f.write(big)
with limits(kml=1024):
    result = server.parse_route_file(plain, '.kml')
check('отклонён', result == [], result)

print('6) битый архив')
bad = os.path.join(TMP, 'bad.kmz')
with open(bad, 'wb') as f:
    f.write(b'not a zip at all')
check('не падает', server.parse_route_file(bad, '.kmz') == [])

print('7) лимиты возвращаются на место')
check('KMZ_MAX_KML_BYTES восстановлен',
      settings.KMZ_MAX_KML_BYTES == 256 * 1024 * 1024, settings.KMZ_MAX_KML_BYTES)
check('KMZ_MAX_ENTRIES восстановлен', settings.KMZ_MAX_ENTRIES == 10_000)

print()
if failures:
    print('FAILED:', len(failures))
    for name in failures:
        print(' -', name)
    sys.exit(1)
print('ALL CHECKS PASSED')
