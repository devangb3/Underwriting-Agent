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

pytestmark = pytest.mark.integration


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


def _request(port, method, path, body=b"", headers=None):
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


INVALID_HTTP_REQUEST_CASES = [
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
]
INVALID_HTTP_REQUEST_IDS = [
    "unknown-get",
    "unknown-post",
    "cross-origin",
    "foreign-host",
    "non-json",
    "invalid-length",
    "malformed-json",
    "missing-intake",
    "missing-review",
]


@pytest.mark.parametrize(
    ("method", "path", "body", "headers", "status"),
    [(*case[:4], case[4]) for case in INVALID_HTTP_REQUEST_CASES],
    ids=INVALID_HTTP_REQUEST_IDS,
)
def test_workspace_reports_request_errors_returns_status(
    workspace, method, path, body, headers, status
):
    actual, _ = _request(workspace, method, path, body, headers)

    assert actual == status


@pytest.mark.parametrize(
    ("method", "path", "body", "headers", "detail"),
    [(*case[:4], case[5]) for case in INVALID_HTTP_REQUEST_CASES],
    ids=INVALID_HTTP_REQUEST_IDS,
)
def test_workspace_reports_request_errors_describes_error(
    workspace, method, path, body, headers, detail
):
    _, response = _request(workspace, method, path, body, headers)

    assert detail in json.loads(response)["error"]


def _workspace_serves_assets(workspace, path):
    status, body = _request(workspace, "GET", path)
    filename, _ = web.ASSETS[path]

    return status, body, filename


ASSET_PATHS = pytest.mark.parametrize("path", web.ASSETS)


@ASSET_PATHS
def test_workspace_serves_assets_returns_ok(workspace, path):
    status, _, _ = _workspace_serves_assets(workspace, path)

    assert status == 200


@ASSET_PATHS
def test_workspace_serves_assets_serves_expected_bytes(workspace, path):
    _, body, filename = _workspace_serves_assets(workspace, path)

    assert body == (web.ASSET_ROOT / filename).read_bytes()


def _workspace_returns_updated_draft(workspace, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    advance = Mock(return_value=(Draft(Claim("Maple Diner")), None))
    monkeypatch.setattr(web, "advance_intake", advance)
    body = json.dumps(dict(message="Maple Diner", draft=None, attachment=None))

    status, response = _request(workspace, "POST", "/api/intake", body)
    result = json.loads(response)

    return status, result, advance


def test_workspace_returns_updated_draft_returns_ok(workspace, monkeypatch):
    status, _, _ = _workspace_returns_updated_draft(workspace, monkeypatch)

    assert status == 200


def test_workspace_returns_updated_draft_updates_restaurant(workspace, monkeypatch):
    _, result, _ = _workspace_returns_updated_draft(workspace, monkeypatch)

    assert result["draft"]["restaurant"]["value"] == "Maple Diner"


def test_workspace_returns_updated_draft_returns_question(workspace, monkeypatch):
    _, result, _ = _workspace_returns_updated_draft(workspace, monkeypatch)

    assert result["question"] is None


def test_workspace_returns_updated_draft_passes_user_input(workspace, monkeypatch):
    _, _, advance = _workspace_returns_updated_draft(workspace, monkeypatch)

    assert advance.call_args.args[1] == "Maple Diner"


def _workspace_translates_intake_failures(workspace, monkeypatch, failure):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(web, "advance_intake", Mock(side_effect=failure))
    body = json.dumps(dict(message="Maple Diner", draft=None, attachment=None))

    actual, response = _request(workspace, "POST", "/api/intake", body)

    return actual, response


INTAKE_FAILURE_CASES = [
    (OutsideIntakeScope("outside scope"), 200, "scope_notice", "outside scope"),
    (OpenRouterError("offline"), 502, "error", "The model is unavailable."),
    (
        IntakeError("invalid"),
        502,
        "error",
        "Intake could not read the claims. Try again or type the details.",
    ),
]
INTAKE_FAILURE_IDS = ["scope-refusal", "provider-failure", "intake-failure"]


@pytest.mark.parametrize(
    ("failure", "status"),
    [(failure, status) for failure, status, _, _ in INTAKE_FAILURE_CASES],
    ids=INTAKE_FAILURE_IDS,
)
def test_workspace_translates_intake_failures_returns_status(
    workspace, monkeypatch, failure, status
):
    actual, _ = _workspace_translates_intake_failures(workspace, monkeypatch, failure)

    assert actual == status


@pytest.mark.parametrize(
    ("failure", "key", "message"),
    [(failure, key, message) for failure, _, key, message in INTAKE_FAILURE_CASES],
    ids=INTAKE_FAILURE_IDS,
)
def test_workspace_translates_intake_failures_serializes_error(
    workspace, monkeypatch, failure, key, message
):
    _, response = _workspace_translates_intake_failures(workspace, monkeypatch, failure)

    assert json.loads(response)[key] == message


def _review_without_provider_credentials(workspace, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    claim = dict(value="unknown", alternative=None)
    draft = dict(
        restaurant=dict(value="Diner", alternative=None),
        repair=claim,
        property_details=dict.fromkeys(PropertyField, claim),
    )
    body = json.dumps(dict(draft=draft, as_of="2026-11-11"))

    status, response = _request(workspace, "POST", "/api/review", body)

    return status, response


def test_review_without_provider_credentials_returns_a_review_result(
    workspace, monkeypatch
):
    status, _ = _review_without_provider_credentials(workspace, monkeypatch)

    assert status == 200


def test_review_without_provider_credentials_returns_safe_message(
    workspace, monkeypatch
):
    _, response = _review_without_provider_credentials(workspace, monkeypatch)

    assert json.loads(response)["reason_code"] == "model_unavailable"


def test_unexpected_web_failure_returns_a_safe_json_response(workspace, monkeypatch):
    monkeypatch.setattr(
        web, "parse_request", Mock(side_effect=RuntimeError("private input"))
    )

    status, body = _request(workspace, "POST", "/api/intake", "{}")

    assert (status, json.loads(body)["error"]) == (
        500,
        "The request could not be completed.",
    )


def test_review_retry_replays_the_existing_handoff(workspace, monkeypatch):
    from uuid import uuid4

    from src.models.review_queue import ReviewQueue

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    claim = {"value": "unknown", "alternative": None}
    draft = {
        "restaurant": {"value": "Diner", "alternative": None},
        "repair": claim,
        "property_details": dict.fromkeys(PropertyField, claim),
    }
    body = json.dumps({"draft": draft, "as_of": "2026-11-11"})
    headers = {"Idempotency-Key": str(uuid4())}

    first = _request(workspace, "POST", "/api/review", body, headers)
    replay = _request(workspace, "POST", "/api/review", body, headers)

    assert (replay, len(ReviewQueue.from_env().pending())) == (first, 1)


def test_review_reports_an_unavailable_handoff(workspace, monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.touch()
    monkeypatch.setenv("UNDERWRITING_REVIEW_DB", str(blocked / "review.db"))

    _, response = _review_without_provider_credentials(workspace, monkeypatch)

    assert json.loads(response)["handoff_status"] == "unavailable"
