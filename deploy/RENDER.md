# AgroWise on Render

The one-click path: push the repo, point Render at `render.yaml`, set one
environment variable. This is the *hosted-demo* deployment — for a real
long-lived install with a durable database and TLS you control, use the
Docker + nginx + certbot stack in [DEPLOY.md](DEPLOY.md) instead.

---

## Deploy

1. Push this repo to GitHub.
2. Render dashboard → **New** → **Blueprint** → pick the repo. It reads
   `render.yaml` at the root.
3. Render prompts for `AGROWISE_API_KEY` (it is declared `sync: false`, so it
   is deliberately not stored in the repo). Generate one and paste it:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   **Do not skip this.** Without it the backend falls back to a key generated
   on the container's ephemeral disk, which changes on every restart and
   unpairs every client. The server logs a warning at boot when it happens.
4. Apply. First build takes a few minutes.
5. Open `https://<your-service>.onrender.com/` → **Settings** → paste the same
   API key → **Reconnect**. The badge should read **BACKEND · SQLITE**.

Verify from a terminal:

```bash
curl -s https://<your-service>.onrender.com/healthz
# {"ok":true,"service":"agrowise-backend"}

curl -s -H "X-API-Key: <your-key>" https://<your-service>.onrender.com/api/health
# full payload with the database summary
```

---

## What the blueprint sets, and why

| Setting | Why it is that way |
|---|---|
| `healthCheckPath: /healthz` | Every `/api/*` route requires `X-API-Key`, so a health check aimed at `/api/health` answers **401** — Render reads any 4xx as unhealthy, cancels the deploy and rolls it back. `/healthz` is an unauthenticated liveness probe that deliberately reports no stored data. |
| No `pythonVersion:` key | Render's Blueprint spec has no such field. The version comes from the `.python-version` file at the repo root (`3.11`, matching CI). Setting it in `render.yaml` either fails validation or silently does nothing, leaving you on Render's default. |
| `--workers 1` | flask-limiter's default in-memory store is **per process**, so N workers enforce N independent quotas — with 2 workers, 8 of 12 `DELETE /api/readings` calls got through against a documented 5/min limit. The `.api_key` fallback is likewise generated per process. Raise the worker count only after setting `AGROWISE_API_KEY` *and* `AGROWISE_RATELIMIT_STORAGE=redis://…`. |
| `AGROWISE_BEHIND_PROXY=true` | Render terminates TLS in front of your process, so without `ProxyFix` every request looks like it comes from Render's proxy and per-client rate limiting collapses into one shared bucket. |
| `AGROWISE_ALLOWED_ORIGINS` | Only the Capacitor native builds need it — they run from `capacitor://localhost` (iOS) / `https://localhost` (Android) and call this backend cross-origin. The dashboard and PWA are served by this same service, so they are same-origin. Delete the variable if you are not shipping the native wrapper. |

---

## Two things the blueprint cannot fix for you

### 1. The database is erased on every restart

Free instances have an ephemeral filesystem and **cannot attach a persistent
disk**, so `backend/agrowise.db` is wiped on every deploy, restart, and
spin-down. Every reading and alert goes with it. This is fine for a demo and
unacceptable for real field data.

To make it durable, move to a paid instance and uncomment both the `disk:`
block and `AGROWISE_DB_PATH` in `render.yaml`:

```yaml
    envVars:
      - key: AGROWISE_DB_PATH
        value: /data/agrowise.db
    disk:
      name: agrowise-data
      mountPath: /data
      sizeGB: 1
```

`AGROWISE_DB_PATH` is already supported by `database.py` — no code change.

### 2. Free instances sleep

Render spins a free web service down after 15 minutes with no inbound traffic,
and waking it takes about a minute. Consequences:

- The first dashboard load after an idle period hangs on a Render loading page.
- An ESP32 packet that lands on a cold start will exceed the firmware's HTTP
  timeout and be dropped. The device's own 30-second cycle keeps the service
  awake once it is running, so this only bites the first packet after a gap —
  and the mobile app's offline queue re-sends anything it could not deliver.

A paid instance never sleeps.

---

## Pointing the ESP32 at a hosted backend

Set `SERVER_URL` in `firmware/AgroWise_ESP32.ino` to the **https://** address:

```cpp
const char* SERVER_URL = "https://<your-service>.onrender.com/api/readings";
```

`sendPacket()` detects the `https://` prefix and routes the POST through
`WiFiClientSecure` with a longer timeout. A plain `http://` URL against a
hosted backend does *not* work — Render answers with a 301 that `HTTPClient`
will not follow.

By default the TLS connection is encrypted but **unverified** (`setInsecure()`),
because `TLS_ROOT_CA` is empty. That is acceptable on a trusted LAN; over the
open internet, paste the PEM root CA of your host's certificate (ISRG Root X1
for Render/Let's Encrypt) into `TLS_ROOT_CA` so the device actually verifies
who it is talking to.

---

## Updating

Push to the tracked branch — Render redeploys automatically. Installed copies
of the mobile PWA pick up the new shell on their next launch (the service
worker is network-first for the document), and the database resets unless you
attached a disk.
