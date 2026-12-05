FROM python:3.12-slim AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --python /usr/local/bin/python

FROM python:3.12-slim
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=dependencies /app/.venv .venv
COPY src src
COPY mock_apis mock_apis
COPY view view
COPY examples/risk_scoring examples/risk_scoring
RUN install -d -m 0700 -o 10001 -g 10001 /app/data/intake
USER 10001:10001
EXPOSE 48763
CMD ["sh", "-c", "python -m mock_apis & exec python -m src.views.web --host 0.0.0.0"]
