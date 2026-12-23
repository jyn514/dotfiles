# syntax=docker/dockerfile:1.7

ARG BASE_IMAGE=node:24-alpine3.22
ARG JJ_IMAGE

FROM ${JJ_IMAGE} AS jj
FROM ghcr.io/astral-sh/uv:0.13.12@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff AS uv-tool

FROM ${BASE_IMAGE} AS runtime-base

# Pi packaging needs the variant, not the contents of the project base.
FROM runtime-base AS pi-variant
RUN if [ -e /etc/alpine-release ]; then variant=alpine; else variant=standalone; fi \
    && printf '%s\n' "$variant" > /pi-runtime-variant

FROM runtime-base AS agent-deps
COPY ./tools/codex-sandbox/image/install-deps.sh /usr/local/bin/install-agent-deps
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    --mount=type=cache,target=/var/cache/apk,sharing=locked \
    --mount=type=cache,target=/var/cache/yum,sharing=locked \
    KEEP_PACKAGE_CACHE=1 install-agent-deps \
    && rm /usr/local/bin/install-agent-deps

FROM alpine:3.22 AS tool-deps
RUN --mount=type=cache,target=/var/cache/apk,sharing=locked \
    apk add ca-certificates curl gcompat tar xz
COPY ./tools/codex-sandbox/image/install-tools.sh /usr/local/bin/install-agent-tools

FROM tool-deps AS bb-tool
ARG BB_VERSION=1.13.219
RUN install-agent-tools bb "${BB_VERSION}"

FROM tool-deps AS gh-tool
ARG GH_VERSION=2.76.1
RUN install-agent-tools gh "${GH_VERSION}"

FROM tool-deps AS docker-tool
ARG DOCKER_VERSION=29.8.0
RUN install-agent-tools docker "${DOCKER_VERSION}"

FROM tool-deps AS buildx-tool
ARG BUILDX_VERSION=0.37.0
RUN install-agent-tools buildx "${BUILDX_VERSION}"

FROM tool-deps AS typst-tool
ARG TYPST_VERSION=0.15.1
RUN install-agent-tools typst "${TYPST_VERSION}"

FROM alpine:3.22 AS tools
COPY --from=bb-tool /usr/local/bin/bb /opt/agent-tools/libexec/bb
COPY --from=gh-tool /usr/local/bin/gh /opt/agent-tools/bin/gh
COPY --from=docker-tool /usr/local/bin/docker /opt/agent-tools/libexec/docker
COPY --from=typst-tool /usr/local/bin/typst /opt/agent-tools/bin/typst
COPY --from=buildx-tool /usr/local/lib/docker/cli-plugins/docker-buildx /usr/local/lib/docker/cli-plugins/docker-buildx
# A JJ release update must not rerun downloads for unrelated tools.
COPY --from=jj /trusted/bin/jj /opt/agent-tools/libexec/jj
RUN /opt/agent-tools/libexec/jj --version

FROM alpine:3.22 AS pi-source
RUN apk add --no-cache curl libarchive-tools
ARG PI_REVISION
RUN test -n "${PI_REVISION}" && printf '%s\n' "${PI_REVISION}" > /REVISION
RUN curl -L --fail-with-body --show-error -o /pi.zip https://github.com/jyn514/pi/archive/${PI_REVISION}.zip
RUN mkdir /src && bsdtar -xf pi.zip --strip-components=1 -C /src

FROM oven/bun:1.3.14 AS bun-build
FROM oven/bun:1.3.14-alpine AS bun-runtime

FROM node:24-bookworm-slim AS pi-manifests
COPY ./tools/codex-sandbox/image/stage-pi-dependencies.mjs /opt/stage-pi-dependencies.mjs
RUN --mount=type=bind,from=pi-source,source=/src,target=/opt/pi-source \
    node /opt/stage-pi-dependencies.mjs /opt/pi-source /opt/agent-pi/src

FROM node:24-bookworm-slim AS pi-dependencies
WORKDIR /opt/agent-pi/src
COPY --from=pi-manifests /opt/agent-pi/src ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --ignore-scripts --prefix /opt/agent-pi/src

FROM pi-dependencies AS pi-build
# The Debian build stage requires Bun's glibc binary.
COPY --from=bun-build /usr/local/bin/bun /usr/local/bin/bun
COPY --from=pi-source /src /opt/agent-pi/src
COPY --from=pi-source /REVISION /opt/agent-pi/REVISION
RUN if [ -d packages/ai/src/providers/data ]; then rm -r packages/ai/src/providers/data; fi \
    && npm run hydrate:pinned-model-data --prefix /opt/agent-pi/src \
    && chmod -R a+rX packages/ai/src/providers/data \
    && npm run build:offline --prefix /opt/agent-pi/src
# Alpine runs the Node bundle, not the standalone glibc binary.
RUN --mount=type=bind,from=pi-variant,source=/pi-runtime-variant,target=/pi-runtime-variant \
    variant=$(cat /pi-runtime-variant) \
    && if [ "$variant" = standalone ]; then \
        node scripts/build-coding-agent-binary.mjs --outfile packages/coding-agent/dist/pi; \
    fi
