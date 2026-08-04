#!/usr/bin/env python3
"""
AgroWise — deployment smoke test
============================================================
Checks the handful of things that are fine on `python server.py` and only
break once the app is actually deployed: an unauthenticated platform health
check, the auth gate staying shut, a per-install API key that must not differ
between gunicorn workers, and rate limits that must not multiply across them.

Every one of these passed the unit suite while the live deployment was broken,
which is the whole reason this file exists.

Run against a local boot (what CI does):

    python3 deploy/smoke_test.py http://127.0.0.1:8000 --api-key <key> --allow-destructive

Run against a real deployment (non-destructive by default — it will not touch
your stored readings):

    python3 deploy/smoke_test.py https://your-app.onrender.com --api-key <key>

Exits 0 if everything passes, 1 otherwise. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# Documented in server.py as @limiter.limit("5 per minute").
DELETE_LIMIT_PER_MIN = 5
# Enough requests to hit every worker of a small pool many times over. A
# per-process API key or rate-limit counter shows up as a mix of statuses here
# rather than a clean sweep.
WORKER_PROBE_COUNT = 30
# Both multi-worker faults are invisible to sequential requests: a serial curl
# loop tends to be served by whichever worker is already warm, so it can sweep
# clean against a genuinely broken pool. Firing concurrently forces the load
# across the accept queue and onto every worker.
PROBE_CONCURRENCY = 8

_passed = 0
_failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    global _passed
    if condition:
        _passed += 1
        print(f"  PASS  {name}")
    else:
        _failures.append(f"{name}{' — ' + detail if detail else ''}")
        print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))
    return condition


def request(base: str, path: str, method: str = "GET", key: str | None = None):
    """Returns (status, body_text, headers). Never raises for HTTP errors —
    a 401 is a result here, not an exception."""
    req = urllib.request.Request(base.rstrip("/") + path, method=method)
    if key is not None:
        req.add_header("X-API-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers)
    except urllib.error.URLError as exc:
        return 0, f"connection failed: {exc.reason}", {}


def concurrent_statuses(base: str, path: str, count: int, method: str = "GET",
                        key: str | None = None) -> list[int]:
    """Fire `count` requests with real concurrency and return their statuses."""
    with ThreadPoolExecutor(max_workers=PROBE_CONCURRENCY) as pool:
        futures = [pool.submit(request, base, path, method, key) for _ in range(count)]
        return [f.result()[0] for f in futures]


def as_json(body: str) -> dict:
    try:
        parsed = json.loads(body)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test an AgroWise deployment.")
    parser.add_argument("base_url", help="e.g. https://your-app.onrender.com")
    parser.add_argument("--api-key", required=True, help="the backend's AGROWISE_API_KEY")
    parser.add_argument(
        "--allow-destructive", action="store_true",
        help="also verify the DELETE rate limit. This WIPES all stored readings and "
             "alerts — only use it against a throwaway/CI instance.",
    )
    args = parser.parse_args()
    base, key = args.base_url.rstrip("/"), args.api_key

    print(f"\nSmoke-testing {base}\n")

    # ---------------------------------------------------------- liveness probe
    print("Platform health check (called with no credentials):")
    status, body, _ = request(base, "/healthz")
    check("/healthz returns 2xx without an API key", 200 <= status < 300,
          f"got {status} — a 4xx here makes the platform mark the deploy unhealthy "
          f"and roll it back; do not point healthCheckPath at /api/health")
    payload = as_json(body)
    check("/healthz reports ok", payload.get("ok") is True, f"body was {body[:120]!r}")
    check("/healthz leaks no stored data", "summary" not in payload,
          "the unauthenticated probe must not expose row counts")

    # ---------------------------------------------------------- auth gate
    print("\nAuth gate:")
    status, _, _ = request(base, "/api/health")
    check("/api/health rejects a missing key", status == 401, f"got {status}")
    status, _, _ = request(base, "/api/health", key="definitely-not-the-key")
    check("/api/health rejects a wrong key", status == 401, f"got {status}")
    status, body, headers = request(base, "/api/health", key=key)
    check("/api/health accepts the real key", status == 200, f"got {status} — {body[:120]}")

    # ---------------------------------------------------------- worker consistency
    print(f"\nWorker consistency ({WORKER_PROBE_COUNT} concurrent authenticated requests):")
    statuses = concurrent_statuses(base, "/api/health", WORKER_PROBE_COUNT, key=key)
    unauthorized = statuses.count(401)
    check(
        "every authenticated request is accepted", unauthorized == 0,
        f"{unauthorized}/{WORKER_PROBE_COUNT} came back 401 — workers are holding different "
        f"API keys. Set AGROWISE_API_KEY explicitly instead of relying on the generated "
        f".api_key file, which each worker creates for itself",
    )

    # ---------------------------------------------------------- security headers
    print("\nSecurity headers:")
    for header, expected in (("X-Content-Type-Options", "nosniff"),
                             ("X-Frame-Options", "DENY"),
                             ("Referrer-Policy", "no-referrer")):
        actual = headers.get(header)
        check(f"{header}: {expected}", actual == expected, f"got {actual!r}")

    # ---------------------------------------------------------- frontends
    print("\nFrontends served without a key:")
    status, body, _ = request(base, "/")
    check("dashboard at /", status == 200 and "AgroWise" in body, f"got {status}")
    status, _, _ = request(base, "/mobile/")
    check("mobile app at /mobile/", status == 200, f"got {status}")

    # ---------------------------------------------------------- rate limiting
    print("\nRate limiting:")
    if args.allow_destructive:
        attempts = DELETE_LIMIT_PER_MIN * 4
        results = concurrent_statuses(base, "/api/readings", attempts, method="DELETE", key=key)
        allowed = results.count(200)
        check(
            f"DELETE stops at {DELETE_LIMIT_PER_MIN}/min", allowed <= DELETE_LIMIT_PER_MIN,
            f"{allowed} of {attempts} got through — the in-memory limiter is per-process, so "
            f"each worker enforces its own quota. Run one worker, or set "
            f"AGROWISE_RATELIMIT_STORAGE=redis://...",
        )
    else:
        print("  SKIP  DELETE rate limit (destructive — pass --allow-destructive)")

    # ---------------------------------------------------------- verdict
    print(f"\n{'=' * 60}")
    if _failures:
        print(f"{len(_failures)} FAILED, {_passed} passed\n")
        for failure in _failures:
            print(f"  - {failure}")
        print()
        return 1
    print(f"All {_passed} checks passed.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
