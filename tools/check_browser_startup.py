#!/usr/bin/env python3
"""Echter Godot-Browserstart, danach reale Menü-/Kampf-Eingaben und Screenshots.

Der automatische Gate beweist Engine-Start und abgeschlossene Boot-Downloads.
Die Screenshots müssen zusätzlich auf tatsächliches Menü/Kampf geprüft werden;
Tastendruck allein wird nicht als Beweis eines erreichten Kampfzustands ausgegeben.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import time
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--trace-network', action='store_true', help='Request-IDs, Bytes, Initiatoren und tatsächliche Transferabschlüsse protokollieren')
parser.add_argument('--candidate-html', type=Path, help='Nur das Dokument durch eingefrorenes Kandidaten-HTML ersetzen; alle Assetabrufe bleiben echte Netzwerkanfragen')
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
rows, failures, errors = [], [], []
network_requests, navigations = {}, []
started = time.monotonic()
with sync_playwright() as playwright:
    launch = {'headless': True, 'args': ['--mute-audio']}
    chromium = shutil.which('chromium') or shutil.which('chromium-browser')
    if chromium:
        launch['executable_path'] = chromium
        launch['args'].append('--no-sandbox')
    if urlsplit(args.url).hostname == 'candidate.manus.game':
        launch['args'].append('--host-resolver-rules=MAP candidate.manus.game 127.0.0.1')
        launch['args'].append('--no-proxy-server')
    browser = playwright.chromium.launch(**launch)
    context = browser.new_context(viewport={'width': 1280, 'height': 1100}, service_workers='block')
    page = context.new_page()
    if args.candidate_html:
        document_url = args.url.split('#')[0]
        page.route(document_url, lambda route: route.fulfill(status=200, content_type='text/html', body=args.candidate_html.read_bytes()))
    def critical(url):
        path = urlsplit(url).path
        return path.endswith(('.pck', '.wasm')) or '/api/game-assets/' in path
    if args.trace_network:
        cdp = context.new_cdp_session(page)
        cdp.send('Network.enable')
        def request_sent(event):
            if critical(event['request']['url']) or event['requestId'] in network_requests:
                address = urlsplit(event['request']['url'])
                row = network_requests.setdefault(event['requestId'], {
                    'requestId': event['requestId'], 'initialPath': address.path,
                    'timestamp': event['timestamp'], 'wallTime': event['wallTime'],
                    'receivedBytes': 0, 'encodedReceivedBytes': 0, 'redirects': [],
                })
                row.update(path=address.path, host=address.hostname)
                if event.get('redirectResponse'):
                    redirected = event['redirectResponse']
                    row['redirects'].append({'path': urlsplit(redirected['url']).path, 'status': redirected['status']})
        def network_response(event):
            if event['requestId'] in network_requests:
                res = event['response']
                network_requests[event['requestId']].update(status=res['status'], responseTimestamp=event['timestamp'], headers={
                    key: value for key, value in res['headers'].items()
                    if key.lower() in ['content-length', 'content-type', 'content-encoding', 'cache-control', 'access-control-allow-origin', 'x-game-asset-request']
                })
        def network_data(event):
            if event['requestId'] in network_requests:
                row = network_requests[event['requestId']]
                row['receivedBytes'] += event['dataLength']
                row['encodedReceivedBytes'] += event['encodedDataLength']
        def terminal(event, outcome):
            if event['requestId'] in network_requests:
                network_requests[event['requestId']][outcome] = event
        cdp.on('Network.requestWillBeSent', request_sent)
        cdp.on('Network.responseReceived', network_response)
        cdp.on('Network.dataReceived', network_data)
        cdp.on('Network.loadingFinished', lambda event: terminal(event, 'finished'))
        cdp.on('Network.loadingFailed', lambda event: terminal(event, 'failed'))
        page.on('framenavigated', lambda frame: navigations.append(frame.url) if frame == page.main_frame else None)
    def response(res):
        if critical(res.url):
            rows.append({'path': urlsplit(res.url).path, 'status': res.status,
                         'encoding': res.headers.get('content-encoding', 'identity')})
    page.on('response', response)
    page.on('requestfailed', lambda req: failures.append({'path': urlsplit(req.url).path, 'failure': req.failure}) if critical(req.url) else None)
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(args.url, wait_until='domcontentloaded', timeout=45000)
        page.wait_for_function('''() => {
          const retry = document.getElementById('loading-retry');
          const notice = document.getElementById('loading-notice');
          if (retry && !retry.hidden && notice?.hidden === true) throw new Error('Godot boot failed; inspect the loader error');
          return document.getElementById('loading')?.hidden === true;
        }''', timeout=240000)
        assert len(rows) >= 2 and all(row['status'] == 200 or row['status'] in [301, 302, 303, 307, 308] and row['path'].endswith(('.pck', '.wasm')) for row in rows), f'Boot-Antworten ungültig: {rows}'
        assert not failures, f'Boot-Downloads abgebrochen: {failures}'
        assert not errors, f'Browser-JavaScriptfehler: {errors}'
        if args.trace_network:
            assert len(network_requests) >= 2 and all(row.get('finished') and not row.get('failed') and row.get('status') == 200 for row in network_requests.values()), f'Transferabschlüsse fehlen: {network_requests}'
        page.locator('#canvas').focus()
        page.wait_for_timeout(300)
        page.screenshot(path=str(args.output / '01-opening.png'))
        page.keyboard.press('Escape')
        page.wait_for_timeout(800)
        page.screenshot(path=str(args.output / '02-menu.png'))
        page.keyboard.press('Enter')
        page.wait_for_timeout(900)
        page.screenshot(path=str(args.output / '03-versus.png'))
        page.keyboard.press('Enter')
        page.wait_for_timeout(2500)
        page.screenshot(path=str(args.output / '04-fight.png'))
        for key in ['j', 'k', 'ArrowLeft', 'j', 'k', 'ArrowRight']:
            page.keyboard.press(key)
            page.wait_for_timeout(140)
        page.screenshot(path=str(args.output / '05-combo.png'))
        assert not failures and not errors, f'Browserfehler nach Eingaben: {failures}, {errors}'
        result = {'ok': True, 'engineStarted': True, 'seconds': round(time.monotonic() - started, 3),
                  'assets': rows, 'failures': failures, 'pageErrors': errors,
                  'candidateDocumentOnly': bool(args.candidate_html),
                  'networkTrace': list(network_requests.values()), 'mainFrameNavigations': navigations,
                  'inputActionsPerformed': ['Escape', 'Enter', 'Enter', 'j', 'k', 'ArrowLeft', 'j', 'k', 'ArrowRight'],
                  'gameplayStateAcceptance': 'screenshot review required',
                  'screenshots': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.output.glob('*.png')}}
        (args.output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2), flush=True)
    except Exception:
        page.screenshot(path=str(args.output / 'failure.png'))
        (args.output / 'failure.json').write_text(json.dumps({'assets': rows, 'failures': failures, 'errors': errors,
            'networkTrace': list(network_requests.values()), 'mainFrameNavigations': navigations}, indent=2) + '\n')
        raise
    finally:
        browser.close()
