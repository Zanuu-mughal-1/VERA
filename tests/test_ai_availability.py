from dataclasses import asdict

import pytest

from app.config import Settings
from app.llm.availability import resolve_evaluation


@pytest.mark.parametrize("selection,openai,anthropic,expected", [
    ("auto", "", "", "local"),
    ("mock", "private-key", "", "openai"),
    ("auto", "", "private-key", "anthropic"),
    ("auto", "private-key", "private-key", "unavailable"),
    ("openai", "", "private-key", "unavailable"),
    ("anthropic", "private-key", "private-key", "anthropic"),
    ("invalid", "private-key", "", "unavailable"),
])
def test_provider_selection(selection, openai, anthropic, expected):
    settings = Settings(provider=selection, openai_api_key=openai, anthropic_api_key=anthropic)
    result = resolve_evaluation(settings)
    assert result.provider == expected
    assert result.available == (expected in {"openai", "anthropic"})
    assert "private-key" not in str(asdict(result))


def test_live_public_routes_are_read_only(web_app, monkeypatch):
    monkeypatch.setitem(web_app.app.config, "TESTING", False)
    client = web_app.app.test_client()
    assert client.get("/").location == "/web/"
    policy = client.get("/api/config?provider=mock&model=override").get_json()
    assert policy["configured"] is False and policy["provider"] == "local"
    assert client.post("/api/evaluate", data={"provider": "openai"}).status_code == 410
    assert client.get("/api/export/example/json").status_code == 410
    assert client.get("/api/sample-jd").status_code == 410
    html = client.get("/web/workspace.html?demo=1").data
    assert b'src="workspace/live.js"' in html
    assert b'src="workspace.js"' not in html
    assert b'data-register' in client.get("/web/sign-up.html").data
