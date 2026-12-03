# Hermetic agent and run image (docs/DESIGN.md section 9).
FROM ghcr.io/astral-sh/uv:latest AS uv

FROM debian:bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl git tmux procps tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/

RUN useradd --create-home --home-dir /home/hermetic --uid 1000 --user-group --shell /bin/bash hermetic \
    && mkdir -p /home/hermetic/.claude /workspace \
    && chown hermetic:hermetic /home/hermetic/.claude /workspace

USER hermetic
WORKDIR /home/hermetic
ENV PATH=/home/hermetic/.local/bin:$PATH \
    DISABLE_AUTOUPDATER=1 \
    LANG=C.UTF-8

# Claude Code, native installer (no Node.js).
RUN curl -fsSL https://claude.ai/install.sh | bash \
    && claude --version

# Hermetic.
COPY --chown=hermetic:hermetic . /opt/hermetic
RUN uv tool install /opt/hermetic \
    && uv cache clean \
    && command -v hermetic-agent

WORKDIR /workspace
ENTRYPOINT ["tini", "--"]
CMD ["/opt/hermetic/docker/entrypoint.sh"]
