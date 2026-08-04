# Production image for the AgroWise backend (serves the API + both
# frontends, same as `python server.py` — just via gunicorn instead of
# Flask's dev server). Build context must be the project root (not
# backend/), since server.py expects web-dashboard/ and mobile-app/ as
# siblings of backend/.
FROM python:3.11-slim

WORKDIR /app

# gunicorn is already pinned in requirements.txt; redis is the client library
# for AGROWISE_RATELIMIT_STORAGE, needed only in this multi-worker image.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt redis

COPY backend/ backend/
COPY web-dashboard/ web-dashboard/
COPY mobile-app/ mobile-app/

WORKDIR /app/backend
ENV PYTHONUNBUFFERED=1
# Hosts that inject their own port (Render, Fly, Cloud Run) set $PORT; the
# compose stack doesn't, and falls back to 5000 to match nginx.conf.
ENV PORT=5000
EXPOSE 5000

# /healthz, not /api/health — the latter requires X-API-Key and would answer
# an unauthenticated probe with 401, marking a healthy container unhealthy.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','5000')+'/healthz').read()" || exit 1

# --workers 2 is safe *in this image* because docker-compose.yml supplies both
# AGROWISE_RATELIMIT_STORAGE=redis://... (flask-limiter's default in-memory
# store is per-process) and a required AGROWISE_API_KEY (the generated
# .api_key fallback is also per-process). Running this image without those,
# on a host that injects $PORT, means dropping to --workers 1.
# sh -c so $PORT is expanded at runtime rather than baked in at build, and
# exec so gunicorn replaces the shell as PID 1 — otherwise SIGTERM stops at
# the shell and the container is killed instead of shutting down gracefully.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:$PORT --workers 2 --access-logfile - server:app"]
