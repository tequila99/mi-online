# syntax=docker/dockerfile:1.7
# Production web: the built SPA inside Caddy, which also proxies /api and LiveKit (infra/deploy/Caddyfile).
FROM node:22-alpine AS build
RUN corepack enable
WORKDIR /web
# Sources before install: postinstall runs `quasar prepare`, which reads the whole project.
COPY . .
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
RUN pnpm run build


FROM caddy:2-alpine
COPY --from=build /web/dist /srv
