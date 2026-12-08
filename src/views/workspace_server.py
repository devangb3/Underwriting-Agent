"""HTTP server that carries the workspace's review services to its request handler."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.controllers.intake_service import IntakeService
from src.controllers.review_query import ReviewQueryService


class WorkspaceServer(ThreadingHTTPServer):
    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        intake: IntakeService,
        reviews: ReviewQueryService,
    ) -> None:
        super().__init__(address, handler)
        self.intake = intake
        self.reviews = reviews
