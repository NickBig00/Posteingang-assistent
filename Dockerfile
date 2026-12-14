# Container image of the application (ROADMAP_pilot P4, docs/DEPLOYMENT.md).
# Contains code, migrations, prompts and the industry profiles - no tests, no sample data,
# no secrets. Customer data lives in volumes: /data (database, files) and /profiles (brand).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir uv==0.11.32 \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app

# Dependencies first (cached as long as the lock file does not change).
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY prompts ./prompts
COPY profiles ./profiles
COPY app ./app

RUN mkdir -p /data/raw /profiles && chown -R app:app /data

# Production defaults inside the container; the rest comes from the environment file.
ENV APP_ENV=production \
    DATABASE_URL=sqlite:////data/posteingang.db \
    STORAGE_DIR=/data/raw \
    BRAND_PROFILES_DIR=/profiles \
    POSTEINGANG_NO_DOTENV=1

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health', timeout=4).status == 200 else 1)"]

# The port is only reachable inside the compose network (behind Caddy), so the forwarded
# headers of the proxy may be trusted. No access log: it would contain client IP addresses.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--no-access-log"]
