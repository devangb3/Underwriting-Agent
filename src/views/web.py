"""Serve the local intake workspace and its JSON endpoint."""

import json
from argparse import ArgumentParser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from src.agents.intake.errors import IntakeError, OutsideIntakeScope
from src.agents.intake.interview import advance_intake
from src.controllers.handoff import handoff
from src.controllers.pipeline import run_review
from src.models.language_model import ModelError
from src.models.review import Review
from src.models.review_queue import ReviewConflict, ReviewQueue
from src.observability import configure_tracing, log_failure
from src.providers.openrouter import OpenRouter
from src.providers.review_models import review_models
from src.views.cli_limits import LIMITS, parse_with_limits
from src.views.intake_request import MAX_REQUEST_BYTES, parse_request, parse_review

ASSET_ROOT = Path(__file__).resolve().parents[2] / "view"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/intake.js": ("intake.js", "text/javascript"),
}


class IntakeHandler(BaseHTTPRequestHandler):
    timeout = 40
    _response_started = False

    def do_GET(self) -> None:
        asset = ASSETS.get(self.path)
        if asset is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        filename, media_type = asset
        self._send(HTTPStatus.OK, media_type, (ASSET_ROOT / filename).read_bytes())

    def do_POST(self) -> None:
        request_id = str(uuid4())
        self._response_started = False
        try:
            self._post(request_id)
        except ConnectionError:
            return
        except ReviewConflict as exc:
            self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except TimeoutError as exc:
            log_failure("request timeout", exc, request_id)
            if self._response_started:
                self.close_connection = True
                return
            self._json(
                HTTPStatus.REQUEST_TIMEOUT,
                {"error": "The request timed out.", "request_id": request_id},
            )
        except Exception as exc:
            log_failure("web request", exc, request_id)
            if self._response_started:
                self.close_connection = True
                return
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "error": "The request could not be completed.",
                    "request_id": request_id,
                },
            )

    def _post(self, request_id: str) -> None:
        if self.path not in {"/api/intake", "/api/review"}:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        port = cast(ThreadingHTTPServer, self.server).server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in hosts or (
            origin is not None and origin not in {f"http://{host}" for host in hosts}
        ):
            self._json(
                HTTPStatus.FORBIDDEN, {"error": "Open the local intake workspace."}
            )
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
            self._review(body, request_id)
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
            log_failure("model request", error, request_id)
            self._json(
                HTTPStatus.BAD_GATEWAY,
                {"error": "The model is unavailable.", "request_id": request_id},
            )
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

    def _review(self, body: object, request_id: str) -> None:
        try:
            application, cutoff, repair_status = parse_review(body)
        except IntakeError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        key = self.headers.get("Idempotency-Key")
        try:
            case_id = request_id if key is None else str(UUID(key))
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Use a valid review ID."})
            return

        submission = (
            {"draft": body["draft"], "as_of": cutoff.isoformat()}
            if isinstance(body, dict)
            else {}
        )
        previous = None
        try:
            previous = ReviewQueue.from_env().find(case_id, submission)
        except ReviewConflict:
            raise
        except Exception as exc:
            log_failure("read reviewer inbox", exc, case_id)
        if previous is not None:
            self._json(HTTPStatus.OK, previous.model_dump(mode="json"))
            return
        try:
            models = review_models()
        except Exception as exc:
            log_failure("initialize review models", exc, case_id)
            review = Review(
                case_id=case_id,
                as_of=cutoff,
                escalation="The review models are unavailable.",
                failed_stage="enrichment",
                reason_code="model_unavailable"
                if isinstance(exc, ModelError)
                else "unexpected_error",
            )
        else:
            review = run_review(
                application,
                cutoff,
                models,
                repair_status=repair_status,
                case_id=case_id,
            )
        review = handoff(review, submission)
        self._json(HTTPStatus.OK, review.model_dump(mode="json"))

    def _json(self, status: HTTPStatus, data: dict[str, object]) -> None:
        self._send(status, "application/json", json.dumps(data).encode("utf-8"))

    def _send(self, status: HTTPStatus, media_type: str, data: bytes) -> None:
        self._response_started = True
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
    with parse_with_limits(parser, *LIMITS) as args:
        with ThreadingHTTPServer((args.host, args.port), IntakeHandler) as server:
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
