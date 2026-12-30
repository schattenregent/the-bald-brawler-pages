#!/usr/bin/env python3
"""Vollständige Hash-/MIME-Prüfung des verwendeten Releasewegs.

Standard: Manus Same-Origin-Proxy. --delivery pages prüft Pages unabhängig von
Manus/CDN. --delivery cdn ist eine getrennte Diagnose; nur dort ist
--check-wasm-range zulässig. Browser-Spielstart bleibt eine eigene Pflichtprüfung.
--delivery pilot prüft PCK direkt aus Storage und WASM über den Proxy.
Signierte Weiterleitungs-URLs werden nicht ausgegeben oder dauerhaft gespeichert.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urljoin, urlsplit


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def download(url, directory, label, origin, encoding=None, request_range=False):
    body, headers = directory / f'{label}.body', directory / f'{label}.headers'
    command = [
        'curl', '--fail', '--silent', '--show-error', '--location', '--compressed',
        '--connect-timeout', '15', '--max-time', '240', '--max-redirs', '5',
        '--retry', '0', '--header', f'Origin: {origin}', '--output', str(body),
        '--dump-header', str(headers), '--write-out', '%{json}',
    ]
    if encoding:
        command += ['--header', f'Accept-Encoding: {encoding}']
    if request_range:
        command += ['--header', 'Range: bytes=0-1023']
    result = subprocess.run(command + [url], capture_output=True, text=True, timeout=260)
    require(result.returncode == 0, f'{label}: curl exit {result.returncode}')
    blocks = []
    for block in re.split(r'\r?\n\r?\n', headers.read_text()):
        lines = block.splitlines()
        if not lines or not lines[0].startswith('HTTP/'):
            continue
        entry = {'status': int(lines[0].split()[1])}
        for line in lines[1:]:
            if ':' in line:
                key, value = line.split(':', 1)
                entry[key.lower()] = value.strip()
        blocks.append(entry)
    require(blocks and blocks[-1]['status'] == 200, f'{label}: expected final full HTTP 200')
    return body, blocks, json.loads(result.stdout)


def verify_body(body, expected, label):
    require(re.fullmatch(r'sha256:[a-f0-9]{64}', expected or ''), f'{label}: malformed hash')
    with body.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    require(f'sha256:{actual}' == expected, f'{label}: decoded SHA-256 mismatch')
    return body.stat().st_size


def asset_headers(blocks, kind, delivery):
    final = blocks[-1]
    require('content-range' not in final, f'{kind}: full response contains Content-Range')
    expected_type = 'application/wasm' if kind == 'wasm' else 'application/octet-stream'
    require(final.get('content-type', '').split(';')[0].strip() == expected_type, f'{kind}: wrong MIME type')
    encoding = final.get('content-encoding', 'identity').lower()
    if delivery != 'pages':
        cache = final.get('cache-control', '').lower()
        require(re.search(r'\bmax-age=[1-9][0-9]*\b', cache) and 'no-store' not in cache and 'private' not in cache,
                f'{kind}: immutable asset lacks usable public caching')
    if delivery == 'proxy':
        require(len(blocks) == 1, f'{kind}: same-origin proxy must not redirect to CDN')
        # No CORS requirement for a same-origin browser request. An encoded
        # representation must vary on Accept-Encoding; identity is also valid.
        if encoding != 'identity':
            require('accept-encoding' in final.get('vary', '').lower(), f'{kind}: encoded proxy response lacks Vary')
    if delivery in ('cdn', 'storage'):
        require(final.get('access-control-allow-origin') == '*', f'{kind}: final CDN CORS missing')
        for block in blocks[:-1]:
            if 300 <= block['status'] < 400:
                require(block.get('access-control-allow-origin') == '*', f'{kind}: redirect CORS missing')
        if delivery == 'cdn' and kind == 'wasm':
            require(encoding == 'br', 'wasm: expected Brotli CDN delivery')
            require('accept-encoding' in final.get('vary', '').lower(), 'wasm: missing CDN Vary: Accept-Encoding')
    return final, encoding


def result_for(body, blocks, metrics, kind, sha, delivery, label, request_range=False):
    final, encoding = asset_headers(blocks, kind, delivery)
    size = verify_body(body, sha, label)
    wire = int(metrics['size_download'])
    if 'content-length' in final:
        require(int(final['content-length']) == wire, f'{label}: encoded Content-Length mismatch')
    if delivery == 'cdn' and kind == 'wasm':
        require(wire < size, 'wasm: Brotli did not reduce transfer bytes')
    return {'host': f'manus-{delivery}' if delivery != 'pages' else 'pages', 'kind': kind,
            'status': 200, 'encoding': encoding, 'rangeRequested': request_range,
            'decodedBytes': size, 'transferBytes': wire, 'sha256': sha,
            'ttfbSeconds': metrics['time_starttransfer'], 'totalSeconds': metrics['time_total']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delivery', choices=['proxy', 'pages', 'cdn', 'pilot'], default='proxy')
    parser.add_argument('--manus-url', default='https://baldbrawlpub-zduaykdy.manus.game')
    parser.add_argument('--manifest', type=Path, help='Erwartetes eingefrorenes Manifest; Live-Manifest wird immer verglichen')
    parser.add_argument('--pages-url', help='Pages unabhängig prüfen oder gleiche native Hashwerte vergleichen')
    parser.add_argument('--check-wasm-range', action='store_true', help='Optionale CDN-Diagnose: Range muss vollständige WASM liefern')
    args = parser.parse_args()
    require(not args.check_wasm_range or args.delivery == 'cdn', '--check-wasm-range is optional CDN-only diagnostics')
    require(args.delivery != 'pages' or args.pages_url, '--delivery pages requires --pages-url')
    base = args.manus_url.rstrip('/') + '/'
    origin_parts = urlsplit(base)
    require(origin_parts.scheme == 'https' and origin_parts.netloc, 'Manus origin must be HTTPS')
    origin = f'{origin_parts.scheme}://{origin_parts.netloc}'
    manifest = json.loads(args.manifest.read_text()) if args.manifest else None
    results = []
    manifest_checks = []
    with tempfile.TemporaryDirectory(prefix='game-delivery-') as temporary:
        directory = Path(temporary)
        targets = []
        if args.delivery != 'pages':
            targets.append(('Manus', base))
        if args.pages_url:
            targets.append(('Pages', args.pages_url.rstrip('/') + '/'))
        for label, root in targets:
            parts = urlsplit(root)
            require(parts.scheme == 'https' and parts.netloc, f'{label} origin must be HTTPS')
            target_origin = f'{parts.scheme}://{parts.netloc}'
            print(f'Checking live {label} release manifest...', flush=True)
            body, _, metrics = download(urljoin(root, 'game-release.json'), directory,
                                        f'{label.lower()}-live-release', target_origin)
            live = json.loads(body.read_text())
            require(live.get('schema') == 'manus.game.release/v1', f'{label}: unsupported release manifest')
            require(re.fullmatch(r'sha256:[a-f0-9]{64}', live['build']['snapshotId']),
                    f'{label}: malformed release snapshot')
            if manifest is None:
                manifest = live
            else:
                require(live['build']['snapshotId'] == manifest['build']['snapshotId'],
                        f'{label}: live release differs from expected snapshot')
                require(live['artifacts'] == manifest['artifacts'],
                        f'{label}: live artifact paths/hashes differ')
            manifest_checks.append({'host': label.lower(), 'kind': 'game-release.json', 'status': 200,
                                    'snapshotId': live['build']['snapshotId'],
                                    'ttfbSeconds': metrics['time_starttransfer'],
                                    'totalSeconds': metrics['time_total']})
        if args.delivery != 'pages':
            cases = [('wasm', False), ('pck', False)]
            if args.check_wasm_range:
                cases.append(('wasm', True))
            for kind, request_range in cases:
                artifact = manifest['artifacts'][kind]
                sha = artifact.get('sha256', '')
                require(re.fullmatch(r'sha256:[a-f0-9]{64}', sha), f'{kind}: malformed hash')
                expected_path = f'/manus-storage/public/game/sha256/{sha[7:]}.{kind}'
                require(artifact.get('path') == expected_path, f'{kind}: path/hash mismatch')
                delivery = ('storage' if kind == 'pck' else 'proxy') if args.delivery == 'pilot' else args.delivery
                path = f'/api/game-assets/{kind}?sha256={sha[7:]}' if delivery == 'proxy' else expected_path
                label = f'{kind}-range' if request_range else kind
                print(f'Checking full {delivery} {label}...', flush=True)
                body, blocks, metrics = download(urljoin(base, path), directory, label, origin,
                                                 'br' if kind == 'wasm' else 'identity', request_range)
                results.append(result_for(body, blocks, metrics, kind, sha, delivery, label, request_range))
        if args.pages_url:
            pages = args.pages_url.rstrip('/') + '/'
            pages_parts = urlsplit(pages)
            require(pages_parts.scheme == 'https' and pages_parts.netloc, 'Pages origin must be HTTPS')
            pages_origin = f'{pages_parts.scheme}://{pages_parts.netloc}'
            body, _, _ = download(urljoin(pages, 'static-assets.json'), directory, 'pages-manifest', pages_origin)
            static = json.loads(body.read_text())
            require(static.get('schema') == 1, 'Pages static manifest schema changed')
            require(static.get('mode') == 'external-static-same-origin', 'Pages hosting mode changed')
            expected_version = '-'.join(manifest['artifacts'][kind]['sha256'][7:19] for kind in ('wasm', 'pck'))
            require(static.get('version') == expected_version, 'Pages static manifest release version mismatch')
            for kind in ('wasm', 'pck'):
                items = [(name, item) for name, item in static['files'].items()
                         if re.fullmatch(rf'game-[0-9a-f]{{12}}\.{kind}', name)]
                require(len(items) == 1, f'Pages {kind}: expected exactly one active immutable asset')
                name, item = items[0]
                sha = item.get('sha256', '')
                require(re.fullmatch(r'sha256:[a-f0-9]{64}', sha), f'Pages {kind}: malformed hash')
                require(name == f'game-{sha[7:19]}.{kind}', f'Pages {kind}: filename/hash mismatch')
                if manifest:
                    require(sha == manifest['artifacts'][kind]['sha256'], f'Pages {kind}: native release mismatch')
                print(f'Checking full Pages {kind}...', flush=True)
                body, blocks, metrics = download(urljoin(pages, name), directory, f'pages-{kind}', pages_origin)
                result = result_for(body, blocks, metrics, kind, sha, 'pages', f'Pages {kind}')
                require(result['decodedBytes'] == item['bytes'], f'Pages {kind}: decoded size mismatch')
                results.append(result)
    print(json.dumps({'ok': True, 'delivery': args.delivery, 'checks': results,
                      'manifestChecks': manifest_checks, 'expectedManifestProvided': args.manifest is not None,
                      'browserGate': 'separate-required', 'cdnRangeGate': 'optional-diagnostics-only'}, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as error:
        print(f'RELEASE_DELIVERY=FAIL: {error}', file=sys.stderr)
        sys.exit(1)
