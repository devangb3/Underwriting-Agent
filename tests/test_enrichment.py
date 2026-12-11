import json
from contextlib import suppress
from datetime import date
from unittest.mock import Mock

import pytest

from src import config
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


def _tool_call(identifier: str, tool: str, **arguments: object) -> ToolCall:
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
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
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
            calls = [_tool_call("site", "list_premises")]
        elif "job" not in outputs:
            calls = [
                _tool_call("job", "service_records", **scope, document_ids=["W21"]),
                _tool_call("inspection", "inspections", **scope, document_ids=["I41"]),
            ]
        elif "test" not in outputs:
            ref = outputs["job"]["records"][0]["references"][0].split(":")[1]
            calls = [_tool_call("test", "service_records", **scope, document_ids=[ref])]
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


@pytest.mark.integration
@pytest.mark.usefixtures("services")
@pytest.mark.parametrize(
    ("day", "expected"),
    [(EARLY, ["W21", "I41"]), (date(2026, 11, 12), ["W21", "I41", "S22"])],
    ids=["before-publication", "after-publication"],
)
def test_model_follows_a_returned_reference(day: date, expected: list[str]) -> None:
    model = FixtureModel()

    report = research(DINER, day, model)

    assert report.summary.evidence_ids == expected


@pytest.mark.integration
def test_only_model_requested_tools_execute(services: EvidenceClient) -> None:
    client = Mock(wraps=services)

    research(DINER, EARLY, FixtureModel(), evidence=client)

    assert [c.args[0] for c in client.call.call_args_list] == [
        "list_premises",
        "service_records",
        "inspections",
        "service_records",
    ]


@pytest.mark.integration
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


@pytest.mark.integration
def test_resolution_requires_matching_insured(services: EvidenceClient) -> None:
    application = Application(
        "Other diner", property_details={PropertyField.PREMISES: "D17"}
    )

    with pytest.raises(ResearchError, match="insured name"):
        resolve(application, services.call("list_premises", {}))


SOURCE_RETRY_LIMITS = pytest.mark.parametrize(
    "retries", [0, 1, 3], ids=["no-retries", "one-retry", "three-retries"]
)


