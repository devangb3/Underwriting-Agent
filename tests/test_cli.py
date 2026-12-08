import json
import runpy
import sys
from contextlib import suppress
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from src import observability
from src.agents.enrichment.models import Report
from src.providers import postgres
from src.providers.review_models import review_models
from src.retry import with_retries
from src.views import workspace_server

VIEWS = Path(__file__).resolve().parents[1] / "src" / "views"


def _batch_cli_explains_missing_credentials(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["review", "--as-of", "2026-11-11", "case.txt"])

    exit_status = None
    try:
        runpy.run_path(str(VIEWS / "review.py"), run_name="__main__")
    except SystemExit as error:
        exit_status = error.code

    return exit_status


def test_batch_cli_explains_missing_credentials_exits_with_error(monkeypatch):
    exit_status = _batch_cli_explains_missing_credentials(monkeypatch)

    assert exit_status == 2


def test_batch_cli_explains_missing_credentials_names_missing_key(monkeypatch, capsys):
    _batch_cli_explains_missing_credentials(monkeypatch)

    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def _web_cli_closes_server_after_interrupt(monkeypatch):
    server = MagicMock()
    running = server.return_value.__enter__.return_value
    running.server_port = 7788
    running.serve_forever.side_effect = KeyboardInterrupt
    monkeypatch.setattr(workspace_server, "WorkspaceServer", server)
    monkeypatch.setattr(postgres, "create_db_engine", Mock())
    init_db = Mock()
    monkeypatch.setattr(postgres, "init_db", init_db)
    monkeypatch.setattr(observability, "configure_tracing", Mock())
    monkeypatch.setattr(sys, "argv", ["web", "--port", "7788"])

    runpy.run_path(str(VIEWS / "web.py"), run_name="__main__")

    return server, running, init_db


def test_web_cli_closes_server_after_interrupt_binds_requested_port(monkeypatch):
    server, _, _ = _web_cli_closes_server_after_interrupt(monkeypatch)

    assert server.call_args.args[0] == ("127.0.0.1", 7788)


def test_web_cli_closes_server_after_interrupt_starts_server(monkeypatch):
    _, running, _ = _web_cli_closes_server_after_interrupt(monkeypatch)

    assert running.serve_forever.call_count == 1


def test_web_cli_closes_server_after_interrupt_closes_server(monkeypatch):
    server, _, _ = _web_cli_closes_server_after_interrupt(monkeypatch)

    assert server.return_value.__exit__.call_count == 1


def _evidence_cli_serves_configured_host(monkeypatch):
    server = Mock()
    monkeypatch.setattr("mock_apis.server.create_server", server)
    monkeypatch.setattr(
        sys, "argv", ["mock_apis", "--host", "evidence", "--port", "48802"]
    )

    runpy.run_module("mock_apis.__main__", run_name="__main__")

    return server


def test_evidence_cli_serves_configured_host_configures_port(monkeypatch):
    server = _evidence_cli_serves_configured_host(monkeypatch)

    assert server.call_args.args == (48802, "evidence")


def test_evidence_cli_serves_configured_host_starts_http_transport(monkeypatch):
    server = _evidence_cli_serves_configured_host(monkeypatch)

    assert server.return_value.run.call_args.kwargs == {"transport": "streamable-http"}


def test_package_entry_point_runs_research(monkeypatch):
    research_main = Mock()
    monkeypatch.setattr("src.views.research.main", research_main)

    runpy.run_module("src.__main__", run_name="__main__")

    research_main.assert_called_once_with()


def _research_cli_prints_report(monkeypatch):
    report = Report.model_validate(
        dict(
            premises_id="D17",
            as_of="2026-11-11",
            evidence=[],
            summary=dict(
                findings="Pending records",
                evidence_ids=[],
                open_questions=["Inspection?"],
            ),
            missing_documents=[],
        )
    )
    researcher = Mock(return_value=report)
    monkeypatch.setattr("src.agents.enrichment.research.research", researcher)
    monkeypatch.setattr(observability, "configure_tracing", Mock())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "research",
            "--restaurant",
            "Maple Diner",
            "--premises",
            "D17",
            "--as-of",
            "2026-11-11",
        ],
    )

    runpy.run_path(str(VIEWS / "research.py"), run_name="__main__")

    return researcher, report


def test_research_cli_prints_report_passes_restaurant(monkeypatch):
    researcher, _ = _research_cli_prints_report(monkeypatch)

    assert researcher.call_args.args[0].restaurant == "Maple Diner"


def test_research_cli_prints_report_prints_report(monkeypatch, capsys):
    _, report = _research_cli_prints_report(monkeypatch)

    assert json.loads(capsys.readouterr().out) == report.model_dump(mode="json")


