"""Register the evidence tools on a Streamable HTTP server."""

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from mock_apis.records import inspections, list_premises, loss_runs, service_records


def create_server(port: int = 48801, host: str = "127.0.0.1") -> FastMCP:
    # Keep the SDK's loopback policy for local runs and trust the service name in Compose.
    security = None
    if host != "127.0.0.1":
        security = TransportSecuritySettings(allowed_hosts=[f"{host}:{port}"])
    server = FastMCP(
        "Underwriting evidence", host=host, port=port, transport_security=security
    )
    for tool in (list_premises, inspections, service_records, loss_runs):
        server.add_tool(tool)
    return server
