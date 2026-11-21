# Lemma API image: the FastAPI web process and the job worker share it.
#
#   docker build -t lemma-api api/
#   web:     (default CMD) uvicorn on :8000
#   worker:  docker run ... lemma-api python -m app.worker
#   release: docker run ... lemma-api alembic upgrade head   (fly.toml release_command)
#
# LibreOffice (headless) converts .pptx uploads to PDF in the worker. Fonts are kept to a
# small set: DejaVu (wide Unicode coverage), Liberation, Carlito and Caladea (metric-compatible
# with Arial/Times/Calibri/Cambria, so slide layouts don't reflow), and Lohit Bengali.
# Add more font packages here if real decks show missing glyphs.
#
# The docker CLI is included only so the verifier's DockerSandbox can reach a *remote*
# sandbox daemon through DOCKER_HOST (see docs/DEPLOY.md). Never mount the Docker socket
# into this container.
#
# For reproducible builds, pin the base image by digest: python:3.14-slim@sha256:<digest>.

FROM docker:27.5.1-cli AS docker-cli

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LANG=C.UTF-8 \
    STORAGE_DIR=/data/storage \
    PORT=8000

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-impress \
        fonts-dejavu-core \
        fonts-liberation2 \
        fonts-crosextra-carlito \
        fonts-crosextra-caladea \
        fonts-lohit-beng-bengali \
        tini \
    && rm -rf /var/lib/apt/lists/* \
    && soffice --version

COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker

# Unprivileged user; it owns only the writable data dir.
RUN groupadd --system --gid 10001 lemma \
    && useradd --system --uid 10001 --gid lemma --home-dir /home/lemma --create-home lemma \
    && mkdir -p /data/storage \
    && chown -R lemma:lemma /data

WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
RUN python -m compileall -q app

USER lemma

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=4)" || exit 1

# tini reaps LibreOffice's child processes and forwards SIGTERM (the worker finishes its
# current job, then exits).
ENTRYPOINT ["/usr/bin/tini", "--"]
# WEB_CONCURRENCY (uvicorn reads it) sets the number of web worker processes; default 1.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --proxy-headers --forwarded-allow-ips='*'"]