RUN npm --prefix packages/coding-agent run copy-binary-assets

# Reuse this tree when only the project base changes. The single-file mount
# lets BuildKit key this step on the variant's contents, not the base image.
FROM node:24-bookworm-slim AS pi-package
COPY ./tools/codex-sandbox/image/stage-pi-runtime.mjs /opt/stage-pi-runtime.mjs
RUN --mount=type=bind,from=pi-build,source=/opt/agent-pi,target=/opt/pi-build \
    --mount=type=bind,from=pi-variant,source=/pi-runtime-variant,target=/pi-runtime-variant \
    variant=$(cat /pi-runtime-variant) \
    && if [ "$variant" = alpine ]; then set -- --omit-standalone; else set --; fi \
    && node /opt/stage-pi-runtime.mjs /opt/pi-build /opt/agent-pi \
        --npm-cli /usr/local/lib/node_modules/npm/bin/npm-cli.js "$@"

FROM agent-deps AS pi-runtime
COPY --link --from=pi-package /opt/agent-pi /opt/agent-pi
# Select the pinned binary for the runtime's libc. If the base already has
# those bytes, leave them in the base layer rather than copying them again.
RUN --mount=type=bind,from=bun-build,source=/usr/local/bin/bun,target=/opt/bun-glibc \
    --mount=type=bind,from=bun-runtime,source=/usr/local/bin/bun,target=/opt/bun-musl \
    if [ -e /etc/alpine-release ]; then bun_variant=musl; else bun_variant=glibc; fi \
    && if ! cmp -s "/opt/bun-${bun_variant}" /usr/local/bin/bun; then \
        cp "/opt/bun-${bun_variant}" /usr/local/bin/bun; \
    fi
COPY --chmod=755 ./tools/codex-sandbox/image/pi /opt/agent-pi/bin/pi
COPY --chmod=755 ./tools/codex-sandbox/image/agent-entrypoint /opt/agent-tools/bin/agent-entrypoint
COPY ./tools/codex-sandbox/image/tool-worker.mjs /opt/agent-tools/bin/tool-worker.mjs
COPY ./config/pi-agent/pi-extensions/commit-boundary/operations.mjs /opt/agent-tools/bin/commit-boundary-operations.mjs
COPY ./config/pi-agent/pi-extensions/edit-suggestions-core.ts /opt/agent-tools/bin/edit-suggestions-core.ts
COPY ./tools/codex-sandbox/image/tool-connect.mjs /opt/agent-tools/bin/tool-connect.mjs
COPY ./tools/codex-sandbox/image/check-pi-runtime.mjs /opt/agent-pi/check-runtime.mjs
COPY ./tools/codex-sandbox/image/check-bun.test.ts /opt/agent-pi/check-bun.test.ts
RUN if [ -e /etc/alpine-release ]; then \
        node /opt/agent-pi/check-runtime.mjs \
        && bun test /opt/agent-pi/check-bun.test.ts; \
    fi
COPY --chmod=755 ./tools/codex-sandbox/image/with-github-token /opt/agent-tools/bin/with-github-token

FROM pi-runtime AS sandbox-runtime
ARG PI_REVISION
LABEL dev.codex.pi-revision="${PI_REVISION}"
COPY --from=tools /opt/agent-tools /opt/agent-tools
COPY --from=uv-tool /uv /opt/agent-tools/libexec/uv
COPY --from=pi-build /usr/local/lib/node_modules/npm /opt/agent-tools/libexec/npm

COPY ./tools/codex-sandbox/image/create-user.sh .
ARG AGENT_UID=1000
ARG AGENT_GID=1000
RUN ./create-user.sh "${AGENT_UID}" "${AGENT_GID}" codex /home/codex \
    && agent_name=$(awk -F: -v uid="${AGENT_UID}" '$3 == uid { print $1; exit }' /etc/passwd) \
    && test -n "${agent_name}" \
    && printf '%s ALL=(ALL:ALL) NOPASSWD: ALL\n' "${agent_name}" \
        > /etc/sudoers.d/codex \
    && chmod 0440 /etc/sudoers.d/codex \
    && rm ./create-user.sh

COPY ./tools/codex-sandbox/image/agent-wrappers-path.sh /etc/profile.d/agent-wrappers-path.sh
COPY ./tools/codex-sandbox/image/dotfiles-profile.sh /etc/profile.d/dotfiles-profile.sh

ENV HOME=/home/codex
ENV DOTFILES_SANDBOX=1
ENV EDITOR=vi VISUAL=vi
RUN mkdir -p ${HOME}/.pi/agent ${HOME}/.codex ${HOME}/src /workspace

