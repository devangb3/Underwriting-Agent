"""Serve the local intake workspace and its JSON endpoints."""

import json
from argparse import ArgumentParser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import cast

from src.agents.intake.errors import IntakeError, OutsideIntakeScope
from src.agents.intake.interview import advance_intake
from src.controllers.intake_service import IntakeService
from src.controllers.review_query import ReviewQueryService
from src.models.language_model import ModelError
from src.models.workflow import (
    BackpressureError,
    CaseNotFoundError,
    IdempotencyConflictError,
)
from src.observability import configure_tracing
from src.providers.openrouter import OpenRouter
from src.providers.postgres import SqlAlchemyWorkflowStore, create_db_engine, init_db
from src.views.cli_limits import LIMITS, parse_with_limits
from src.views.intake_request import MAX_REQUEST_BYTES, parse_request, parse_review
from src.views.workspace_server import WorkspaceServer

ASSET_ROOT = Path(__file__).resolve().parents[2] / "view"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/intake.js": ("intake.js", "text/javascript"),
}
REVIEWS_PATH = "/api/reviews/"


def _review_path(path: str) -> tuple[str, int | None] | None:
    """Split `/api/reviews/<case_id>[/<version>]` into its case id and version."""
    parts = path.removeprefix(REVIEWS_PATH).split("/")
    if not parts[0] or len(parts) > 2:
        return None
    if len(parts) == 1:
        return parts[0], None
    if not parts[1].isdigit():
        return None
    return parts[0], int(parts[1])


class IntakeHandler(BaseHTTPRequestHandler):
    timeout = 40

    def do_GET(self) -> None:
        if self.path.startswith(REVIEWS_PATH):
            self._review_status()
            return
        asset = ASSETS.get(self.path)
        if asset is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        filename, media_type = asset
        self._send(HTTPStatus.OK, media_type, (ASSET_ROOT / filename).read_bytes())

    def do_POST(self) -> None:
        if self.path not in {"/api/intake", "/api/review"}:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        if not self._local_request():
            return
        if self.headers.get_content_type() != "application/json":
            self._json(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send a JSON request."}
            )
            return

        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= MAX_REQUEST_BYTES:
            self._json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "Send a message or attach a file up to 6 MB."},
            )
            return
        try:
            body: object = json.loads(self.rfile.read(size))
        except (UnicodeError, ValueError, RecursionError):
            self._json(
                HTTPStatus.BAD_REQUEST, {"error": "The intake request is invalid."}
            )
            return

        if self.path == "/api/review":
            self._review(body)
            return
        try:
            request = parse_request(body)
        except IntakeError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return

        try:
            draft, question = advance_intake(
                request.draft,
                request.message,
                OpenRouter.from_env(),
                previous_question=request.previous_question,
                document=request.document,
                document_text=request.document_text,
            )
        except OutsideIntakeScope as error:
            self._json(HTTPStatus.OK, {"scope_notice": str(error)})
            return
        except ModelError as error:
            self._json(HTTPStatus.BAD_GATEWAY, {"error": str(error)})
            return
        except IntakeError:
            self._json(
                HTTPStatus.BAD_GATEWAY,
                {
                    "error": "Intake could not read the claims. Try again or type the details."
                },
            )
            return
        self._json(
            HTTPStatus.OK,
            {
                "draft": asdict(draft),
                "question": asdict(question) if question else None,
            },
        )

    def _local_request(self) -> bool:
        port = self._workspace.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in hosts or (
            origin is not None and origin not in {f"http://{host}" for host in hosts}
        ):
            self._json(
                HTTPStatus.FORBIDDEN, {"error": "Open the local intake workspace."}
            )
            return False
        return True

    @property
    def _workspace(self) -> WorkspaceServer:
        return cast(WorkspaceServer, self.server)

    def _review(self, body: object) -> None:
        try:
            application, cutoff, repair_status = parse_review(body)
        except IntakeError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        key = self.headers.get("Idempotency-Key", "").strip()
        if not key:
            self._json(
                HTTPStatus.BAD_REQUEST, {"error": "Send an Idempotency-Key header."}
            )
            return
        try:
            receipt = self._workspace.intake.submit_application(
                application, cutoff, key, repair_status=repair_status
            )
        except BackpressureError as error:
            self._json(HTTPStatus.TOO_MANY_REQUESTS, {"error": str(error)})
            return
        except IdempotencyConflictError as error:
            self._json(HTTPStatus.CONFLICT, {"error": str(error)})
            return
        self._json(
            HTTPStatus.ACCEPTED,
            {
                "case_id": receipt.case_id,
                "review_version": receipt.review_version,
                "reused": receipt.reused,
                "status_url": f"{REVIEWS_PATH}{receipt.case_id}/{receipt.review_version}",
            },
        )

    def _review_status(self) -> None:
        if not self._local_request():
            return
        target = _review_path(self.path)
        if target is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        case_id, review_version = target
        try:
            progress = self._workspace.reviews.progress(case_id, review_version)
        except CaseNotFoundError as error:
            self._json(HTTPStatus.NOT_FOUND, {"error": str(error)})
            return
        self._json(HTTPStatus.OK, progress.model_dump(mode="json"))

    def _json(self, status: HTTPStatus, data: dict[str, object]) -> None:
        self._send(status, "application/json", json.dumps(data).encode("utf-8"))

    def _send(self, status: HTTPStatus, media_type: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{media_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    configure_tracing()
    parser = ArgumentParser(description="Run the local intake workspace.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=48763)
    parser.add_argument(
        "--max-ready-jobs",
        type=int,
        default=100,
        help="Reject new reviews with 429 once this many stage jobs are waiting.",
    )
    with parse_with_limits(parser, *LIMITS) as args:
        engine = create_db_engine()
        init_db(engine)
        store = SqlAlchemyWorkflowStore(engine)
        intake = IntakeService(store, max_ready_jobs=args.max_ready_jobs)
        address = (args.host, args.port)
        reviews = ReviewQueryService(store)
        with WorkspaceServer(address, IntakeHandler, intake, reviews) as server:
            print(
                f"Intake workspace at http://{args.host}:{server.server_port}",
                flush=True,
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
