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
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
rows, failures, errors = [], [], []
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
    def critical(url):
        path = urlsplit(url).path
        return path.endswith(('.pck', '.wasm')) or '/api/game-assets/' in path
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
          if (retry && !retry.hidden) throw new Error(document.getElementById('loading-notice')?.textContent || 'boot failed');
          return document.getElementById('loading')?.hidden === true;
        }''', timeout=240000)
        assert len(rows) >= 2 and all(row['status'] == 200 for row in rows), f'Boot-Antworten ungültig: {rows}'
        assert not failures, f'Boot-Downloads abgebrochen: {failures}'
        assert not errors, f'Browser-JavaScriptfehler: {errors}'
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
                  'inputActionsPerformed': ['Escape', 'Enter', 'Enter', 'j', 'k', 'ArrowLeft', 'j', 'k', 'ArrowRight'],
                  'gameplayStateAcceptance': 'screenshot review required',
                  'screenshots': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.output.glob('*.png')}}
        (args.output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2), flush=True)
    except Exception:
        page.screenshot(path=str(args.output / 'failure.png'))
        (args.output / 'failure.json').write_text(json.dumps({'assets': rows, 'failures': failures, 'errors': errors}, indent=2) + '\n')
        raise
    finally:
        browser.close()
