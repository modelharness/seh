# Headless Linux Capella 7.1.0 + Xvfb runner for SEH native validation & diagrams
#
# Supply your own Capella 7.1.0 Linux archive (EPL-2.0) at build time via:
#   docker build -f docker/capella-runner/Dockerfile \
#     --build-arg CAPELLA_ARCHIVE=capella-7.1.0-linux-gtk-x86_64.tar.gz \
#     -t seh-capella-runner:7.1.0 .
# Or omit CAPELLA_ARCHIVE and bind-mount a Linux Capella 7.1.0 directory to /opt/capella at runtime.

FROM python:3.13.7-slim-bookworm

ARG DEBIAN_FRONTEND=noninteractive
ARG CAPELLA_ARCHIVE=""

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    graphviz \
    libgtk-3-0 \
    libwebkit2gtk-4.1-0 \
    libxtst6 \
    libxi6 \
    libxrender1 \
    openssh-client \
    xauth \
    xvfb \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/seh

COPY pyproject.toml requirements.lock.txt README.md LICENSE THIRD_PARTY_NOTICES.md ./
COPY src ./src
COPY tools ./tools

RUN python3 -m venv /opt/seh-venv \
    && /opt/seh-venv/bin/pip install --no-cache-dir -r requirements.lock.txt \
    && /opt/seh-venv/bin/pip install --no-cache-dir --no-build-isolation --no-deps .

# Optional: extract Capella archive & pre-compile deterministic SEH OSGi plugins if provided at build time.
RUN --mount=type=bind,source=.,target=/build-context,readonly \
    if [ -n "$CAPELLA_ARCHIVE" ]; then \
      mkdir -p /opt/capella && tar -xzf "/build-context/$CAPELLA_ARCHIVE" -C /opt/capella --strip-components=1 \
      && /opt/seh-venv/bin/python /opt/seh/tools/build_plugins.py \
         --capella-dir /opt/capella --output-dir /opt/seh-plugins --install-into /opt/capella; \
    fi

COPY docker/capella-runner/entrypoint.sh /usr/local/bin/seh-capella-entrypoint
RUN chmod +x /usr/local/bin/seh-capella-entrypoint

ENV PATH="/opt/seh-venv/bin:${PATH}"
ENV CAPELLA_HOME="/opt/capella"

ENTRYPOINT ["/usr/local/bin/seh-capella-entrypoint"]
CMD ["seh", "--help"]
