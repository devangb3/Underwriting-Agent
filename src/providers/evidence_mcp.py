"""Own a Streamable HTTP client session for one synchronous underwriting investigation."""

from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from contextlib import ExitStack, asynccontextmanager, closing, contextmanager, suppress
from datetime import timedelta
from os import getenv

import httpx
from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent

from src import config
from src.models.evidence_gateway import EvidenceError, ToolArgumentError
from src.retry import with_retries

EvidenceClientError = EvidenceError


@asynccontextmanager
async def _connect(url: str) -> AsyncGenerator[ClientSession, None]:
    async with (
        httpx.AsyncClient(timeout=httpx.Timeout(300, connect=5)) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(
            read, write, read_timeout_seconds=timedelta(seconds=10)
        ) as session,
    ):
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
        def request() -> T:
            try:
                if self.session is None:
                    self.session = self.connections.enter_context(
                        self.portal.wrap_async_context_manager(_connect(self.url))
                    )
                return self.portal.call(invoke, self.session)
            except Exception:
                # SDK transport failures can arrive as task-group exceptions.
                self.session = None
                with suppress(Exception):
                    self.connections.close()
                raise

        try:
            return with_retries(request, (Exception,))
        except Exception as error:
            raise EvidenceClientError(
                f"{operation} unavailable. Attempts made: {config.MAX_RETRIES + 1}."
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
