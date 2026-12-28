"""Optional Playwright visual smoke (CI/dev only; no runtime dependency).

Runs the actual read-only demo server, loads local fonts, visits every view
at desktop and mobile widths, checks for JS errors/overflow, saves review
screenshots. No live settings, SDR hardware or public network required.
"""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ.get('DUALSKY_UI_SCREENSHOTS','ui-screenshots')).resolve()
OUT.mkdir(exist_ok=True,parents=True)
URL='http://127.0.0.1:8100/'
TABS=['overview','coverage','spatial','aircraft','history','capture','cooperation','rfLab','feeder','recorder','diagnostics','settings']

def auth_browser_smoke(browser):
    # Real auth boundary + real browser/UI, but the receiver data is generated
    # by an explicitly offline demo App. No live radio/output ports are opened.
    sys.path.insert(0,str(ROOT))
    import dualsky
    from admin_auth import Auth
    from appliance import DashboardHTTPServer
    with tempfile.TemporaryDirectory() as d:
        cfg=dualsky.validate(json.loads((ROOT/'config.json').read_text()))
        app=dualsky.App(cfg,Path(d)/'config.json',demo=True,data_dir=d)
        class AuthFixture:
            demo=False
            def __getattr__(self,name):return getattr(app,name)
        auth=Auth(d)
        with DashboardHTTPServer(('127.0.0.1',0),dualsky.make_handler(AuthFixture(),auth)) as srv:
            worker=threading.Thread(target=srv.serve_forever,daemon=True);worker.start()
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.on('dialog',lambda dialog:dialog.accept())
            try:
                app.start()
                base=f'http://127.0.0.1:{srv.server_port}/'
                page.goto(base)
                page.wait_for_function("() => document.querySelector('#authTitle').textContent === 'Create administrator'",timeout=10000)
                page.screenshot(path=str(OUT/'admin-first-run.png'))
                password='aB9!'
                page.fill('#setupCode',auth.setup_code);page.fill('#authPassword',password);page.fill('#confirmPassword',password)
                page.click('#authSubmit')
                page.locator('#receiverCards .receiver').first.wait_for(timeout=15000)
                assert page.locator('#signOut').is_visible()
                page.locator('nav button[data-tab="settings"]').click()
                page.locator('#securityPanel').wait_for(state='visible')
                page.fill('#accountPassword',password);page.fill('#currentPassword',password)
                page.click('#saveAccount')
                page.wait_for_function("() => document.querySelector('#accountPassword').value === ''")
                page.fill('#currentPassword',password)
                page.check('#guestEnabled');page.click('#saveGuest')
                page.wait_for_function("() => document.querySelector('#currentPassword').value === ''")
                page.click('#signOut')
                page.locator('#guestLogin').wait_for(state='visible')
                page.click('#guestLogin');page.locator('#receiverCards .receiver').first.wait_for(timeout=15000)
                assert not page.locator('nav button[data-tab="settings"]').is_visible()
                assert not page.locator('nav button[data-tab="spatial"]').is_visible()
                page.screenshot(path=str(OUT/'guest-dashboard.png'))
                page.click('#signOut')
                page.locator('#authForm').wait_for(state='visible')
                page.select_option('#authRole','viewer');page.fill('#authPassword',password);page.click('#authSubmit')
                page.locator('#receiverCards .receiver').first.wait_for(timeout=15000)
                assert not page.locator('nav button[data-tab="settings"]').is_visible()
                assert not page.locator('nav button[data-tab="diagnostics"]').is_visible()
                assert page.locator('[data-action="restart"]').count()==0
                assert not page.locator('nav button[data-tab="spatial"]').is_visible()
                assert not page.locator('nav button[data-tab="aircraft"]').is_visible()
                assert not page.locator('#feedPanel').is_visible()
                page.screenshot(path=str(OUT/'viewer-dashboard.png'))
                assert not errors,errors
                print('PASS: first-run setup, administrator account changes, logout, viewer sign-in and restrictions in actual browser.')
            finally:page.close();srv.shutdown();worker.join(3);app.shutdown()

def main():
    with tempfile.TemporaryDirectory() as d:
        process=subprocess.Popen([sys.executable,str(ROOT/'dualsky.py'),'--demo','--no-browser','--data-dir',d],cwd=ROOT)
        try:
            for i in range(100):
                if process.poll() is not None:raise RuntimeError('Demo process exited early')
                try:
                    with urlopen(URL+'api/health',timeout=1) as resp:
                        if json.load(resp)['demo']:break
                except OSError:time.sleep(.1)
            else:raise RuntimeError('Demo process did not start')
            with sync_playwright() as p:
                executable=shutil.which('google-chrome') or shutil.which('google-chrome-stable') or shutil.which('chromium')
                browser=p.chromium.launch(executable_path=executable,headless=True,args=['--no-sandbox'])
                try:
                    for name,viewport in [('desktop',{'width':1440,'height':1000}),('mobile',{'width':390,'height':844})]:
                        page=browser.new_page(viewport=viewport,device_scale_factor=1)
                        errors=[];external=[]
                        page.on('pageerror',lambda error:errors.append(str(error)))
                        page.on('request',lambda req:external.append(req.url) if not req.url.startswith(URL) and not req.url.startswith('data:') else None)
                        page.goto(URL,wait_until='networkidle')
                        page.locator('#receiverCards .receiver').first.wait_for(timeout=15000)
                        page.evaluate("""async () => {
                            for (const spec of ['700 30px Oxanium','600 16px Oxanium','400 14px "Chakra Petch"','500 13px "Chakra Petch"','600 13px "Chakra Petch"','500 24px "IBM Plex Mono"','400 12px "IBM Plex Mono"']) await document.fonts.load(spec);
                            await document.fonts.ready;
                        }""")
                        fonts=page.evaluate("""() => ({h:getComputedStyle(document.querySelector('h1')).fontFamily,b:getComputedStyle(document.body).fontFamily,v:getComputedStyle(document.querySelector('.metric strong')).fontFamily,faces:[...document.fonts].map(f=>[f.family,f.weight,f.status])})""")
                        assert 'Oxanium' in fonts['h'] and 'Chakra Petch' in fonts['b'] and 'IBM Plex Mono' in fonts['v'],fonts
                        assert all(f[2]=='loaded' for f in fonts['faces']),fonts
                        # Verify actual receiver / combined values are differentiated.
                        assert page.locator('.metric.accent-merged').count()==2
                        assert page.locator('.receiver').count()==2
                        for tab in TABS:
                            page.locator(f'nav button[data-tab="{tab}"]').click()
                            page.locator(f'.view#{tab}').wait_for(state='visible')
                            page.wait_for_timeout(170)
                            # Each section may contain horizontally scrolling tables;
                            # the document itself must not scroll sideways.
                            layout=page.evaluate("() => ({doc:document.documentElement.scrollWidth,viewport:innerWidth})")
                            assert layout['doc']<=layout['viewport']+1,(name,tab,layout)
                            if tab in ('overview','cooperation','rfLab','capture','aircraft','diagnostics','settings'):
                                page.screenshot(path=str(OUT/f'{name}-{tab}.png'),full_page=True,animations='disabled')
                        assert not external,(name,external)
                        assert not errors,(name,errors)
                        page.close()
                        print(name,'all dashboard views, local fonts, no page errors or horizontal overflow')
                    auth_browser_smoke(browser)
                finally:browser.close()
        finally:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()

if __name__=='__main__':main()