# Reuse noninteractive dotfile semantics without personal shell hooks.
ENV JJ_CONFIG=${HOME}/.config/jj/config.toml
COPY --chown=${AGENT_UID}:${AGENT_GID} ./config/editorconfig ${HOME}/.editorconfig
COPY --chown=${AGENT_UID}:${AGENT_GID} ./config/inputrc ${HOME}/.config/readline/inputrc
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/codex-sandbox/image/gitconfig ${HOME}/.config/git/config
COPY --chown=${AGENT_UID}:${AGENT_GID} ./config/jj.toml ${JJ_CONFIG}
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/jj-proxy/client ./tools/jj-proxy/route.py /tools/jj-proxy/
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/zulip-proxy/client ./tools/zulip-proxy/protocol.json /tools/zulip-proxy/
COPY --chown=${AGENT_UID}:${AGENT_GID} ./bin/zulip /opt/agent-tools/bin/zulip
# Preserve the source layout without relying on /bin (a symlink on Debian).
COPY --chmod=755 --chown=${AGENT_UID}:${AGENT_GID} ./tools/extract-chat/extract-chat /tools/chat-export/tools/extract-chat/extract-chat
COPY --chown=${AGENT_UID}:${AGENT_GID} ./libexec/chat-history.clj /tools/chat-export/libexec/chat-history.clj
COPY --chown=${AGENT_UID}:${AGENT_GID} ./libexec/codex-history.mjs ./libexec/codex-client.mjs /tools/chat-export/libexec/
COPY --chmod=755 --chown=${AGENT_UID}:${AGENT_GID} ./bin/codex-to-pi /tools/chat-export/bin/codex-to-pi
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/codex-to-pi/chatgpt_export.py /tools/chat-export/tools/codex-to-pi/chatgpt_export.py
RUN ln -s /tools/chat-export/tools/extract-chat/extract-chat /opt/agent-tools/bin/extract-chat
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/agent-docker/woodpecker-cli /tools/agent-docker/woodpecker-cli
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/agent-docker/woodpecker-cli /opt/agent-tools/bin/woodpecker-cli
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/agent-split/bb /tools/agent-split/bb
COPY --chown=${AGENT_UID}:${AGENT_GID} ./tools/agent-split/src /tools/agent-split/src
COPY --chown=${AGENT_UID}:${AGENT_GID} ./lib/shell/lib.sh /lib/shell/lib.sh
# Keep generated editor, language-server, and tool state out of jj snapshots.
COPY --chown=${AGENT_UID}:${AGENT_GID} ./config/gitignore ${HOME}/.config/git/ignore

# Package runtime entrypoints only; developer bytecode must not invalidate images.
COPY --chmod=755 --chown=${AGENT_UID}:${AGENT_GID} ./libexec/agent-wrappers/diff-check ./libexec/agent-wrappers/java ./libexec/agent-wrappers/jj ./libexec/agent-wrappers/jj-conflict ./libexec/agent-wrappers/paste ./libexec/agent-wrappers/rg /libexec/agent-wrappers/
COPY --chmod=755 --chown=${AGENT_UID}:${AGENT_GID} ./libexec/sandbox-wrappers/docker ./libexec/sandbox-wrappers/gateway-transport ./libexec/sandbox-wrappers/docker-ssh /libexec/sandbox-wrappers/
COPY --from=tools /usr/local/lib/docker/cli-plugins/docker-buildx /usr/local/lib/docker/cli-plugins/docker-buildx
RUN ln -s ../../tools/agent-split/bb /libexec/agent-wrappers/bb \
    && ln -s ../../tools/jj-proxy/client /libexec/agent-wrappers/jj-proxy-client \
    && ln -s ../../tools/agent-docker/woodpecker-cli /libexec/agent-wrappers/woodpecker-cli \
    && if real_java=$(command -v java); then \
        ln -s "$real_java" /opt/agent-tools/libexec/java; \
    fi \
    && if real_rg=$(command -v rg); then \
        ln -s "$real_rg" /opt/agent-tools/libexec/rg; \
    fi \
    && for command in bb java jj rg; do \
        ln -sf "../../../libexec/agent-wrappers/$command" "/opt/agent-tools/bin/$command"; \
    done \
    && for command in docker; do \
        ln -sf "../../../libexec/sandbox-wrappers/$command" "/opt/agent-tools/bin/$command"; \
    done
# Always shadow lower-PATH native ti, including on opt-out or failed startup.
COPY --chmod=755 ./tools/codex-sandbox/image/ti /libexec/sandbox-wrappers/ti
ENV BB_REAL=/opt/agent-tools/libexec/bb
ENV BB_SOURCE_ROOT=/
ENV CONTAINER_CLI_REAL_DIR=/opt/agent-tools/libexec
ENV JAVA_REAL=/opt/agent-tools/libexec/java
ENV JJ_REAL=/opt/agent-tools/libexec/jj
ENV JJ_ROUTE_HELPER=/tools/jj-proxy/route.py
ENV RG_REAL=/opt/agent-tools/libexec/rg
ENV PATH=/libexec/sandbox-wrappers:/libexec/agent-wrappers:/opt/agent-tools/bin:/opt/agent-pi/bin:${PATH}

USER ${AGENT_UID}:${AGENT_GID}
WORKDIR /workspace

ENV COLORTERM=truecolor
ENV TERM=xterm-256color
ENTRYPOINT ["/opt/agent-tools/bin/agent-entrypoint"]
