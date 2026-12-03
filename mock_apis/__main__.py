from argparse import ArgumentParser

from mock_apis.server import create_server


def main() -> None:
    parser = ArgumentParser(
        description="Serve the evidence tools over MCP Streamable HTTP."
    )
    parser.add_argument("--port", type=int, default=48801)
    args = parser.parse_args()
    create_server(args.port).run(transport="streamable-http")


if __name__ == "__main__":
    main()