def _research_cli_exits_after_provider_failure(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setattr(
        sys, "argv", ["research", "--restaurant", "Diner", "--premises", "D17"]
    )

    stopped = None
    try:
        runpy.run_path(str(VIEWS / "research.py"), run_name="__main__")
    except SystemExit as error:
        stopped = error.code

    return stopped


def test_research_cli_exits_after_provider_failure_exits_with_error(monkeypatch):
    stopped = _research_cli_exits_after_provider_failure(monkeypatch)

    assert stopped == 1


def test_research_cli_exits_after_provider_failure_describes_failure(
    monkeypatch, capsys
):
    _research_cli_exits_after_provider_failure(monkeypatch)

    assert "Enrichment failed" in capsys.readouterr().err


def _review_models_configure_independent_reviewers(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    factory = Mock()
    monkeypatch.setattr("src.providers.review_models.OpenRouter", factory)

    models = review_models()

    return models, factory


def test_review_models_configure_independent_reviewers_uses_distinct_clients(
    monkeypatch,
):
    models, _ = _review_models_configure_independent_reviewers(monkeypatch)

    assert models.scoring is models.intake


def test_review_models_configure_independent_reviewers_passes_model_configuration(
    monkeypatch,
):
    _, factory = _review_models_configure_independent_reviewers(monkeypatch)

    assert [call.args for call in factory.call_args_list] == [
        ("fixture", "anthropic/claude-sonnet-5.5"),
        ("fixture", "openai/gpt-6.2-sol"),
    ]


RETRY_LIMIT_CASES = [([], 2), (["--max-retries", "0"], 1), (["--max-retries", "3"], 4)]
RETRY_LIMIT_IDS = ["default", "no-retries", "three-retries"]


@pytest.mark.parametrize(
    "flags", [flags for flags, _ in RETRY_LIMIT_CASES], ids=RETRY_LIMIT_IDS
)
def test_research_cli_applies_retry_limit_raises_timeouterror(monkeypatch, flags):
    call = Mock(side_effect=TimeoutError("offline"))

    def offline_research(*_args):
        return with_retries(call, (TimeoutError,))

    monkeypatch.setattr("src.agents.enrichment.research.research", offline_research)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(
        sys, "argv", ["research", "--restaurant", "Diner", "--premises", "D17", *flags]
    )

    with pytest.raises(TimeoutError, match="offline"):
        runpy.run_path(str(VIEWS / "research.py"), run_name="__main__")


@pytest.mark.parametrize(("flags", "attempts"), RETRY_LIMIT_CASES, ids=RETRY_LIMIT_IDS)
def test_research_cli_applies_retry_limit(monkeypatch, flags, attempts):
    call = Mock(side_effect=TimeoutError("offline"))

    def offline_research(*_args):
        return with_retries(call, (TimeoutError,))

    monkeypatch.setattr("src.agents.enrichment.research.research", offline_research)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(
        sys, "argv", ["research", "--restaurant", "Diner", "--premises", "D17", *flags]
    )

    with suppress(TimeoutError):
        runpy.run_path(str(VIEWS / "research.py"), run_name="__main__")

    assert call.call_count == attempts


def _review_cli_rejects_invalid_limits(monkeypatch, flag, value):
    monkeypatch.setattr(
        sys, "argv", ["review", "--as-of", "2026-11-11", "case.txt", flag, value]
    )

    stopped = None
    try:
        runpy.run_path(str(VIEWS / "review.py"), run_name="__main__")
    except SystemExit as error:
        stopped = error.code

    return stopped


INVALID_LIMIT_CASES = [
    ("--max-retries", "-1", "at least 0"),
    ("--max-scoring-turns", "0", "at least 1"),
    ("--max-recommendation-rounds", "abc", "must be an integer"),
]
INVALID_LIMIT_IDS = [
    "negative-retries",
    "zero-scoring-turns",
    "noninteger-review-rounds",
]


@pytest.mark.parametrize(
    ("flag", "value"),
    [(flag, value) for flag, value, _ in INVALID_LIMIT_CASES],
    ids=INVALID_LIMIT_IDS,
)
def test_review_cli_rejects_invalid_limits_exits_with_usage_error(
    monkeypatch, flag, value
):
    stopped = _review_cli_rejects_invalid_limits(monkeypatch, flag, value)

    assert stopped == 2


@pytest.mark.parametrize(
    ("flag", "value", "message"), INVALID_LIMIT_CASES, ids=INVALID_LIMIT_IDS
)
def test_review_cli_rejects_invalid_limits_describes_invalid_limit(
    monkeypatch, capsys, flag, value, message
):
    _review_cli_rejects_invalid_limits(monkeypatch, flag, value)

    assert message in capsys.readouterr().err


def test_web_cli_closes_server_after_interrupt_initializes_tables(monkeypatch):
    _, _, init_db = _web_cli_closes_server_after_interrupt(monkeypatch)

    assert init_db.call_count == 1
