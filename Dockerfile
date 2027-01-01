# syntax=docker/dockerfile:1

# ---- Builder stage: the dependencies, in a virtualenv of their own ----
FROM python:3.12-alpine AS builder

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Self-contained virtualenv we can copy wholesale into the runtime stage.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Exactly the versions and hashes in uv.lock; `--locked` fails the build if the
# lock is out of step with pyproject.toml. uv goes into the system Python, not
# /opt/venv, so it does not ship. Every dependency has a wheel for Alpine or is
# pure Python, so no compiler is installed.
ARG UV_VERSION=0.11.32
COPY pyproject.toml uv.lock ./
RUN /usr/local/bin/python -m pip install --no-cache-dir "uv==${UV_VERSION}" && \
    uv export --locked --no-dev --no-emit-project --format requirements.txt \
        -o /tmp/requirements.txt && \
    pip install --no-cache-dir --no-deps --require-hashes -r /tmp/requirements.txt

# ---- Runtime stage: the virtualenv and the app source ----
FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORTFOLIO_DATA_DIR=/app/data
ENV PATH="/opt/venv/bin:$PATH"
# Not left to the working directory: Synology's Container Manager may start the
# process in "/".
ENV PYTHONPATH=/app/src

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app

COPY src ./src
COPY docker ./docker

# Fixed ids, so that the PUID/PGID defaults and `chown` advice are stable. The
# source stays root's (read-only to the app); only /app/data is the app user's.
RUN addgroup -S -g 101 appgroup && \
    adduser -S -D -H -u 100 -G appgroup appuser && \
    mkdir -p /app/data && \
    chown appuser:appgroup /app/data

VOLUME ["/app/data"]

WORKDIR /app/src

EXPOSE 7171

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:7171/healthz || exit 1

# Starts as root, gives /app/data to PUID:PGID (default 100:101), then drops
# root before running CMD. With `docker run --user`, it runs CMD directly.
ENTRYPOINT ["python", "/app/docker/entrypoint.py"]

# The address is fixed here: PORTFOLIO_PORT does not apply in the container.
# Publish another host port instead. Without PORTFOLIO_ALLOW_REMOTE=true, what
# comes through a published port is refused.
CMD ["waitress-serve", "--host=0.0.0.0", "--port=7171", "--inbuf-overflow=12582912", "--call", "main:app_from_env"]
