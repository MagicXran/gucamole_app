# Optional player-only overlay. Build context: frontend/. No changes to the
# existing portal backend, database or launcher. Build the portal WASM first.
ARG PORTAL_BASE=nercar-portal-portal-backend:latest
FROM ${PORTAL_BASE}
COPY stream.html /app/frontend/
COPY js/stream-client.js js/stream-rgb.js js/stream-rgb-worker.js js/rgb-lz4.js js/rgb-lz4.wasm /app/frontend/js/
