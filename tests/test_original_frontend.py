"""Original website and shared Flask API integration."""

from pathlib import Path

import pytest

from app.config import get_settings

SITE = Path(__file__).resolve().parents[1] / "Frontend Web"


@pytest.mark.parametrize("asset", [
    "index.html", "sign-in.html", "sign-up.html", "account.js", "workspace.html",
    "workspace/live.js", "workspace/live.css", "media/vera-logo.svg",
])
def test_site_serves_original_files(client, asset):
    with client.get("/web/" + asset) as response:
        assert response.status_code == 200
        assert response.data == (SITE / asset).read_bytes()


def test_site_entry_and_boundaries(client):
    with client.get("/web/") as response:
        assert response.data == (SITE / "index.html").read_bytes()
    assert client.get("/web/../.env").status_code == 404
    assert client.get("/web/%2e%2e/app/config.py").status_code == 404
    assert client.get("/api/v1/jobs").status_code in (401, 503)


def test_quick_review_provider_is_request_local(client):
    assert get_settings().provider == "mock"
    assert client.get("/api/config?provider=openai").get_json()["provider"] == "openai"
    assert get_settings().provider == "mock"
    assert client.post("/api/evaluate", data={"provider": "anthropic"}).status_code == 400
    assert get_settings().provider == "mock"


def test_quick_review_removes_uploads_even_on_error(client, web_app, monkeypatch, tmp_path):
    from io import BytesIO

    monkeypatch.setattr(web_app, "UPLOAD_ROOT", tmp_path)
    response = client.post("/api/evaluate", data={
        "jd_file": (BytesIO(b"Sample job"), "role.txt"),
        "provider": "mock",
    })
    assert response.status_code == 400
    assert not list(tmp_path.iterdir())
