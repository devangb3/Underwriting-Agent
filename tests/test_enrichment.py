import json
from collections.abc import Iterator
from datetime import date
from socket import socket
from threading import Thread
from time import monotonic, sleep
from unittest.mock import Mock

import pytest
import uvicorn

from mock_apis.server import create_server
from src.agents.enrichment.investigation import Investigation
from src.agents.enrichment.models import Evidence, Premises
from src.agents.enrichment.research import research
from src.agents.enrichment.sources import (
    SOURCES,
    ResearchError,
    resolve,
    validate_evidence,
)
from src.models.domain import Application, PropertyField
from src.models.tool_chat import Message, ToolCall, ToolTurn
from src.providers.evidence_mcp import (
    EvidenceClient,
    EvidenceClientError,
    evidence_client,
)

EARLY = date(2026, 11, 11)
DINER = Application(
    "Maple Diner", date(2026, 11, 10), property_details={PropertyField.PREMISES: "D17"}
)


@pytest.fixture(scope="module")
def services() -> Iterator[EvidenceClient]:
    with socket() as listener, pytest.MonkeyPatch.context() as env:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        app = create_server(port).streamable_http_app()
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 5
            while not server.started:
                if not thread.is_alive() or monotonic() > deadline:
                    raise RuntimeError("Test MCP server did not start")
                sleep(0.01)
            env.setenv("EVIDENCE_MCP_URL", f"http://127.0.0.1:{port}/mcp")
            with evidence_client() as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def tool_call(identifier: str, tool: str, **arguments: object) -> ToolCall:
    return ToolCall.model_validate(
        {
            "id": identifier,
            "type": "function",
            "function": {"name": tool, "arguments": json.dumps(arguments)},
        }
    )


class FixtureModel:
    """A model that follows the diner's job-card reference and stops on its own."""

    def tool_turn(
        self, messages: list[Message], tools: list[Message], final_schema: Message
    ) -> ToolTurn:
        outputs = {
            m["tool_call_id"]: json.loads(str(m["content"]))
            for m in messages
            if m["role"] == "tool"
        }
        cutoff = json.loads(str(messages[1]["content"]))["as_of"]
        scope = {"premises_id": "D17", "as_of": cutoff}
        content = None
        if not outputs:
            calls = [tool_call("site", "list_premises")]
        elif "job" not in outputs:
            calls = [
                tool_call("job", "service_records", **scope, document_ids=["W21"]),
                tool_call("inspection", "inspections", **scope, document_ids=["I41"]),
            ]
        elif "test" not in outputs:
            ref = outputs["job"]["records"][0]["references"][0].split(":")[1]
            calls = [tool_call("test", "service_records", **scope, document_ids=[ref])]
        else:
            calls = []
            ids = [
                r["id"]
                for key, result in outputs.items()
                if key != "site"
                for r in result["records"]
            ]
            content = json.dumps(
                {
                    "findings": "Reviewed the job and field test evidence.",
                    "evidence_ids": ids,
                    "open_questions": ["Carrier history remains outstanding."],
                }
            )
        return ToolTurn.model_validate(
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": calls,
                    "content": content,
                },
                "model": "fixture",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        )


@pytest.mark.parametrize(
    ("day", "expected"),
    [(EARLY, ["W21", "I41"]), (date(2026, 11, 12), ["W21", "I41", "S22"])],
)
def test_model_follows_a_returned_reference(
    services: EvidenceClient, day: date, expected: list[str]
) -> None:
    model = FixtureModel()

    report = research(DINER, day, model)

    assert report.summary.evidence_ids == expected


