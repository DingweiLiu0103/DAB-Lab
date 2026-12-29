FROM node:24-bookworm-slim AS assistant
WORKDIR /opt/dataforge/agent-runtime
COPY agent-runtime/package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
COPY agent-runtime/worker.mjs agent-runtime/THIRD_PARTY_NOTICES.txt ./

FROM node:24-bookworm-slim AS terminal
WORKDIR /opt/dataforge/ops-ui
COPY ops-ui/package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.12-slim

ENV PYTHONUTF8=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATAFORGE_DEFAULT_DATA_DIR=/var/lib/dab \
    DATAFORGE_DEFAULT_KEY_DIR=/var/lib/dab-keys

WORKDIR /opt/dataforge
RUN ln -s /opt/dataforge /opt/dab
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check \
    && groupadd --gid 10001 dataforge \
    && useradd --uid 10001 --gid dataforge --no-create-home --home-dir /var/lib/dab --shell /usr/sbin/nologin dataforge \
    && install -d -m 0700 -o dataforge -g dataforge /var/lib/dab /var/lib/dab-keys /var/lib/dab-training

COPY --from=assistant /usr/local/bin/node /usr/local/bin/node
COPY --from=assistant /opt/dataforge/agent-runtime/ agent-runtime/
RUN echo '{"type":"check"}' | node --permission --allow-fs-read=/opt/dataforge/agent-runtime agent-runtime/worker.mjs

COPY dataforge/ dataforge/
COPY dab/__init__.py dab/
COPY static/ static/
COPY official/ official/
COPY provision/ provision/
COPY docs/selection-rules.json docs/
COPY docs/examples/ docs/examples/
COPY --from=terminal /opt/dataforge/ops-ui/ ops-ui/
COPY ops-ui/terminal.html ops-ui/
RUN install -d -o 10001 -g 10001 -m 0700 /run/dab-ops
COPY start.py official_dab.py check_report.py offline_report.py verify_report.py LICENSE ./

USER 10001:10001
EXPOSE 8770
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:' + os.getenv('DATAFORGE_PORT', os.getenv('DAB_PORT', '8770')) + '/healthz', timeout=3).close()"]

ENTRYPOINT ["python", "start.py", "--container"]
