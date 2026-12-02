# ---------------------------------------------------------------------------
# astro-webui: server-rendered player (SSR). The browser only talks to this origin.
# ---------------------------------------------------------------------------
FROM node:24-alpine AS build
WORKDIR /app
RUN corepack enable

# Build context is the repository root so the gRPC contract can be copied in.
COPY services/web/package.json services/web/pnpm-lock.yaml services/web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile --strict-peer-dependencies

COPY services/web/ .
# astro.config.mjs is `output: server`; the build emits dist/server + dist/client.
RUN pnpm run build

FROM node:24-alpine AS runtime
WORKDIR /app
# All three images listen on 8080: that is Cloud Run's container port and the
# default the rest of the stack assumes. Docker/published host ports differ
# (4321 locally) but the container port must match the deploy contract.
ENV NODE_ENV=production \
    HOST=0.0.0.0 \
    PORT=8080

COPY --from=build /app/package.json ./package.json
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
# The gRPC contract is loaded at runtime by proto-loader.
COPY proto/lirify.proto ./proto/lirify.proto
ENV PROTO_PATH=/app/proto/lirify.proto

RUN addgroup -S lirify && adduser -S lirify -G lirify && chown -R lirify:lirify /app
USER lirify

EXPOSE 8080
CMD ["node", "./dist/server/entry.mjs"]
