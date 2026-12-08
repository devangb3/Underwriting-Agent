import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from threading import Thread
from unittest.mock import Mock

import pytest

from src.agents.intake.errors import IntakeError, OutsideIntakeScope
from src.agents.intake.interview import Claim, Draft
from src.controllers.intake_service import IntakeService
from src.controllers.review_query import ReviewQueryService
from src.models.domain import PropertyField
from src.models.workflow import FinalDecision
from src.providers.openrouter import OpenRouterError
from src.providers.postgres import SqlAlchemyWorkflowStore, create_db_engine, init_db
from src.views import web
from src.views.workspace_server import WorkspaceServer

pytestmark = pytest.mark.integration


def _workflow_store(directory):
    engine = create_db_engine(f"sqlite:///{directory / 'workflow.db'}")
    init_db(engine)
    return SqlAlchemyWorkflowStore(engine)


@contextmanager
def _serve(store, max_ready_jobs=None):
    intake = IntakeService(store, max_ready_jobs=max_ready_jobs)
    reviews = ReviewQueryService(store)
    address = ("127.0.0.1", 0)
    with WorkspaceServer(address, web.IntakeHandler, intake, reviews) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    with _serve(_workflow_store(tmp_path_factory.mktemp("workspace"))) as port:
        yield port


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
    (OpenRouterError("offline"), 502, "error", "offline"),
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

    assert json.loads(response) == {key: message}


CLAIM = dict(value="unknown", alternative=None)
REVIEW_DRAFT = dict(
    restaurant=dict(value="Diner", alternative=None),
    repair=CLAIM,
    property_details=dict.fromkeys(PropertyField, CLAIM),
)
REVIEW_BODY = json.dumps(dict(draft=REVIEW_DRAFT, as_of="2026-11-11"))
# The web intake stamps jobs with the real clock, so the test worker claims later.
AFTER_SUBMISSION = datetime(2999, 1, 1, tzinfo=UTC)
DECISION = FinalDecision(
    premises_id="D17", as_of="2026-11-11", policy="accept", memo="Accept D17."
)


def _submit_review(port, key, body=REVIEW_BODY):
    status, response = _request(
        port, "POST", "/api/review", body, {"Idempotency-Key": key}
    )
    return status, json.loads(response)


def _review_status(port, path, headers=None):
    status, response = _request(port, "GET", path, headers=headers)
    return status, json.loads(response)


# ---------- POST /api/review ----------


def test_review_submission_returns_accepted(workspace):
    status, _ = _submit_review(workspace, "submit-accepted")

    assert status == 202


def test_review_submission_returns_version_status_url(workspace):
    _, receipt = _submit_review(workspace, "submit-status-url")

    assert receipt["status_url"] == f"/api/reviews/{receipt['case_id']}/1"


def test_review_submission_queues_open_review(workspace):
    _, receipt = _submit_review(workspace, "submit-open")

    _, progress = _review_status(workspace, receipt["status_url"])

    assert progress["status"] == "open"


def test_review_submission_open_review_has_no_completed_stages(workspace):
    _, receipt = _submit_review(workspace, "submit-no-stages")

    _, progress = _review_status(workspace, receipt["status_url"])

    assert progress["completed_stages"] == []


def test_review_submission_repeated_key_reuses_case(workspace):
    _, first = _submit_review(workspace, "submit-repeat")

    _, second = _submit_review(workspace, "submit-repeat")

    assert second["case_id"] == first["case_id"]


def test_review_submission_repeated_key_reports_reuse(workspace):
    _submit_review(workspace, "submit-reuse-flag")

    _, second = _submit_review(workspace, "submit-reuse-flag")

    assert second["reused"] is True


def test_review_submission_reused_key_with_new_body_returns_conflict(workspace):
    _submit_review(workspace, "submit-conflict")
    changed = json.dumps(dict(draft=REVIEW_DRAFT, as_of="2026-11-12"))

    status, _ = _submit_review(workspace, "submit-conflict", changed)

    assert status == 409


@pytest.mark.parametrize("key", ["", "   "], ids=["missing", "blank"])
def test_review_submission_without_idempotency_key_returns_bad_request(workspace, key):
    status, _ = _submit_review(workspace, key)

    assert status == 400


def test_review_submission_without_idempotency_key_names_header(workspace):
    _, response = _submit_review(workspace, "")

    assert "Idempotency-Key" in response["error"]


def test_review_submission_full_queue_returns_too_many_requests(tmp_path):
    with _serve(_workflow_store(tmp_path), max_ready_jobs=0) as port:
        status, _ = _submit_review(port, "submit-full")

    assert status == 429


# ---------- GET /api/reviews/<case_id>[/<version>] ----------


def _decided_review(tmp_path):
    store = _workflow_store(tmp_path)
    with _serve(store) as port:
        _, receipt = _submit_review(port, "submit-decided")
        job = store.claim_next_job(
            stages=("enrichment",),
            now=AFTER_SUBMISSION,
            lease_ttl=timedelta(seconds=60),
        )
        assert job is not None
        store.commit_handoff(
            job_id=job.job_id,
            lease_token=job.lease_token,
            now=AFTER_SUBMISSION,
            output_payload=DECISION.model_dump(mode="json"),
            next_stage=None,
            next_input_payload=None,
            final_decision=DECISION,
            duration_ms=1,
        )
        return _review_status(port, f"/api/reviews/{receipt['case_id']}")


def test_review_status_decided_review_reports_decided(tmp_path):
    _, progress = _decided_review(tmp_path)

    assert progress["status"] == "decided"


def test_review_status_decided_review_returns_memo(tmp_path):
    _, progress = _decided_review(tmp_path)

    assert progress["review"]["memo"] == "Accept D17."


REVIEW_STATUS_ERROR_CASES = [
    ("/api/reviews/missing-case", {}, 404),
    ("/api/reviews/missing-case/1", {}, 404),
    ("/api/reviews/", {}, 404),
    ("/api/reviews/case/one", {}, 404),
    ("/api/reviews/case/1/extra", {}, 404),
    ("/api/reviews/case", {"Host": "elsewhere"}, 403),
]


@pytest.mark.parametrize(
    ("path", "headers", "status"),
    REVIEW_STATUS_ERROR_CASES,
    ids=[
        "unknown-case",
        "unknown-version",
        "missing-case-id",
        "non-numeric-version",
        "extra-segment",
        "foreign-host",
    ],
)
def test_review_status_rejects_invalid_requests_returns_status(
    workspace, path, headers, status
):
    actual, _ = _review_status(workspace, path, headers)

    assert actual == status
