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
    # File-backed streams avoid blocking Firefox on a full pipe during the scan.
    logs = [tmp_path / f"firefox.{stream}" for stream in ("stdout", "stderr")]
    browser = None
    try:
        with logs[0].open("wb") as out, logs[1].open("wb") as err:
            browser = subprocess.Popen(
                [os.environ["VERA_TEST_FIREFOX"], "--headless", "--no-remote",
                 "--profile", str(profile), "--remote-debugging-port", str(debug), "about:blank"],
                stdout=out, stderr=err,
            )
        for _ in range(80):
            if browser.poll() is not None:
                pytest.fail(f"Firefox exited before BiDi startup (exit code {browser.returncode})")
            try:
                with socket.create_connection(("127.0.0.1",debug), timeout=.25):
                    break
            except OSError:
                time.sleep(.1)
        else:
            pytest.fail(f"Firefox BiDi port {debug} did not become ready")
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
        primary = sys.exc_info()[1]
        cleanup_errors = []

        def diagnostic(message):
            try:
                print(message, file=sys.stderr)
            except Exception:
                if primary is not None:
                    primary.add_note(message)

        def attempt(label, action, **kwargs):
            try:
                return action(**kwargs)
            except Exception as exc:
                cleanup_errors.append(f"{label}: {type(exc).__name__}: {exc}")
                return None

        attempt("Server shutdown", server.shutdown)
        attempt("Server close", server.server_close)
        if browser is not None:
            if attempt("Firefox poll", browser.poll) is None:
                attempt("Firefox terminate", browser.terminate)
                try:
                    browser.wait(timeout=12)
                except subprocess.TimeoutExpired as exc:
                    diagnostic(f"Firefox wait: {exc}. Trying kill.")
                    if primary is not None:
                        primary.add_note(f"Firefox wait: {exc}. Trying kill.")
                    attempt("Firefox kill", browser.kill)
                    attempt("Firefox wait after kill", browser.wait, timeout=5)
                except Exception as exc:
                    cleanup_errors.append(f"Firefox wait: {type(exc).__name__}: {exc}")
            else:
                diagnostic(f"Firefox exited with code {browser.returncode}")

        # A missing stream must not suppress the other stream or fail the test.
        for log in logs:
            try:
                with log.open("rb") as stream:
                    stream.seek(max(0, log.stat().st_size - 8192))
                    diagnostic(f"[{log.name} tail] {stream.read(8192).decode(errors='replace')}")
            except Exception as exc:
                message = f"Cannot collect {log.name}: {type(exc).__name__}: {exc}"
                if primary is not None:
                    primary.add_note(message)
                else:
                    diagnostic(message)

        if cleanup_errors:
            if primary is None:
                pytest.fail("\n".join(cleanup_errors))
            for message in cleanup_errors:
                primary.add_note(message)