@SOURCE_RETRY_LIMITS
def test_unavailable_source_retries_then_escalates_raises_evidenceclienterror(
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


@SOURCE_RETRY_LIMITS
def test_unavailable_source_retries_then_escalates(
    monkeypatch: pytest.MonkeyPatch,
    retries: int,
) -> None:
    monkeypatch.setattr("src.config.MAX_RETRIES", retries)
    transport = Mock(side_effect=TimeoutError)
    monkeypatch.setattr("src.providers.evidence_mcp._connect", transport)

    with (
        evidence_client() as client,
        suppress(EvidenceClientError),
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


@pytest.mark.integration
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


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_missing_attachment_is_reported() -> None:
    report = research(DINER, EARLY, FixtureModel())

    assert report.missing_documents == ["service-records:S22"]


@pytest.mark.integration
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


@pytest.mark.integration
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("release register", ["FR8"]),
        ("unrecordedserial", []),
        ("DE-71", []),
    ],
    ids=["matching-title", "unknown-serial", "other-premises"],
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


@pytest.mark.integration
@pytest.mark.parametrize(
    "args",
    [
        {"as_of": "2026-11-12", "premises_id": "D17"},
        {"as_of": "2026-11-11", "premises_id": "F24"},
    ],
    ids=["different-cutoff", "different-premises"],
)
def test_scope_violation_is_not_dispatched(
    services: EvidenceClient, args: Message
) -> None:
    case = Investigation(DINER, EARLY, services)
    case.execute(_tool_call("site", "list_premises"))

    with pytest.raises(EvidenceClientError, match="matched premises"):
        case.execute(_tool_call("bad", "inspections", **args))


@pytest.mark.integration
def test_summary_rejects_unopened_citation(services: EvidenceClient) -> None:
    case = Investigation(DINER, EARLY, services)
    case.execute(_tool_call("site", "list_premises"))
    case.execute(
        _tool_call(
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
    ids=["nonobject-arguments", "unknown-tool", "unresolved-premises"],
)
def test_investigation_checks_tool_requests(tool, arguments, error):
    case = Investigation(DINER, EARLY, Mock())
    call = _tool_call("lookup", tool)
    call.function.arguments = arguments

    with pytest.raises(EvidenceClientError, match=error):
        case.execute(call)


@pytest.mark.integration
def test_investigation_checks_loss_scope(services):
    case = Investigation(DINER, EARLY, services)
    case.execute(_tool_call("site", "list_premises"))
    call = _tool_call(
        "loss",
        "loss_runs",
        premises_id="D17",
        as_of=EARLY.isoformat(),
        insured_id="INS-B12",
    )

    with pytest.raises(EvidenceClientError, match="matched insured"):
        case.execute(call)


@pytest.mark.integration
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
    ids=["no-premises", "no-gap-disclosure", "uncited-source"],
)
def test_summary_requires_supported_findings(services, documents, citations, error):
    case = Investigation(DINER, EARLY, services)
    case.execute(_tool_call("site", "list_premises"))
    for tool, doc in documents:
        case.execute(
            _tool_call(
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
    ids=[
        "future-record",
        "malformed-reference",
        "missing-system",
        "missing-catalog-title",
        "wrong-insured",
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


@pytest.mark.integration
@pytest.mark.parametrize("catalog", [True, False], ids=["catalog", "full-record"])
def test_matching_loss_run_is_accepted(services, catalog):
    case = Investigation(DINER, EARLY, services)
    case.execute(_tool_call("site", "list_premises"))
    call = _tool_call(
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


def _research_turn(*calls, content=None):
    return ToolTurn.model_validate(
        dict(
            message=dict(role="assistant", tool_calls=calls, content=content),
            model="fixture",
            usage=dict(prompt_tokens=1, completion_tokens=1),
        )
    )


@pytest.mark.integration
@pytest.mark.usefixtures("services")
@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (_research_turn(content="{}"), "could not be validated"),
        (
            _research_turn(*[_tool_call(str(i), "list_premises") for i in range(65)]),
            "tool call limit",
        ),
        (_research_turn(_tool_call("unsupported", "unknown")), "turn limit"),
    ],
    ids=["invalid-summary", "excessive-tool-calls", "unsupported-tool"],
)
def test_research_bounds_invalid_model_responses(reply, error):
    model = Mock()
    model.tool_turn.return_value = reply

    with pytest.raises(ResearchError, match=error):
        research(DINER, EARLY, model)


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_persistent_research_timeout_raises_timeouterror_after_retries():
    model = Mock()
    model.tool_turn.side_effect = TimeoutError("offline")

    with pytest.raises(TimeoutError, match="offline"):
        research(DINER, EARLY, model)


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_persistent_research_timeout_is_retried_up_to_limit():
    model = Mock()
    model.tool_turn.side_effect = TimeoutError("offline")

    with suppress(TimeoutError):
        research(DINER, EARLY, model)

    assert model.tool_turn.call_count == config.MAX_RETRIES + 1


class _FakeEvidenceGateway:
    def __init__(self, responses: dict[str, dict[str, object]]) -> None:
        self._responses = responses

    def tools(self) -> list[dict[str, object]]:
        return [{"type": "function", "function": {"name": "list_premises"}}]

    def call(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
        return self._responses[tool]


class _FailingEvidenceGateway:
    def tools(self) -> list[dict[str, object]]:
        from src.models.evidence_gateway import EvidenceError

        raise EvidenceError("evidence backend offline")

    def call(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
        raise AssertionError("call must not run when tools() fails")


class _ScriptedToolModel:
    def __init__(self, responses: list[ToolTurn | Exception]) -> None:
        self._responses = iter(responses)

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        item = next(self._responses)
        if isinstance(item, Exception):
            raise item
        return item


def _fake_gateway_responses() -> dict[str, dict[str, object]]:
    return {
        "list_premises": {
            "records": [
                {
                    "id": "D17",
                    "restaurant": "Maple Diner",
                    "address": "17 Maple St",
                    "insured_id": "INS-17",
                }
            ]
        },
        "inspections": {
            "fixture_version": "2",
            "premises_id": "D17",
            "as_of": EARLY.isoformat(),
            "provider": "inspections",
            "records": [
                {
                    "id": "I41",
                    "title": "Hood inspection",
                    "available_at": EARLY.isoformat(),
                    "performed_at": EARLY.isoformat(),
                    "system_id": "SYS-1",
                    "references": [],
                }
            ],
        },
    }


def _fake_research_turns() -> list[ToolTurn | Exception]:
    return [
        _research_turn(_tool_call("c1", "list_premises")),
        _research_turn(
            _tool_call(
                "c2",
                "inspections",
                premises_id="D17",
                as_of=EARLY.isoformat(),
                document_ids=["I41"],
            )
        ),
        _research_turn(
            content=json.dumps(
                {
                    "findings": "Reviewed inspection I41.",
                    "evidence_ids": ["I41"],
                    "open_questions": ["Service and loss records not checked."],
                }
            )
        ),
    ]


def test_research_with_injected_gateway_returns_validated_report() -> None:
    gateway = _FakeEvidenceGateway(_fake_gateway_responses())
    model = _ScriptedToolModel(_fake_research_turns())

    report = research(DINER, EARLY, model, evidence=gateway)

    assert report.summary.evidence_ids == ["I41"]


def test_research_with_gateway_error_raises_evidence_error() -> None:
    from src.models.evidence_gateway import EvidenceError

    model = _ScriptedToolModel([])

    with pytest.raises(EvidenceError, match="evidence backend offline"):
        research(DINER, EARLY, model, evidence=_FailingEvidenceGateway())


def test_research_retries_provider_agnostic_model_error_and_recovers() -> None:
    from src.models.language_model import ModelError

    gateway = _FakeEvidenceGateway(_fake_gateway_responses())
    model = _ScriptedToolModel([ModelError("transient"), *_fake_research_turns()])

    report = research(DINER, EARLY, model, evidence=gateway)

    assert report.premises_id == "D17"


def test_premises_id_with_conflicting_suite_requires_clarification():
    from mock_apis.records import list_premises

    application = Application(
        "Juniper Oven Bakery",
        property_details={PropertyField.PREMISES: "Site B12, Suite A"},
    )

    with pytest.raises(ResearchError, match="premises"):
        resolve(application, dict(list_premises()))


def _bakery_loss_summary(services, ids):
    application = Application(
        "Juniper Oven Bakery",
        property_details={PropertyField.PREMISES: "Site B12, Suite B"},
    )
    case = Investigation(application, EARLY, services)
    case.execute(_tool_call("site", "list_premises"))
    case.execute(
        _tool_call(
            "loss",
            "loss_runs",
            premises_id="B12",
            insured_id="INS-B12",
            covered_from="2023-11-01",
            covered_through="2026-10-31",
            as_of=EARLY.isoformat(),
            document_ids=ids,
        )
    )
    summary = json.dumps(
        dict(
            findings="Three claim-free years.",
            evidence_ids=ids,
            open_questions=["Inspection outstanding."],
        )
    )

    return case, summary


@pytest.mark.integration
def test_claim_free_report_without_predecessor_run_is_rejected(services):
    case, summary = _bakery_loss_summary(services, ["BL1"])

    with pytest.raises(ValueError, match="Carrier evidence is missing from 2023-11-01"):
        case.finish(summary)


@pytest.mark.integration
def test_claim_free_report_with_contiguous_carriers_is_accepted(services):
    case, summary = _bakery_loss_summary(services, ["BL1", "BL0"])

    report = case.finish(summary)

    assert report.summary.evidence_ids == ["BL1", "BL0"]
