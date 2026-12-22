# -*- coding: utf-8 -*-
"""켜기: 폴더 설정이 이 PC에 맞는지 보고, 안 맞으면 설정 화면부터 띄운 뒤 프로그램을 켠다. 표준 라이브러리만."""
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import paths

URL = "http://127.0.0.1:18182/"
QUIET = bool(os.environ.get("K2_NO_BROWSER"))


def up():
    try:
        got = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(URL + "api/access", timeout=2).read(200)
        return b'"lan_url"' in got          # 설정 전용 화면이 아니라 프로그램 본체가 답하는지
    except Exception:  # noqa: BLE001
        return False


def setup():
    """폴더가 다 맞을 때까지 이 PC 안에서만 설정 화면을 연다"""
    done = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, text):
            b = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._send(paths.page(running=False, post="/"))

        def do_POST(self):
            n = min(int(self.headers.get("Content-Length") or 0), 20000)
            if self.path == "/pick":
                import json
                try:
                    key = json.loads(self.rfile.read(n) or b"{}").get("key")
                except ValueError:
                    key = ""
                b = json.dumps(paths.pick(key), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
            bad, addr_bad = paths.apply(self.rfile.read(n).decode("utf-8", "replace"))
            self._send(paths.page(saved=True, addr_bad=addr_bad, running=False, post="/"))
            if not bad and not addr_bad:
                done.append(1)

    try:
        srv = HTTPServer(("127.0.0.1", 18182), H)
    except OSError:
        print("The setup page is already open: " + URL, flush=True)
        sys.exit(0)
    (paths.HERE / "start.pid").write_text(str(os.getpid()))        # 끄기가 이 설정 화면도 끌 수 있게
    srv.timeout = 1
    print("Setup page: " + URL, flush=True)
    if not QUIET:
        webbrowser.open(URL)
    while not done:
        srv.handle_request()
    srv.server_close()
    (paths.HERE / "start.pid").unlink(missing_ok=True)


def main():
    if up():
        print("Already running: " + URL, flush=True)
    else:
        if paths.check(paths.load()[0]):
            setup()
        cfg = paths.load()[0]
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7       # 작업 표시줄에 작게
        env = dict(os.environ, PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        subprocess.Popen([str(paths.python_exe(cfg)), "-B", str(paths.HERE / "app.py")], cwd=str(paths.HERE), env=env,
                         creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si)
        print("Starting... (about 25 seconds)", flush=True)
        t0 = time.time()
        while not up() and time.time() - t0 < 120:
            time.sleep(1)
        if not up():
            print("Did not start within 2 minutes. Look at the small console window for the reason.", flush=True)
            return 1
    if not QUIET:
        webbrowser.open(URL + "#rag")
    return 0


if __name__ == "__main__":
    sys.exit(main())
