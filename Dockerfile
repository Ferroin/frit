# syntax=docker/dockerfile:1

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

FROM python:3.15.3-trixie AS build
ARG TARGETARCH
ARG VERSION
ENV PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY docker-inputs/${TARGETARCH}/ /inputs/
RUN --network=none set -eu; \
    python -m venv /build-tools; \
    /build-tools/bin/pip install --no-deps /inputs/build/*.whl; \
    mkdir /wheels; \
    cp /inputs/release/*.whl /wheels/; \
    for input in /inputs/runtime/*; do \
        case "$input" in \
            *.whl) cp "$input" /wheels/ ;; \
            *) /build-tools/bin/pip wheel --no-deps --no-build-isolation --wheel-dir /wheels "$input" ;; \
        esac; \
    done; \
    python -m venv --without-pip /opt/frit; \
    python -m pip --python /opt/frit install --only-binary=:all: --find-links /wheels \
        "frit-core[all]==${VERSION}" "frit-frontend-cli[mcp]==${VERSION}"; \
    python -m pip --python /opt/frit check; \
    cp /inputs/inputs.json /opt/frit/build-inputs.json; \
    gcc --version > /opt/frit/compiler-version.txt

FROM python:3.15.3-slim-trixie
ARG VERSION
ARG REVISION
LABEL org.opencontainers.image.source="https://github.com/Ferroin/frit" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"
# libstdc++ is a runtime dependency of native wheels and follows Debian security updates.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/cache/frit /var/lib/frit /etc/frit
ENV XDG_CACHE_HOME=/var/cache XDG_STATE_HOME=/var/lib XDG_CONFIG_HOME=/etc
VOLUME ["/var/cache/frit", "/var/lib/frit", "/etc/frit"]
COPY --from=build /opt/frit /opt/frit
ENTRYPOINT ["/opt/frit/bin/frit"]
