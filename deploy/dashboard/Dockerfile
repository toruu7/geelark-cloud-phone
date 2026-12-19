# Build from the repository root:  docker build -f deploy/dashboard/Dockerfile -t geelark-dashboard .
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 geelark && mkdir -p /data /app/logs/shots && chown -R geelark:geelark /data /app/logs
WORKDIR /app
COPY dashboard /app/dashboard
COPY scripts /app/scripts
COPY docs /app/docs
USER geelark
ENV DASHBOARD_DB=/data/dashboard.db DASHBOARD_HOST=0.0.0.0 DASHBOARD_PORT=8787 RUNNER_MODE=integrated RUNNER_TRANSPORT=api PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8787
# Pass DASHBOARD_PASSWORD and GEELARK_API_TOKEN (plus optional GEMINI_API_KEY) via -e or --env-file; serve behind HTTPS (Caddy / nginx).
CMD ["python", "-m", "dashboard"]
