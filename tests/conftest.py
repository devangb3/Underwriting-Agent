from collections.abc import Iterator
from socket import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn

from mock_apis.server import create_server
from src.providers.evidence_mcp import (
    EvidenceClient,
    evidence_client,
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
                assert thread.is_alive() and monotonic() <= deadline, (
                    "Test MCP server did not start"
                )
                sleep(0.01)
            env.setenv("EVIDENCE_MCP_URL", f"http://127.0.0.1:{port}/mcp")
            with evidence_client() as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(timeout=5)