def test_only_model_requested_tools_execute(
    services: EvidenceClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import nullcontext

    client = Mock(wraps=services)
    monkeypatch.setattr(
        "src.agents.enrichment.research.evidence_client", lambda: nullcontext(client)
    )

    research(DINER, EARLY, FixtureModel())

    assert [c.args[0] for c in client.call.call_args_list] == [
        "list_premises",
        "service_records",
        "inspections",
        "service_records",
    ]


@pytest.mark.parametrize("source", SOURCES)
def test_provider_rejects_unknown_premises(
    services: EvidenceClient, source: str
) -> None:
    params = {
        "premises_id": "missing",
        "as_of": "2026-11-11",
    }

    if source == "loss-runs":
        params.update(
            insured_id="missing",
            covered_from="2023-11-01",
            covered_through="2026-10-31",
        )

    with pytest.raises(EvidenceClientError, match="Unknown premises"):
        services.call(source.replace("-", "_"), dict(params))


def test_resolution_requires_matching_insured(services: EvidenceClient) -> None:
    application = Application(
        "Other diner", property_details={PropertyField.PREMISES: "D17"}
    )

    with pytest.raises(ResearchError, match="insured name"):
        resolve(application, services.call("list_premises", {}))


def test_unavailable_source_retries_then_escalates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = Mock(side_effect=TimeoutError)
    monkeypatch.setattr("src.providers.evidence_mcp._connect", transport)

    with (
        evidence_client() as client,
        pytest.raises(EvidenceClientError, match="unavailable after two attempts"),
    ):
        client.call("list_premises", {})

    assert transport.call_count == 2


def test_service_lookup_rejects_an_unrequested_document() -> None:
    site = Premises(
        id="D17",
        insured_id="INS-D17",
        address="17 Example Lane",
        restaurant="Maple Diner",
    )
    response: Message = {
        "provider": "service-records",
        "fixture_version": "1",
        "premises_id": "D17",
        "as_of": EARLY.isoformat(),
        "records": [
            {
                "id": "wrong-line",
                "system_id": "F2",
                "performed_at": "2026-11-10",
                "available_at": "2026-11-10",
            }
        ],
    }
    with pytest.raises(ResearchError, match="Invalid evidence from service-records"):
        validate_evidence(
            "service-records", site, EARLY, {"document_ids": ["W21"]}, response
        )


def test_loss_run_rejects_unknown_insured(services: EvidenceClient) -> None:
    params = {
        "premises_id": "D17",
        "insured_id": "INS-B12",
        "as_of": "2026-11-11",
        "covered_from": "2023-11-01",
        "covered_through": "2026-10-31",
    }

    with pytest.raises(EvidenceClientError, match="Unknown insured"):
        services.call("loss_runs", dict(params))


def test_missing_attachment_is_reported(services: EvidenceClient) -> None:
    report = research(DINER, EARLY, FixtureModel())

    assert report.missing_documents == ["service-records:S22"]


def test_catalog_hides_document_bodies(services: EvidenceClient) -> None:
    result = services.call(
        "inspections",
        {"premises_id": "D17", "as_of": EARLY.isoformat(), "catalog": True},
    )

    assert {key for row in Evidence.model_validate(result).records for key in row} == {
        "id",
        "title",
        "available_at",
    }


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("release register", ["FR8"]),
        ("unrecordedserial", []),
        ("DE-71", []),
    ],
)
def test_archive_search_stays_within_premises(
    services: EvidenceClient, query: str, expected: list[str]
) -> None:
    result = services.call(
        "inspections",
        {
            "premises_id": "F24",
            "as_of": EARLY.isoformat(),
            "catalog": True,
            "query": query,
        },
    )

    assert [row["id"] for row in Evidence.model_validate(result).records] == expected


@pytest.mark.parametrize(
    "args",
    [
        {"as_of": "2026-11-12", "premises_id": "D17"},
        {"as_of": "2026-11-11", "premises_id": "F24"},
    ],
)
def test_scope_violation_is_not_dispatched(
    services: EvidenceClient, args: Message
) -> None:
    case = Investigation(DINER, EARLY, services)
    case.execute(tool_call("site", "list_premises"))

    with pytest.raises(EvidenceClientError, match="matched premises"):
        case.execute(tool_call("bad", "inspections", **args))


def test_summary_rejects_unopened_citation(services: EvidenceClient) -> None:
    case = Investigation(DINER, EARLY, services)
    case.execute(tool_call("site", "list_premises"))
    case.execute(
        tool_call(
            "job",
            "service_records",
            premises_id="D17",
            as_of=EARLY.isoformat(),
            document_ids=["W21"],
        )
    )
    summary = json.dumps(
        {"findings": "Passed", "evidence_ids": ["S22"], "open_questions": []}
    )

    with pytest.raises(ValueError, match="opened documents"):
        case.finish(summary, [])
