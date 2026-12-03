"""Register the evidence tools on a loopback Streamable HTTP server."""

from mcp.server.fastmcp import FastMCP

from mock_apis.records import inspections, list_premises, loss_runs, service_records


def create_server(port: int = 48801) -> FastMCP:
    server = FastMCP("Underwriting evidence", host="127.0.0.1", port=port)
    for tool in (list_premises, inspections, service_records, loss_runs):
        server.add_tool(tool)
    return server
