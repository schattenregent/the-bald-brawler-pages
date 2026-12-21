#!/usr/bin/env python3
"""Prüft das eingefrorene externe Bundle vollständig, bevor es veröffentlicht wird."""
import argparse
import hashlib
import json
from pathlib import Path
import re

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('root', nargs='?', type=Path, default=Path('.'))
parser.add_argument('--native-manifest', type=Path)
args = parser.parse_args()
root = args.root.resolve()
static = json.loads((root / 'static-assets.json').read_text())
assert static['mode'] == 'external-static-same-origin', 'falscher Hostingmodus'
html = (root / 'index.html').read_text()
assert '/manus-storage/' not in html and '/api/game-assets/' not in html, 'externer Loader enthält Manus-Routen'
assert 'release-asset-routing:start' not in html, 'Manus-only Routinghelper verblieben'
assert 'startGame' in html, 'Godot-Start fehlt'
native = json.loads(args.native_manifest.read_text()) if args.native_manifest else None
rows = []
for kind in ('wasm', 'pck'):
    items = [(name, item) for name, item in static['files'].items() if re.fullmatch(rf'game-[0-9a-f]{{12}}\.{kind}', name)]
    assert len(items) == 1, f'{kind}: nicht genau ein aktives Asset'
    name, item = items[0]
    assert re.fullmatch(r'sha256:[a-f0-9]{64}', item['sha256']), f'{kind}: ungültiger Hash'
    assert name == f'game-{item["sha256"][7:19]}.{kind}', f'{kind}: Dateiname/Hash falsch'
    assert name in html, f'{kind}: Loaderbindung fehlt'
    for filename in (name, f'index.{kind}'):
        path = root / filename
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        assert f'sha256:{digest}' == item['sha256'], f'{filename}: Hash falsch'
        assert path.stat().st_size == item['bytes'], f'{filename}: Größe falsch'
    if native:
        assert item['sha256'] == native['artifacts'][kind]['sha256'], f'{kind}: Abweichung vom nativen Build'
    rows.append({'file': name, 'sha256': item['sha256'], 'bytes': item['bytes']})
print(json.dumps({'ok': True, 'fullHashChecks': rows}, indent=2))
