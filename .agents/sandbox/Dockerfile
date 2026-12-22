FROM oven/bun:1.3.14-alpine AS bun

FROM rust:1.90.0-alpine3.22 AS rust-toolchain
RUN rustup component add rustfmt

FROM node:24-alpine3.22 AS sandbox

COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
COPY --from=ghcr.io/jdx/mise:2026.10.14 /usr/local/bin/mise /usr/local/bin/mise

RUN apk add --no-cache \
      gcc musl-dev python3 py3-pip \
       bash \
       coreutils \
       diffutils \
       fish \
       perl \
       sqlite \
       tmux \
       xdg-utils \
       zsh
# Use the official musl toolchain directly, independent of disposable HOME/CARGO_HOME.
COPY --from=rust-toolchain /usr/local/rustup/toolchains/*/ /usr/local/
RUN python3 -m venv /opt/test-venv \
    && /opt/test-venv/bin/pip install --no-cache-dir \
       pytest==9.1.1 \
       pytest-xdist==3.8.0 \
       pytest-sugar==1.1.1 \
       docker==7.2.0

# Native integration tests use the current Pi SDK in the enclosing sandbox image.
ENV PATH="/opt/test-venv/bin:$PATH" \
    PI_PACKAGE_DIR=/opt/agent-pi/src/packages/coding-agent

RUN /opt/test-venv/bin/python -c 'from docker.utils.build import Pattern' \
    && cargo fmt --version \
    && mise --version \
    && sqlite3 --version \
    && xdg-mime --version
