FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 fonts-dejavu-core && useradd -m labmate
COPY uv.lock pyproject.toml README.md ./
COPY src/ src/
COPY skills/ skills/
RUN uv sync --locked --no-dev && mkdir -p courses runs .labmate && chown labmate:labmate courses runs .labmate
COPY examples/ examples/
COPY evals/ evals/
COPY --from=ui /ui/dist/ frontend/dist/
ENV PYTHONUTF8=1 PATH="/app/.venv/bin:$PATH"
USER labmate
HEALTHCHECK --interval=30s --timeout=5s --start-period=35s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=3)"
CMD ["uvicorn","labmate.api.app:create_app","--factory","--host","0.0.0.0","--port","8000","--workers","1","--no-access-log"]
