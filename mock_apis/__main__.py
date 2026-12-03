"""Independent, read-only HTTP sources for the underwriting lab."""

import argparse
import json
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).parent
PORTS = {"inspections": 48801, "service-records": 48802, "loss-runs": 48803}


def handler(source: str) -> type[BaseHTTPRequestHandler]:
    sites = json.loads((ROOT / "premises.json").read_text())
    records = json.loads((ROOT / source / "records.json").read_text())

    class SourceHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if source == "inspections" and url.path == "/v1/premises":
                self.reply(200, sites)
                return
            if url.path != f"/v1/{source}":
                self.reply(404, {"error": "Unknown endpoint"})
                return
            try:
                premises = query["premises_id"][0]
                cutoff = date.fromisoformat(query["as_of"][0]).isoformat()
                if source == "loss-runs":
                    start = date.fromisoformat(query["from"][0]).isoformat()
                    end = date.fromisoformat(query["through"][0]).isoformat()
                    insured = query["insured_id"][0]
                    if start > end or end > cutoff:
                        raise ValueError("Invalid loss period")
            except (KeyError, ValueError):
                self.reply(400, {"error": "Missing or invalid query parameters"})
                return
            if premises not in records:
                self.reply(404, {"error": "Unknown premises"})
                return
            rows = [r for r in records[premises] if r["available_at"] <= cutoff]
            if source == "loss-runs":
                if not any(
                    s["id"] == premises and s["insured_id"] == insured for s in sites
                ):
                    self.reply(404, {"error": "Unknown insured at premises"})
                    return
                rows = [
                    r
                    for r in rows
                    if r["insured_id"] == insured
                    and r["covered_from"] <= end
                    and r["covered_through"] >= start
                ]
            if source == "service-records" and "system_id" in query:
                rows = [r for r in rows if r["system_id"] == query["system_id"][0]]
            if "document_id" in query:
                rows = [r for r in rows if r["id"] in query["document_id"]]
            terms = query.get("q", [""])[0].casefold().split()
            if terms:

                def matches(row: dict[str, object]) -> bool:
                    body = json.dumps(row, ensure_ascii=False).casefold()
                    return all(term in body for term in terms)

                rows = [row for row in rows if matches(row)]
            if query.get("view") == ["catalog"]:
                rows = [
                    {key: r[key] for key in ("id", "title", "available_at")}
                    for r in rows
                    if terms or not r.get("attachment")
                ]
            self.reply(
                200,
                {
                    "provider": source,
                    "fixture_version": "2",
                    "premises_id": premises,
                    "as_of": cutoff,
                    "records": rows,
                },
            )

        def reply(self, status: int, value: object) -> None:
            body = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return SourceHandler


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=PORTS)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    with ThreadingHTTPServer(
        ("127.0.0.1", args.port or PORTS[args.source]), handler(args.source)
    ) as server:
        server.serve_forever()
