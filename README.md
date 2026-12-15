# 21ID auth-api

OAuth 2.0 / OpenID Connect login and consent service for [21ID](https://github.com/), the School 21 student identity.
[Ory Hydra](https://www.ory.sh/hydra/) is the OAuth/OIDC server; this FastAPI service implements its login, consent, logout and device-verification handlers. Students are the users of the 21ID Mongo database (owned by the bot); onboarding happens only in the Telegram bot.

- Login: Telegram push with number matching (default); fallback one-time code via Telegram or e-mail; passkeys planned.
- Anonymous device sign-in: RFC 8628 device grant with a QR code, 120 s code lifetime.
- Read-only scopes: `openid`, `profile` (login, name, surname), `s21:campus` (campus, wave, parallel), `email` (personal e-mail), `phone`, `telegram` (Telegram ID). Public `sub` is the user's Mongo `_id` in hex. `offline_access` is optional and allows ongoing access when the student explicitly grants it.
- The bot talks to this service over Redis streams, HMAC-signed: [`docs/contracts/bot-auth-channel.md`](docs/contracts/bot-auth-channel.md).

See the [developer guide](https://21id.github.io/auth-api/), [`llm.txt`](docs/site/llm.txt), [architecture](docs/architecture.md), and [ADRs](docs/adr/).

## Integrate Auth with 21ID

Submit the application's HTTPS origin and exact callback URL through the [21ID portal](https://app.21id.uz/). Once approved, include the script below on your sign-in page and on the registered callback page. Both pages share the registered origin.

```html
<script defer src="https://app.21id.uz/auth/static/button.js"
        data-client-id="YOUR_CLIENT_ID"
        data-redirect-uri="https://example.org/callback"
        data-scope="openid profile"></script>
```

Listen for `21id:success` on `window` on the callback page. Its `detail` includes `clientId`, `userinfo`, and the OAuth `token` response. Register your listener before the deferred script runs. For direct OpenID Connect integrations, use the [issuer discovery document](https://auth.21id.uz/.well-known/openid-configuration).

## Run

```bash
mise run setup          # uv sync
mise run stack          # Hydra (+Postgres), Mongo, Redis, app via docker compose
# or on the host:
cp .env.example .env
docker compose up -d hydra mongo redis
mise run dev            # http://127.0.0.1:8000
```

For local use, register a client through Hydra's private admin API at `http://127.0.0.1:4445`. The [local demo](examples/demo-client/index.html) uses a client ID of `demo-html`, a redirect URI of `http://127.0.0.1:9999/`, the `authorization_code` grant, and `token_endpoint_auth_method: none`. Run the demo from its directory with `python -m http.server 9999 --bind 127.0.0.1`. The production embed uses the fixed 21ID issuer and requires HTTPS.

## Endpoints

| Path | Purpose |
|---|---|
| `GET /auth` | Sign-in landing page with a link to the integration guide |
| `GET/POST /auth/login`, `/auth/login/attempt/{id}/...` | Hydra login handler: login form, push/OTP attempt, fallbacks |
| `GET /auth/v1/attempts/{id}` | Attempt status for the page poller (needs the binding cookie) |
| `GET/POST /auth/consent` | Hydra consent handler: scope selection, accept/cancel |
| `GET/POST /auth/device`, `/auth/device/success` | RFC 8628 verification page |
| `GET/POST /auth/logout` | Hydra logout handler |
| `GET /health`, `/health/ready` | Liveness / readiness (Mongo, Redis, Hydra) |

`openapi.json` (committed) describes the JSON API; the HTML handlers are excluded from it.

## Configuration

Environment variables, see [`.env.example`](.env.example). `AUTH_CHANNEL_SECRET` and `SESSION_SECRET` must be ≥ 32 bytes; the built-in dev values are rejected in staging/production.

## Production routing

Route `https://app.21id.uz/auth/*` to this service with the `/auth` prefix intact. Keep the rest of `app.21id.uz` on the portal. Point `https://auth.21id.uz` at Hydra's public service and keep Hydra's admin API private. Set these Hydra variables on the deployment:

```dotenv
URLS_SELF_ISSUER=https://auth.21id.uz
URLS_SELF_PUBLIC=https://auth.21id.uz
URLS_LOGIN=https://app.21id.uz/auth/login
URLS_CONSENT=https://app.21id.uz/auth/consent
URLS_LOGOUT=https://app.21id.uz/auth/logout
URLS_DEVICE_VERIFICATION=https://app.21id.uz/auth/device
URLS_DEVICE_SUCCESS=https://app.21id.uz/auth/device/success
SERVE_PUBLIC_CORS_ENABLED=true
SERVE_PUBLIC_CORS_ALLOWED_ORIGINS=https://app.21id.uz
SERVE_PUBLIC_CORS_ALLOWED_METHODS=GET,POST
SERVE_PUBLIC_CORS_ALLOWED_HEADERS=Authorization,Content-Type
SERVE_PUBLIC_CORS_ALLOW_CREDENTIALS=false
SERVE_PUBLIC_CORS_OPTIONS_PASSTHROUGH=true
```

Keep a specific, nonempty global CORS origin list. Hydra adds the approved client-specific `allowed_cors_origins` for code exchange and UserInfo. Pass `OPTIONS` through to Hydra at the proxy. See the [Hydra CORS implementation](https://github.com/ory/hydra/blob/v26.2.0/x/oauth2cors/cors.go).

On GitHub, set **Settings → Pages → Build and deployment → Source** to **GitHub Actions**. The developer documentation workflow publishes the static guide, `llm.txt`, and generated OpenAPI JSON when the documentation reaches `main`.

## Development

```bash
mise run fmt && mise run check && mise run test
mise run export-openapi     # after any API change
node --test tests/browser/*.test.mjs
```

Tests use in-memory fakes; no Docker needed. Stack: uv, ruff (`select=ALL`), ty, pytest. See [`AGENTS.md`](AGENTS.md).

## Security

Report vulnerabilities per [`SECURITY.md`](SECURITY.md). Pages send a strict CSP (`frame-ancestors 'none'`), POST forms carry a CSRF token, responses are `no-store`.

## License

GPL-3.0, see [`LICENSE`](LICENSE).

### Timed QR sign-in

On a Hydra login challenge the original browser can POST form fields challenge and csrf_token to /auth/qr/issue. It receives a PNG data URI, expires_in (120 seconds), and an independent poll secret. POST poll and csrf_token to /auth/qr/poll every two seconds in the same browser. Responses have status pending, denied, expired, or approved with the Hydra redirect. Regenerating invalidates the previous scan and poll keys. A terminal result can be consumed once.

The QR URL stores only the scan secret in a fragment. The portal presents the registered app, redirect domain and requested scopes before the student decides. Both services need the same Mongo database. Auth creates auth_qr indexes at startup. Grant the portal find and update on auth_qr. The TTL index cleans up expired records, and the services check the deadline independently. Do not log QR values, cookies, challenge URLs, poll requests or form bodies.

See [Campus Atlas](examples/local/README.md) for the loopback demo.
