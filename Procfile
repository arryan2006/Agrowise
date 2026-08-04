# --workers 1 for the same reason as render.yaml: flask-limiter's in-memory
# store and the .api_key fallback are both per-process, so extra workers
# multiply the rate limits and can hand out mismatched keys. Raise it only
# after setting AGROWISE_API_KEY and AGROWISE_RATELIMIT_STORAGE.
web: gunicorn --chdir backend server:app --bind 0.0.0.0:$PORT --workers 1 --timeout 60
