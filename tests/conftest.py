from collections.abc import Iterator
from socket import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn

from mock_apis.server import create_server
from src import config
from src.providers.evidence_mcp import (
    EvidenceClient,
    evidence_client,
)


@pytest.fixture(autouse=True)
def _disable_retry_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "RETRY_BACKOFF_SECONDS", 0.0)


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


@pytest.fixture(autouse=True)
def _isolate_reviewer_database(monkeypatch, tmp_path):
    monkeypatch.setenv("UNDERWRITING_REVIEW_DB", str(tmp_path / "reviews.sqlite3"))
