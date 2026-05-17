# syntax=docker/dockerfile:1.7
# Builds the static `dist/` bundle. The primary consumer is
# `backend/Dockerfile` (multi-stage `COPY --from=frontend-build`); this
# standalone image is kept for ad-hoc CI builds and dev inspection.
FROM oven/bun:1.3-alpine AS build
WORKDIR /app

COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

COPY tsconfig.json bunfig.toml components.json build.ts ./
COPY styles ./styles
COPY src ./src
COPY public ./public
RUN bun run build

FROM scratch AS dist
COPY --from=build /app/dist /dist
