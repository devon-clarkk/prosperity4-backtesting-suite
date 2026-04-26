FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive

# System deps:
# - git: vendor clones
# - nodejs/npm: visualizer build
# - build-essential/pkg-config/curl: build rust_backtester + some python deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    build-essential \
    pkg-config \
    nodejs \
    npm \
  && rm -rf /var/lib/apt/lists/*

# Rust toolchain (for Standard Rust backtester)
RUN curl https://sh.rustup.rs -sSf | sh -s -- -y
ENV PATH="/root/.cargo/bin:${PATH}"
RUN rustup set profile minimal \
  && rustup toolchain install nightly -c cargo -c rustc

WORKDIR /opt/prosperity

# Copy repo
COPY . /opt/prosperity

# Create venv + install python deps + build visualizer dist + clone vendors
RUN ./scripts/setup.sh

# Install rust_backtester in the container (preferred: standalone binary)
RUN cargo +nightly install rust_backtester --locked --root /usr/local

ENV PROSPERITY_BIND_HOST=0.0.0.0
ENV PROSPERITY_URL_HOST=localhost
ENV PROSPERITY_VIS_PORT=5173
ENV PROSPERITY_FILE_PORT=8001

EXPOSE 5173 8001

ENTRYPOINT ["/opt/prosperity/.venv/bin/batch"]
