import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import pytest

from src.agents.intake.errors import IntakeError, OutsideIntakeScope
from src.agents.intake.interview import Claim, Draft
from src.models.domain import PropertyField
from src.providers.openrouter import OpenRouterError
from src.views import web


@pytest.fixture(scope="module")
def workspace():
    with ThreadingHTTPServer(("127.0.0.1", 0), web.IntakeHandler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def request(port, method, path, body=b"", headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request(
            method,
            path,
            body,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("method", "path", "body", "headers", "status", "detail"),
    [
        ("GET", "/unknown", b"", {}, 404, "Page not found"),
        ("POST", "/unknown", b"", {}, 404, "Page not found"),
        (
            "POST",
            "/api/intake",
            b"{}",
            {"Origin": "http://elsewhere"},
            403,
            "local intake",
        ),
        ("POST", "/api/intake", b"{}", {"Host": "elsewhere"}, 403, "local intake"),
        (
            "POST",
            "/api/intake",
            b"{}",
            {"Content-Type": "text/plain"},
            415,
            "JSON request",
        ),
        ("POST", "/api/intake", b"", {"Content-Length": "invalid"}, 413, "6 MB"),
        ("POST", "/api/intake", b"{", {}, 400, "invalid"),
        ("POST", "/api/intake", b"{}", {}, 400, "valid intake"),
        ("POST", "/api/review", b"{}", {}, 400, "completed draft"),
    ],
)
def test_workspace_reports_request_errors(
    workspace, method, path, body, headers, status, detail
):
    actual, response = request(workspace, method, path, body, headers)

    assert (actual, detail in json.loads(response)["error"]) == (status, True)


@pytest.mark.parametrize("path", web.ASSETS)
def test_workspace_serves_assets(workspace, path):
    status, body = request(workspace, "GET", path)
    filename, _ = web.ASSETS[path]

    assert (status, body) == (200, (web.ASSET_ROOT / filename).read_bytes())


def test_workspace_returns_updated_draft(workspace, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    advance = Mock(return_value=(Draft(Claim("Maple Diner")), None))
    monkeypatch.setattr(web, "advance_intake", advance)
    body = json.dumps(dict(message="Maple Diner", draft=None, attachment=None))

    status, response = request(workspace, "POST", "/api/intake", body)
    result = json.loads(response)

    assert (
        status,
        result["draft"]["restaurant"]["value"],
        result["question"],
        advance.call_args.args[1],
    ) == (200, "Maple Diner", None, "Maple Diner")


@pytest.mark.parametrize(
    ("failure", "status", "key", "message"),
    [
        (OutsideIntakeScope("outside scope"), 200, "scope_notice", "outside scope"),
        (OpenRouterError("offline"), 502, "error", "offline"),
        (
            IntakeError("invalid"),
            502,
            "error",
            "Intake could not read the claims. Try again or type the details.",
        ),
    ],
)
def test_workspace_translates_intake_failures(
    workspace, monkeypatch, failure, status, key, message
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(web, "advance_intake", Mock(side_effect=failure))
    body = json.dumps(dict(message="Maple Diner", draft=None, attachment=None))

    actual, response = request(workspace, "POST", "/api/intake", body)

    assert (actual, json.loads(response)) == (status, {key: message})


def test_review_without_provider_credentials(workspace, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    claim = dict(value="unknown", alternative=None)
    draft = dict(
        restaurant=dict(value="Diner", alternative=None),
        repair=claim,
        property_details=dict.fromkeys(PropertyField, claim),
    )
    body = json.dumps(dict(draft=draft, as_of="2026-11-11"))

    status, response = request(workspace, "POST", "/api/review", body)

    assert (status, "OPENROUTER_API_KEY" in json.loads(response)["error"]) == (
        502,
        True,
    )
