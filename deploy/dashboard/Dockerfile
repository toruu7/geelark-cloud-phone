# Build from the repository root:  docker build -f deploy/dashboard/Dockerfile -t geelark-dashboard .
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 geelark && mkdir -p /data && chown geelark /data
WORKDIR /app
COPY dashboard /app/dashboard
USER geelark
ENV DASHBOARD_DB=/data/dashboard.db DASHBOARD_HOST=0.0.0.0 DASHBOARD_PORT=8787 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8787
# DASHBOARD_PASSWORD and GEELARK_SHEETS_SECRET must be passed with -e or --env-file; put HTTPS in front (Caddy, a platform proxy).
CMD ["python", "-m", "dashboard"]
