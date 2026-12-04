# syntax=docker/dockerfile:1.7
# Librarium publishes no container image, so it is built here from a pinned
# commit. The build stages follow upstream's Dockerfile. Differences: the
# bundled plugins (backlinks, daily notes, ...) ship in the image, and the
# working directory is /data, so the plugin settings file lands on the volume.
# Update: change LIBRARIUM_REF, then `rebuild.sh librarium`.
ARG LIBRARIUM_REF=f230bc11f11979d8fde0c24e570d53dcd830f853

FROM alpine/git AS source
ARG LIBRARIUM_REF
RUN git init -q /src \
    && git -C /src fetch -q --depth 1 https://github.com/cyrex562/librarium.git "${LIBRARIUM_REF}" \
    && git -C /src checkout -q FETCH_HEAD \
    && rm -rf /src/.git

FROM node:20-alpine AS frontend
WORKDIR /app/frontend
COPY --from=source /src/frontend/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY --from=source /src/frontend/ ./
RUN npm run build

# Upstream pins 1.90, but its Typst dependencies need 1.92+.
FROM rust:1.95-slim-bookworm AS backend
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends pkg-config libssl-dev gcc clang mold \
    && rm -rf /var/lib/apt/lists/*
ENV RUSTFLAGS="-C link-arg=-fuse-ld=mold"
COPY --from=source /src/ ./
# rust-embed bakes the built frontend into the binary from target/frontend.
COPY --from=frontend /app/target/frontend ./target/frontend
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/usr/local/cargo/git \
    --mount=type=cache,target=/app/cargo-target,sharing=locked \
    CARGO_TARGET_DIR=/app/cargo-target cargo build --profile release-fast --bin librarium \
    && cp /app/cargo-target/release-fast/librarium /librarium

FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libsqlite3-0 curl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=backend /librarium /app/librarium
# Found as <exe dir>/plugins. Because the working directory differs, the
# plugin settings go to /data/.plugins_config.json and survive a rebuild.
COPY --from=source /src/plugins /app/plugins
WORKDIR /data
EXPOSE 8080
CMD ["/app/librarium", "--config", "/app/config.toml"]
