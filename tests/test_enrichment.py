import json
from datetime import date
from unittest.mock import Mock

import pytest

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


@pytest.mark.parametrize("retries", [0, 1, 3])
def test_unavailable_source_retries_then_escalates(
    monkeypatch: pytest.MonkeyPatch,
    retries: int,
) -> None:
    monkeypatch.setattr("src.config.MAX_RETRIES", retries)
    transport = Mock(side_effect=TimeoutError)
    monkeypatch.setattr("src.providers.evidence_mcp._connect", transport)

    with (
        evidence_client() as client,
        pytest.raises(EvidenceClientError, match=f"Attempts made: {retries + 1}"),
    ):
        client.call("list_premises", {})

    assert transport.call_count == retries + 1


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
        case.finish(summary)


def test_invalid_premises_directory():
    with pytest.raises(ResearchError, match="Invalid premises directory"):
        resolve(DINER, {"records": [{}]})


@pytest.mark.parametrize(
    ("tool", "arguments", "error"),
    [
        ("inspections", "[]", "JSON object"),
        ("unknown", "{}", "Unknown evidence tool"),
        ("inspections", "{}", "Identify the applicant"),
    ],
)
def test_investigation_checks_tool_requests(tool, arguments, error):
    case = Investigation(DINER, EARLY, Mock())
    call = tool_call("lookup", tool)
    call.function.arguments = arguments

    with pytest.raises(EvidenceClientError, match=error):
        case.execute(call)


def test_investigation_checks_loss_scope(services):
    case = Investigation(DINER, EARLY, services)
    case.execute(tool_call("site", "list_premises"))
    call = tool_call(
        "loss",
        "loss_runs",
        premises_id="D17",
        as_of=EARLY.isoformat(),
        insured_id="INS-B12",
    )

    with pytest.raises(EvidenceClientError, match="matched insured"):
        case.execute(call)


@pytest.mark.parametrize(
    ("documents", "citations", "error"),
    [
        ([], [], "Verify the premises"),
        ([("inspections", "I41")], ["I41"], "outstanding evidence gaps"),
        (
            [("inspections", "I41"), ("service_records", "W21")],
            ["I41"],
            "from service-records",
        ),
    ],
)
def test_summary_requires_supported_findings(services, documents, citations, error):
    case = Investigation(DINER, EARLY, services)
    case.execute(tool_call("site", "list_premises"))
    for tool, doc in documents:
        case.execute(
            tool_call(
                doc,
                tool,
                premises_id="D17",
                as_of=EARLY.isoformat(),
                document_ids=[doc],
            )
        )
    summary = json.dumps(
        dict(findings="Verified records", evidence_ids=citations, open_questions=[])
    )

    with pytest.raises(ValueError, match=error):
        case.finish(summary)


@pytest.mark.parametrize(
    ("source", "params", "change"),
    [
        ("inspections", {}, {"available_at": "2027-01-01"}),
        ("inspections", {}, {"references": ["invalid"]}),
        ("inspections", {}, {"system_id": None}),
        ("inspections", {"catalog": True}, {"title": None}),
        ("loss-runs", {}, {"insured_id": "wrong"}),
    ],
)
def test_provider_record_validation(source, params, change):
    site = Premises(
        id="D17", restaurant="Maple Diner", insured_id="INS-D17", address="17 Main"
    )
    row = {
        "id": "I41",
        "available_at": EARLY.isoformat(),
        "performed_at": EARLY.isoformat(),
        "system_id": "F1",
        **change,
    }
    response: Message = dict(
        provider=source,
        premises_id=site.id,
        fixture_version="1",
        as_of=EARLY,
        records=[row],
    )

    with pytest.raises(ResearchError, match="Invalid evidence"):
        validate_evidence(source, site, EARLY, params, response)


@pytest.mark.parametrize("catalog", [True, False])
def test_matching_loss_run_is_accepted(services, catalog):
    case = Investigation(DINER, EARLY, services)
    case.execute(tool_call("site", "list_premises"))
    call = tool_call(
        "history",
        "loss_runs",
        premises_id="D17",
        insured_id="INS-D17",
        as_of=EARLY.isoformat(),
        covered_from="2023-11-01",
        covered_through="2026-10-31",
        catalog=catalog,
        document_ids=["L08"],
    )

    result = Evidence.model_validate(case.execute(call))

    assert [row["id"] for row in result.records] == ["L08"]


def test_provider_response_must_match_requested_site():
    site = Premises(
        id="D17", restaurant="Maple Diner", insured_id="INS-D17", address="17 Main"
    )
    response: Message = dict(
        provider="inspections",
        premises_id="B12",
        fixture_version="1",
        as_of=EARLY,
        records=[],
    )

    with pytest.raises(ResearchError, match="Invalid evidence"):
        validate_evidence("inspections", site, EARLY, {}, response)


def research_turn(*calls, content=None):
    return ToolTurn.model_validate(
        dict(
            message=dict(role="assistant", tool_calls=calls, content=content),
            model="fixture",
            usage=dict(prompt_tokens=1, completion_tokens=1),
        )
    )


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (research_turn(content="{}"), "could not be validated"),
        (
            research_turn(*[tool_call(str(i), "list_premises") for i in range(65)]),
            "tool call limit",
        ),
        (research_turn(tool_call("unsupported", "unknown")), "turn limit"),
    ],
)
def test_research_bounds_invalid_model_responses(services, reply, error):
    model = Mock()
    model.tool_turn.return_value = reply

    with pytest.raises(ResearchError, match=error):
        research(DINER, EARLY, model)


def test_persistent_research_timeout_is_retried_once(services):
    model = Mock()
    model.tool_turn.side_effect = TimeoutError("offline")

    with pytest.raises(TimeoutError, match="offline"):
        research(DINER, EARLY, model)

    assert model.tool_turn.call_count == 2
