FROM python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
WORKDIR /app
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends bash sqlite3 tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.lock /tmp/requirements.lock
RUN pip install --disable-pip-version-check --no-deps -r /tmp/requirements.lock && pip check && rm /tmp/requirements.lock
RUN useradd -m -u 1000 -s /bin/bash bench && mkdir -p /logs/verifier /app/data && chown bench:bench /logs/verifier /app/data
COPY --chown=bench:bench workspace /app/workspace
USER bench
CMD ["bash"]
