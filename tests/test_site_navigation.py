"""Local entry points and optional rendering checks for every public page."""
import os
from pathlib import Path
import sys

import pytest

SITE = Path(__file__).resolve().parents[1] / "Frontend Web"


def test_no_sample_entry_or_browser_database(client):
    for path in ("workspace.html", "workspace/live.js", "navigation.js", "alden.html", "alden.js",
                 "app.js", "sign-up.html", "sign-in.html"):
        source = client.get("/web/" + path).get_data(as_text=True)
        forbidden = ["demo=1", "sample shortlist", "sample search", "localStorage", 'src="workspace.js"']
        if path != "alden.html":
            forbidden.extend(("Try interactive demo", "Fictional profiles"))
        for old in forbidden:
            assert old.lower() not in source.lower(), (path, old)
    alden = client.get("/web/alden.html").get_data(as_text=True)
    assert "Fictional profiles and sample replies." in alden


def test_local_recovery_entry(client):
    assert b'recover.html' in client.get("/web/sign-in.html").data
    page = client.get("/web/recover.html")
    assert page.status_code == 200 and b'autocomplete="one-time-code"' in page.data
    assert b'new-password' in page.data
    assert b'auth/recover' in client.get("/web/account.js").data


def test_private_upload_root(monkeypatch, tmp_path):
    from app.services.run_uploads import get_upload_root, RunStorageError
    monkeypatch.setenv("VERA_UPLOAD_ROOT", str(tmp_path))
    assert get_upload_root() == tmp_path
    with pytest.raises(RunStorageError):
        get_upload_root(SITE / "uploads")


@pytest.mark.skipif(not os.getenv("VERA_TEST_FIREFOX"), reason="Set VERA_TEST_FIREFOX to the Firefox executable")
def test_public_pages_in_firefox(tmp_path, web_app):
    import json
    import socket
    import subprocess
    import threading
    import time
    from werkzeug.serving import make_server

    def port():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    # Prevent remote requests and data access from the public inventory scan.
    def isolated(environ, respond):
        path = environ["PATH_INFO"]
        if path == "/__scan":
            respond("200 OK", [("Content-Type", "text/html")])
            return [b"<!doctype html><body>"]
        if not path.startswith("/web/"):
            respond("401 Unauthorized", [("Content-Type", "application/json")])
            return [b"{}"]
        def headers(status, fields, exc_info=None):
            fields.append(("Content-Security-Policy", "default-src 'self' 'unsafe-inline' data: blob:"))
            return respond(status, fields, exc_info)
        return web_app.app(environ, headers)

    server = make_server("127.0.0.1", 0, isolated, threaded=True)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    debug = port()
    profile = tmp_path / "profile"
    profile.mkdir()
    report = Path(os.getenv("VERA_NAV_REPORT", tmp_path / "views.json"))
    browser = subprocess.Popen([os.environ["VERA_TEST_FIREFOX"], "--headless", "--no-remote",
                                "--profile", str(profile), "--remote-debugging-port", str(debug), "about:blank"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            try:
                with socket.create_connection(("127.0.0.1",debug), timeout=.25):
                    break
            except OSError:
                time.sleep(.1)
        pages = sorted(p.relative_to(SITE).as_posix() for p in SITE.rglob("*.html"))
        try:
            subprocess.run(["node", str(Path(__file__).with_suffix(".mjs")), f"http://127.0.0.1:{server.server_port}",
                            str(debug), str(report)], input=json.dumps(pages),text=True,timeout=300,check=True,
                           capture_output=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode(errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode(errors="replace")
            print(stdout, end="", flush=True)
            print(stderr, end="", file=sys.stderr, flush=True)
            raise
        rows = json.loads(report.read_text())
        assert len(rows) == 2 * len(pages)
        failures = [(r["page"],r["width"],r["issues"]) for r in rows if r["issues"]]
        assert not failures, failures[:3]
    finally:
        browser.terminate()
        browser.wait(timeout=12)
        server.shutdown()
        server.server_close()
