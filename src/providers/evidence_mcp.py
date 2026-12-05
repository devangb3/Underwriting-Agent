"""Own a Streamable HTTP client session for one synchronous underwriting investigation."""

from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from contextlib import ExitStack, asynccontextmanager, closing, contextmanager, suppress
from datetime import timedelta
from os import getenv

import httpx
from anyio import BrokenResourceError, ClosedResourceError, EndOfStream, fail_after
from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent

from src.models.evidence_gateway import EvidenceError, ToolArgumentError
from src.retry import CaseDeadlineExceeded, case_timeout, with_retries

EvidenceClientError = EvidenceError


class TransientEvidenceError(RuntimeError):
    """An evidence transport operation can be attempted again."""


def _transient(exc: Exception) -> bool:
    if isinstance(exc, ExceptionGroup):
        return all(_transient(nested) for nested in exc.exceptions)
    return isinstance(
        exc,
        (
            OSError,
            httpx.TransportError,
            BrokenResourceError,
            ClosedResourceError,
            EndOfStream,
        ),
    ) and not isinstance(exc, CaseDeadlineExceeded)


@asynccontextmanager
async def _connect(url: str) -> AsyncGenerator[ClientSession, None]:
    timeout = case_timeout(10)
    async with (
        httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5))
        ) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(
            read, write, read_timeout_seconds=timedelta(seconds=timeout)
        ) as session,
    ):
        with fail_after(case_timeout(timeout)):
            await session.initialize()
        yield session


class EvidenceClient:
    def __init__(
        self, url: str, portal: BlockingPortal, connections: ExitStack
    ) -> None:
        self.url = url
        self.portal = portal
        self.connections = connections
        self.session: ClientSession | None = None

    def _request[T](
        self, operation: str, invoke: Callable[[ClientSession], Awaitable[T]]
    ) -> T:
        attempts = 0

        async def invoke_bounded(session: ClientSession) -> T:
            with fail_after(case_timeout(10)):
                return await invoke(session)

        def request() -> T:
            nonlocal attempts
            attempts += 1
            try:
                if self.session is None:
                    self.session = self.connections.enter_context(
                        self.portal.wrap_async_context_manager(_connect(self.url))
                    )
                return self.portal.call(invoke_bounded, self.session)
            except Exception as exc:
                # SDK transport failures can arrive as task-group exceptions.
                self.session = None
                with suppress(Exception):
                    self.connections.close()
                if _transient(exc):
                    raise TransientEvidenceError from exc
                raise

        try:
            return with_retries(request, (TransientEvidenceError,))
        except TransientEvidenceError as error:
            raise EvidenceClientError(
                f"{operation} unavailable. Attempts made: {attempts}."
            ) from error

    def tools(self) -> list[dict[str, object]]:
        result = self._request("list_tools", lambda session: session.list_tools())
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.inputSchema,
                },
            }
            for tool in result.tools
        ]

    def call(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
        result = self._request(tool, lambda session: session.call_tool(tool, arguments))
        if result.isError:
            message = " ".join(
                block.text for block in result.content if isinstance(block, TextContent)
            )
            raise ToolArgumentError(f"{tool}: {message}")
        if result.structuredContent is None:
            raise EvidenceClientError(f"{tool} returned no structured evidence.")
        return result.structuredContent


@contextmanager
def evidence_client() -> Generator[EvidenceClient, None, None]:
    url = getenv("EVIDENCE_MCP_URL", "http://127.0.0.1:48801/mcp")
    with start_blocking_portal() as portal, closing(ExitStack()) as connections:
        yield EvidenceClient(url, portal, connections)
