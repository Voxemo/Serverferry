FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/srv/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
# Offered to servers that cannot download crane themselves.
ENV CRANE_BUNDLE_DIR=/opt/crane
COPY . .
RUN python scripts/fetch_crane.py
RUN useradd --system --uid 10001 app
USER app
EXPOSE 8800
# One worker on purpose: SSH connections, passwords and locks live in this process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8800", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
