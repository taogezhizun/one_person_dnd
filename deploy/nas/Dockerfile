FROM python:3.12-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY pyproject.toml README.md LICENSE THIRD_PARTY_NOTICES.md ./
COPY LICENSES/ ./LICENSES/
COPY src/one_person_dnd/ ./src/one_person_dnd/
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DND_DATA_DIR=/data \
    DND_CONFIG_PATH=/data/api_config.ini
RUN groupadd --gid 10001 dnd \
    && useradd --uid 10001 --gid dnd --no-create-home --home-dir /data dnd \
    && mkdir /data /app \
    && chown dnd:dnd /data /app
COPY --from=builder /wheels/ /wheels/
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels /wheels/one_person_dnd-*.whl \
    && rm -rf /wheels
COPY --chmod=0555 deploy/nas/entrypoint.sh /usr/local/bin/dnd-nas-entrypoint
WORKDIR /app
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3); assert r.status == 200 and r.read() == b'ok'"]
ENTRYPOINT ["/usr/local/bin/dnd-nas-entrypoint"]
