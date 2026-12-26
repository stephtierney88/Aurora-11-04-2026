"""Opt-in real Chromium adapter restricted to a bundled offline lab page.

No URL, selector, JavaScript or file execution supplied by a caller is accepted.
This limited fixture is not an external website tool or runtime admission path.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid

FIXTURE_HTML = '''<!doctype html><html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'none'; img-src 'none'; form-action 'none'; base-uri 'none'">
<title>Aurora private browser fixture</title>
<style>body{margin:24px;background:#0b1220;color:#e4edf9;font:16px Segoe UI,sans-serif}
h1{font-size:24px;color:#77caff}label{display:block;margin:16px 0 6px}button,input{font:inherit;padding:8px;border-radius:6px;border:1px solid #7190ad}
button{background:#234b75;color:white}input{width:370px;background:#18273d;color:white}p{margin:12px 0}#counter{font-size:26px}small{color:#a8b8ca}</style>
<h1>Private browser · offline fixture</h1><small>Protocol input only · no account or website connected</small>
<p>Counter: <strong id="counter">0</strong> <button id="increment">Add one</button></p>
<label for="draft">Human / agent note</label><input id="draft" maxlength="240"><button id="apply">Apply</button>
<p id="note">Private browser is ready.</p>
<script>window.fixtureRevision=0;document.querySelector('#increment').onclick=()=>{document.querySelector('#counter').textContent=Number(document.querySelector('#counter').textContent)+1;window.fixtureRevision++};
document.querySelector('#apply').onclick=()=>{document.querySelector('#note').textContent=document.querySelector('#draft').value;window.fixtureRevision++};</script></html>'''


class BrowserFixture:
    kind = 'browser_fixture'

    def __init__(self):
        self.driver = self.browser = self.context = self.page = None
        self.png = None
        self.target_id = uuid.uuid4().hex
        self.last_signature = None
        self.blocked_requests = 0
        try:
            from playwright.sync_api import sync_playwright
            self.driver = sync_playwright().start()
            self.browser = self.driver.chromium.launch(headless=True, timeout=15000)
            self.context = self.browser.new_context(viewport={'width': 640, 'height': 360},
                device_scale_factor=1, service_workers='block', accept_downloads=False,
                permissions=[], offline=True)
            self.context.route('**/*', self._deny_network)
            self.context.route_web_socket('**/*', lambda socket: socket.close())
            self.page = self.context.new_page()
            self.page.set_default_timeout(1500)
            self.page.set_content(FIXTURE_HTML, wait_until='load', timeout=3000)
        except Exception:
            self.close()
            raise

    def _deny_network(self, route):
        self.blocked_requests += 1
        route.abort()

    def _read(self):
        if self.page.is_closed() or self.page.url != 'about:blank' or len(self.context.pages) != 1:
            raise RuntimeError('Browser target changed or disappeared')
        return self.page.evaluate('''() => ({counter:Number(document.querySelector('#counter').textContent),
            text:document.querySelector('#note').textContent, draft:document.querySelector('#draft').value,
            revision:window.fixtureRevision, width:innerWidth,height:innerHeight})''')

    @staticmethod
    def signature(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def observe(self):
        """Pair pixels with the exact fixture state and acquisition interval."""
        start = time.time()
        before = self._read()
        png = self.page.screenshot(type='png', animations='disabled', timeout=2000)
        after = self._read()
        if before != after:
            raise RuntimeError('Fixture changed during observation')
        if len(png) > 262144:
            raise RuntimeError('Browser frame exceeds the lab output bound')
        self.last_signature = self.signature(after)
        self.png = png
        return dict(counter=after['counter'], text=after['text'], target_id=self.target_id,
                    surface_signature=self.last_signature, browser_version=self.browser.version,
                    viewport={'width':640, 'height':360, 'scale':1},
                    acquired_start=start, acquired_end=time.time(),
                    image_sha256=hashlib.sha256(png).hexdigest(), image_bytes=len(png),
                    blocked_requests=self.blocked_requests)

    def act(self, action, text=None):
        if self.signature(self._read()) != self.last_signature:
            raise ValueError('surface_changed_observe_again')
        if action == 'increment':
            self.page.locator('#increment').click(timeout=1500)
        elif action == 'set_text':
            self.page.locator('#draft').fill(text, timeout=1500)
            self.page.locator('#apply').click(timeout=1500)
        else:
            raise ValueError('unsupported_action')

    def image(self, frame_id):
        return dict(frame_id=frame_id, png=base64.b64encode(self.png).decode('ascii'))

    def close(self):
        # The parent's Windows job is the hard cleanup fence if graceful close fails.
        for name in ('context', 'browser', 'driver'):
            obj = getattr(self, name, None)
            if obj is not None:
                try:
                    obj.stop() if name == 'driver' else obj.close()
                except Exception:
                    pass
                setattr(self, name, None)
