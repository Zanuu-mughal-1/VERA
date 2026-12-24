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


@pytest.mark.parametrize("url,available", [
    ("", False), ("javascript:void(0)", False), ("https://user:secret@example.org/", False),
    ("https://example.org/team/calendar", True),
])
def test_public_calendar_link_is_optional_and_https_only(client, monkeypatch, url, available):
    monkeypatch.setenv("VERA_BOOKING_URL", url)
    assert client.get("/api/booking").get_json() == {"url": url if available else None}


def test_sourcing_hero_ends_before_product_sections(client):
    html = client.get("/web/sourcing.html").get_data(as_text=True)
    hero, end, following = html.split('id="sourcing-hero"', 1)[1].partition("</section>")
    assert end and 'id="candidate-search"' in hero and 'id="job-search"' not in hero
    assert hero.count('type="search"') == 1 and 'Candidate reference or job title' in hero
    assert 'workspace-search-guide' not in html
    assert 'id="sourcing-why-title"' in following


def test_sourcing_reference_lookup_requires_workspace_access(client):
    path = "/api/v1/dashboard/candidates?reference="
    response = client.get(path + "CAND-1042")
    assert response.status_code in (401, 503)
    assert "candidates" not in response.get_json()


def test_alden_walkthrough_and_live_status(client):
    html = client.get("/web/alden.html").get_data(as_text=True)
    for element in ("workspace", "term-stream", "next", "review-status"):
        assert f'id="{element}"' in html


def test_live_entry_points_do_not_load_sample_dashboard(client):
    for path in ("sign-in.html", "workspace/live.js", "app.js"):
        source = client.get("/web/" + path).get_data(as_text=True)
        assert "demo=1" not in source
        assert "vera.sampleSearch" not in source
    assert "workspace.js" not in client.get("/web/workspace/live.js").get_data(as_text=True)
