# 21ID auth-api

OAuth 2.0 / OpenID Connect login and consent service for [21ID](https://github.com/), the School 21 student identity.
[Ory Hydra](https://www.ory.sh/hydra/) is the OAuth/OIDC server; this FastAPI service implements its login, consent, logout and device-verification handlers. Students are the users of the 21ID Mongo database (owned by the bot); onboarding happens only in the Telegram bot.

- Login: Telegram push with number matching (default); fallback one-time code via Telegram or e-mail; passkeys planned.
- Anonymous device sign-in: RFC 8628 device grant with a QR code, 120 s code lifetime.
- Read-only scopes: `openid`, `profile` (login, name, surname), `s21:campus` (campus, wave, parallel), `email` (personal e-mail), `phone`, `telegram` (telegram id). Public `sub` = the user's Mongo `_id` hex.
- The bot talks to this service over Redis streams, HMAC-signed: [`docs/contracts/bot-auth-channel.md`](docs/contracts/bot-auth-channel.md).

See [`docs/architecture.md`](docs/architecture.md) and [`docs/adr/`](docs/adr/).

## Run

```bash
mise run setup          # uv sync
mise run stack          # Hydra (+Postgres), Mongo, Redis, app via docker compose
# or on the host:
cp .env.example .env
docker compose up -d hydra mongo redis
mise run dev            # http://127.0.0.1:8000
```

Register a client against the Hydra admin API (`http://127.0.0.1:4445`) with `token_endpoint_auth_method`, PKCE (S256, enforced by `hydra/hydra.yml`) and optional `metadata` (`name`, `room` shown on the consent page).

## Endpoints

| Path | Purpose |
|---|---|
| `GET/POST /auth/login`, `/auth/login/attempt/{id}/...` | Hydra login handler: login form, push/OTP attempt, fallbacks |
| `GET /auth/v1/attempts/{id}` | Attempt status for the page poller (needs the binding cookie) |
| `GET/POST /auth/consent` | Hydra consent handler: scope selection, accept/cancel |
| `GET/POST /auth/device`, `/auth/device/success` | RFC 8628 verification page |
| `GET/POST /auth/logout` | Hydra logout handler |
| `GET /health`, `/health/ready` | Liveness / readiness (Mongo, Redis, Hydra) |

`openapi.json` (committed) describes the JSON API; the HTML handlers are excluded from it.

## Configuration

Environment variables, see [`.env.example`](.env.example). `AUTH_CHANNEL_SECRET` and `SESSION_SECRET` must be ≥ 32 bytes; the built-in dev values are rejected in staging/production.

## Development

```bash
mise run fmt && mise run check && mise run test
mise run export-openapi     # after any API change
```

Tests use in-memory fakes; no Docker needed. Stack: uv, ruff (`select=ALL`), ty, pytest. See [`AGENTS.md`](AGENTS.md).

## Security

Report vulnerabilities per [`SECURITY.md`](SECURITY.md). Pages send a strict CSP (`frame-ancestors 'none'`), POST forms carry a CSRF token, responses are `no-store`.

## License

GPL-3.0, see [`LICENSE`](LICENSE).
