import json
import runpy
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

VIEWS = Path(__file__).resolve().parents[1] / "src" / "views"


def test_batch_cli_explains_missing_credentials(monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["review", "--as-of", "2026-11-11", "case.txt"])

    with pytest.raises(SystemExit) as exit_status:
        runpy.run_path(str(VIEWS / "review.py"), run_name="__main__")

    assert (
        exit_status.value.code,
        "OPENROUTER_API_KEY" in capsys.readouterr().err,
    ) == (2, True)


def test_web_cli_closes_server_after_interrupt(monkeypatch):
    import http.server

    from src import observability

    server = MagicMock()
    running = server.return_value.__enter__.return_value
    running.server_port = 7788
    running.serve_forever.side_effect = KeyboardInterrupt
    monkeypatch.setattr(http.server, "ThreadingHTTPServer", server)
    monkeypatch.setattr(observability, "configure_tracing", Mock())
    monkeypatch.setattr(sys, "argv", ["web", "--port", "7788"])

    runpy.run_path(str(VIEWS / "web.py"), run_name="__main__")

    assert (
        server.call_args.args[0],
        running.serve_forever.call_count,
        server.return_value.__exit__.call_count,
    ) == (("127.0.0.1", 7788), 1, 1)


def test_evidence_cli_serves_configured_host(monkeypatch):
    server = Mock()
    monkeypatch.setattr("mock_apis.server.create_server", server)
    monkeypatch.setattr(
        sys, "argv", ["mock_apis", "--host", "evidence", "--port", "48802"]
    )

    runpy.run_module("mock_apis.__main__", run_name="__main__")

    assert (server.call_args.args, server.return_value.run.call_args.kwargs) == (
        (48802, "evidence"),
        {"transport": "streamable-http"},
    )


def test_package_entry_point_runs_research(monkeypatch):
    research_main = Mock()
    monkeypatch.setattr("src.views.research.main", research_main)

    runpy.run_module("src.__main__", run_name="__main__")

    research_main.assert_called_once_with()


def test_research_cli_prints_report(monkeypatch, capsys):
    from src import observability
    from src.agents.enrichment.models import Report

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

    assert (
        researcher.call_args.args[0].restaurant,
        json.loads(capsys.readouterr().out),
    ) == ("Maple Diner", report.model_dump(mode="json"))


def test_research_cli_exits_after_provider_failure(monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setattr(
        sys, "argv", ["research", "--restaurant", "Diner", "--premises", "D17"]
    )

    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(VIEWS / "research.py"), run_name="__main__")

    assert (stopped.value.code, "Enrichment failed" in capsys.readouterr().err) == (
        1,
        True,
    )


def test_review_models_configure_independent_reviewers(monkeypatch):
    from src.providers.review_models import review_models

    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    factory = Mock()
    monkeypatch.setattr("src.providers.review_models.OpenRouter", factory)

    models = review_models()

    assert (
        models.scoring is models.intake,
        [call.args for call in factory.call_args_list],
    ) == (
        True,
        [("fixture", "anthropic/claude-sonnet-5.5"), ("fixture", "openai/gpt-6.2-sol")],
    )


@pytest.mark.parametrize(
    ("flags", "attempts"),
    [([], 2), (["--max-retries", "0"], 1), (["--max-retries", "3"], 4)],
)
def test_research_cli_applies_retry_limit(monkeypatch, flags, attempts):
    from src.retry import with_retries

    call = Mock(side_effect=TimeoutError("offline"))

    def offline_research(*args):
        return with_retries(call, (TimeoutError,))

    monkeypatch.setattr("src.agents.enrichment.research.research", offline_research)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(
        sys, "argv", ["research", "--restaurant", "Diner", "--premises", "D17", *flags]
    )

    with pytest.raises(TimeoutError, match="offline"):
        runpy.run_path(str(VIEWS / "research.py"), run_name="__main__")

    assert call.call_count == attempts


@pytest.mark.parametrize(
    ("flag", "value", "message"),
    [
        ("--max-retries", "-1", "at least 0"),
        ("--max-scoring-turns", "0", "at least 1"),
        ("--max-recommendation-rounds", "abc", "must be an integer"),
    ],
)
def test_review_cli_rejects_invalid_limits(monkeypatch, capsys, flag, value, message):
    monkeypatch.setattr(
        sys, "argv", ["review", "--as-of", "2026-11-11", "case.txt", flag, value]
    )

    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(VIEWS / "review.py"), run_name="__main__")

    assert (stopped.value.code, message in capsys.readouterr().err) == (2, True)
