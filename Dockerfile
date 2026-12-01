# ui: built once here, served as static files at runtime (no node in the final image)
# built on the runner's own platform: the output is static files, the same for every arch
FROM --platform=$BUILDPLATFORM node:22-alpine AS ui
WORKDIR /ui
COPY web/ui/package.json web/ui/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY web/ui/ .
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY archicord ./archicord
RUN pip install --no-cache-dir . && rm -rf /root/.cache
COPY --from=ui /ui/dist /app/ui
ENV ARCHICORD_DATA=/data \
    ARCHICORD_UI_DIR=/app/ui \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8080
CMD ["archicord", "serve"]
