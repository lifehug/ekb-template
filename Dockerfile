# syntax=docker/dockerfile:1
# ─────────────────────────────────────────────────────────────────────────────
# EKB Explorer image — multi-stage.
#
# The site's search uses `qmd vsearch` (pure vector similarity — see
# ekb-explorer/server.js). It has no BM25 path, so a missing vector index makes
# every query return empty. The image MUST ship a populated *vector index*.
# Embedding is done by llama.cpp, which must
# run on NATIVE hardware — under x86 emulation (Rosetta / QEMU) it crawls and
# crashes. The fly app is linux/amd64, but it's usually built on an Apple-Silicon
# laptop, so a single-stage build would embed under QEMU and fail.
#
# Fix: a dedicated `indexer` stage pinned to $BUILDPLATFORM (the builder's native
# arch — arm64 on an M1, amd64 on fly's remote builder). It builds + embeds the
# index natively. The amd64 runtime stage then COPY --from=indexer the finished
# index + model cache (sqlite-vec data + GGUF weights are arch-independent). At
# request time the runtime only embeds the short query string, which is fine on
# native amd64.
#
# qmd 2.x requires node >= 22 (uses node-llama-cpp + better-sqlite3); base is node:24.22.1 (Oct 2026 security release, CVE-2026-111497 et al).
# ─────────────────────────────────────────────────────────────────────────────

# ── Stage 1: indexer (native arch) ──────────────────────────────────────────
FROM --platform=$BUILDPLATFORM node:24.22.1-slim AS indexer

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates python3 make g++ curl unzip \
    && rm -rf /var/lib/apt/lists/*

# qmd's bin shim can fall back to bun; install it and keep it on PATH.
RUN curl -fsSL https://bun.sh/install | bash
ENV PATH="/root/.bun/bin:${PATH}"

# qmd from npm (ships prebuilt dist/; native deps compiled/fetched for this arch).
RUN npm install -g @tobilu/qmd --no-audit --no-fund

WORKDIR /app

# Content the index covers (same /app layout the runtime stage uses, so the
# stored collection roots resolve there too — e.g. `qmd get`).
COPY wiki/ ./wiki/
COPY docs/ ./docs/
COPY shared/ ./shared/
COPY config/ ./config/
COPY teams/ ./teams/

# Build scoped collections, then index/embed natively.
#   - ekb-general: wiki/ + shared/
#   - ekb-<team>:  each copied teams/<team>/ tree
# The server maps user levels to the right collection names from config/access.json.
ARG INCLUDE_EMBED=1
RUN qmd collection add /app/wiki /app/shared --name ekb-general || true \
 && for team_dir in /app/teams/*; do \
      [ -d "$team_dir" ] || continue; \
      team="$(basename "$team_dir")"; \
      qmd collection add "$team_dir" --name "ekb-$team" || true; \
    done \
 && qmd update || true \
 && if [ "$INCLUDE_EMBED" = "1" ]; then \
      qmd embed; \
    else \
      echo "Skipping qmd embed because INCLUDE_EMBED=$INCLUDE_EMBED — vsearch will return empty, site falls back to keyword-only"; \
    fi

# ── Stage 2: runtime (amd64 for fly) ────────────────────────────────────────
FROM node:24.22.1-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates python3 make g++ curl unzip \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://bun.sh/install | bash
ENV PATH="/root/.bun/bin:${PATH}"

# qmd for the runtime arch — fetches this arch's prebuilt llama.cpp so query-time
# embedding works natively (fly is real amd64, no emulation).
RUN npm install -g @tobilu/qmd --no-audit --no-fund

WORKDIR /app

# Node deps (copied first for better layer caching)
COPY ekb-explorer/package*.json ./ekb-explorer/
RUN cd ekb-explorer && npm install --omit=dev --no-audit --no-fund

# App code + all content it serves (same /app paths the indexer used).
# teams/ may contain nested private repos on the build host; .dockerignore strips
# their .git and operational files. RBAC in server.js gates tiers at runtime.
COPY ekb-explorer/ ./ekb-explorer/
COPY wiki/ ./wiki/
COPY shared/ ./shared/
COPY config/ ./config/
COPY teams/ ./teams/
COPY state/ ./state/

# The prebuilt vector index + downloaded model. Two sources, applied in order:
#   1. indexer stage — creates collections (fast) but may skip embed (INCLUDE_EMBED=0)
#   2. .pre-embed-cache/qmd/ — pre-built natively on macOS by scripts/pre-embed.sh
# When pre-embed ran, it supplies the complete index (model + vectors); the indexer's
# collection-only DB is overlaid. When pre-embed didn't run, the overlay dir is empty
# and the indexer's cache (with or without vectors) is used as-is.
COPY --from=indexer /root/.cache/qmd /root/.cache/qmd
COPY .pre-embed-cache/qmd/ /root/.cache/qmd/

EXPOSE 8080
ENV PORT=8080
WORKDIR /app/ekb-explorer
CMD ["node", "server.js"]
