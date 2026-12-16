# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS base
# The Linux Fiona and Rasterio wheels load libexpat at runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

FROM base AS quality
ENV PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY pyproject.toml ./
COPY src/ src/
RUN python -m pip install --no-cache-dir ".[dev]" \
    && python -m pip freeze --exclude dpo-sputnik > /tmp/quality-constraints.txt
COPY tests/ tests/
RUN python -m ruff check src tests \
    && python -m ruff format --check src tests \
    && python -m pytest -q -p no:cacheprovider \
    && python -m pip wheel --no-cache-dir --constraint /tmp/quality-constraints.txt --wheel-dir /wheels .

FROM base AS runtime
ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.source="https://github.com/haiksarg/DPO_SPUTNIK" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DPO_SPUTNIK_SOURCE_COMMIT=${SOURCE_COMMIT}
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/runs \
    && chown app:app /app/runs
RUN --mount=type=bind,from=quality,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index --find-links /wheels dpo-sputnik
WORKDIR /app
COPY configs/nyc-2022.json configs/nyc-public-inputs.json configs/
USER 10001:10001
ENTRYPOINT ["dpo-sputnik"]
CMD ["run", "--config", "configs/nyc-2022.json", "--run-dir", "runs/nyc-2022"]
