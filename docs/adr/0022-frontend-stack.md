# ADR-0022: Frontend stack — Bun + React + Tailwind + shadcn/ui + TanStack Query

- **Status**: Accepted
- **Date**: 2026-05-13
- **Related**: [`0010-two-entrypoints.md`](0010-two-entrypoints.md), [`0021-in-process-python-scheduler.md`](0021-in-process-python-scheduler.md)

## Context

Slice #1 ships a dashboard (slice #1 has only `HealthPage`; later slices add `/signals`, `/trades`, `/account`). The architecture treats the frontend as a thin read-only viewer over backend DTOs: no SSR, no auth, no realtime push (polling at 30s is sufficient), single-user local home server. The constraints were:

- **One-command boot** — `docker compose up -d` must serve both `/api/*` and the SPA without an external CDN or dev server in production.
- **Strict TypeScript** end-to-end so DTO drift between FastAPI and the React app is caught at build time.
- **No bespoke design system** — slice #1 cannot afford to maintain a CSS framework; copy-paste shadcn primitives over Radix is the chosen pattern.
- **Dark theme only** — single tenant, no theme switcher.
- **Lockfile-driven, fully reproducible installs.**

The original v1 grilling left the toolchain as "Vite + pnpm" because that's the mainstream React + TS stack. During implementation of slice #1 the existing scaffold turned out to be a Bun-native template (`bun --hot`, `Bun.serve()`, `bun.lock`, `bun-plugin-tailwind`). Re-deriving Vite on top would have meant ripping out a working bundler and dev server.

## Options considered

1. **Vite + pnpm + Node** — the spec-default. Mature ecosystem, well-trodden Tailwind/shadcn integration, two binaries on the host (Node + pnpm).
2. **Bun (bundler + runtime + package manager)** — single binary handles install, dev server, HMR, and the production build. The repo's existing scaffold is already wired this way.
3. **Next.js / Remix** — full-stack frameworks. Overkill for a polling-only viewer with no SSR requirement; adds another deploy unit.

## Decision

**Option 2: Bun-native frontend.**

- **Runtime / bundler**: Bun 1.3+ via `oven/bun:1.3-alpine` in the build stage. `bun --hot src/index.ts` for dev, `bun run build.ts` for the production bundle.
- **UI**: React 19, TypeScript 5.6+ with `strict: true`, `noUncheckedIndexedAccess`, `noImplicitOverride`.
- **Styling**: Tailwind 4 (`@import "tailwindcss"`) + `tw-animate-css`. Themes via CSS custom properties under `.dark` per shadcn convention.
- **Components**: shadcn/ui (copy-paste, not a package) over `@radix-ui/*` primitives. `components.json` configures the generator with `style: new-york`, `baseColor: neutral`, alias `@/`.
- **Data**: TanStack Query 5 with `refetchInterval` polling. No global store — page-level hooks own their queries.
- **Lint / typecheck**: `tsc --noEmit` and `oxlint`. Both are single binaries, both run in well under a second on this codebase.
- **Production serving**: `backend/Dockerfile` is multi-stage. The Bun build stage produces `dist/`; the runtime stage `COPY --from=frontend-build /app/dist /app/frontend_dist`; FastAPI mounts that directory as `StaticFiles` at `/`. One image, one container, one origin — same-origin fetch to `/api/*` just works.

The Bun dev server (`bun --hot`) is used only for local UI iteration and is not deployed. Production traffic is served by `hedge1-web` (FastAPI + uvicorn) for both `/api/*` and `/`.

## Consequences

**Positive**:
- One binary (`bun`) covers install, dev server, and bundling — fewer host-side dependencies and a faster CI cold start than Node + pnpm + Vite + esbuild.
- Bun's HTML-entry bundler reads `src/index.html` directly; no Vite-style `index.html` rewriting plugin is required.
- Same-origin deployment eliminates CORS configuration and a second container.
- Bun's `bun.lock` and `--frozen-lockfile` give reproducible Docker builds without the npm/pnpm dual-lockfile friction.

**Negative**:
- Bun is younger than Node and occasionally misses Node-API surface; vendor SDKs that hard-depend on Node-only globals must be checked at integration time.
- Bun's bundler is less battle-tested than Vite/esbuild for large apps. Acceptable at slice #1 size; revisit if dashboard grows beyond ~50k LOC.
- `oxlint` covers the most-needed rules but is not API-compatible with the full ESLint ecosystem. We accept the trade for speed and simplicity at slice #1.
- The Bun-template `src/index.ts` ships a placeholder API (`/api/hello`) used only as a dev shim. It is **not** an alternative backend — FastAPI is the only backend per [`ADR-0001`](0001-modular-monolith.md). The shim will be removed when the dashboard moves from "hello world" to wired-up pages.

## What this rules out

- **Vite** — explicitly not used. The bundler is Bun.
- **pnpm / npm / yarn** — package management is Bun. Lockfile is `bun.lock`.
- **Node.js as a deploy runtime** — the production image runs Python + uvicorn. Node is not installed in the runtime stage. Bun is only present in the build stage.
- **A second container for the frontend** — no `nginx` sidecar, no separate frontend service in `docker-compose.yml`. The dist is baked into the `hedge1-web` image.
- **SSR / Next.js / Remix** — explicitly out of scope; the dashboard is a polling viewer.
- **Theme switcher** — dark theme only; the `.dark` class is hardcoded on `<html>`.

## Implementation sketch

`frontend/package.json`:

```json
{
  "scripts": {
    "dev": "bun --hot src/index.ts",
    "build": "bun run build.ts",
    "typecheck": "tsc --noEmit",
    "lint": "oxlint --quiet src"
  }
}
```

`backend/Dockerfile` (frontend stage excerpt):

```dockerfile
FROM oven/bun:1.3-alpine AS frontend-build
WORKDIR /app
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/tsconfig.json frontend/bunfig.toml frontend/components.json frontend/build.ts ./
COPY frontend/styles ./styles
COPY frontend/src ./src
RUN bun run build
```

`backend/src/web/main.py` (mount excerpt):

```python
dist_dir = Path(os.getenv("FRONTEND_DIST_DIR", "/app/frontend_dist"))
if dist_dir.is_dir():
    app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
```

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md) — FastAPI is the only backend; the frontend is a thin viewer.
- [`0006-websocket-inside-fastapi.md`](0006-websocket-inside-fastapi.md) — realtime, when introduced, will live inside `hedge1-web`.
- [`0010-two-entrypoints.md`](0010-two-entrypoints.md) — `hedge1-web` owns the static-file mount.
