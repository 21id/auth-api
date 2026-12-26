# 21ID auth-api

OAuth 2.0 / OpenID Connect login and consent service for [21ID](https://github.com/21id), the School 21 student identity.
[Ory Hydra](https://www.ory.sh/hydra/) is the OAuth/OIDC server; this FastAPI service implements its login, consent, logout and device-verification handlers. The bot and student portal share the 21ID student records and this service reads them.

- Login with Telegram, QR, a school email code, or Face ID through the student portal. Optional hardware methods support passkeys and 21ID Original cards.
- Anonymous device sign-in: RFC 8628 device grant with a QR code, 120 s code lifetime.
- Read-only scopes: `openid`, `profile` (login, name, surname), `s21:campus` (campus, wave, parallel), `email` (personal e-mail), `phone`, `telegram` (Telegram ID). Public `sub` is the user's Mongo `_id` in hex. `offline_access` is optional and allows ongoing access when the student explicitly grants it.
- The bot talks to this service over Redis streams, HMAC-signed: [`docs/contracts/bot-auth-channel.md`](docs/contracts/bot-auth-channel.md).

See the [developer guide](https://docs.21id.uz/), [`llms.txt`](https://docs.21id.uz/llms.txt), [architecture](docs/architecture.md), and [ADRs](docs/adr/).

## Embed the 21ID sign-in button

Submit the application's HTTPS origin and exact callback URL through the [21ID portal](https://app.21id.uz/). Once approved, include the script below on your sign-in page and on the registered callback page. Both pages share the registered origin.

```html
<script defer src="https://app.21id.uz/auth/static/button.js"
        data-client-id="YOUR_CLIENT_ID"
        data-redirect-uri="https://example.org/callback"
        data-scope="openid profile"></script>
```

Add `data-variant="2"` to put the 21ID logo on the right. If you set a CSP, allow `https://app.21id.uz` in `script-src`, `style-src`, and `img-src`, and `https://auth.21id.uz` in `connect-src`.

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

For local use, register a client through Hydra's private admin API at `http://127.0.0.1:4445`. The [local demo](examples/demo-client/index.html) uses a client ID of `demo-html`, a redirect URI of `http://127.0.0.1:9999/`, `allowed_cors_origins` of `http://127.0.0.1:9999`, the `authorization_code` grant, and `token_endpoint_auth_method: none`. Run the demo from its directory with `python -m http.server 9999 --bind 127.0.0.1`. The production embed uses the fixed 21ID issuer and requires HTTPS.

## Endpoints

| Path | Purpose |
|---|---|
| `GET /auth` | Sign-in landing page with a link to the integration guide |
| `GET/POST /auth/login`, `/auth/login/attempt/{id}/...` | Hydra login handler: login form, push/OTP attempt, fallbacks |
| `GET /auth/v1/attempts/{id}` | Attempt status for the page poller (needs the binding cookie) |
| `GET/POST /auth/consent` | Choose permissions, cancel, or change accounts |
| `POST /auth/portal/complete` | Finish verification in the browser that started the OAuth request |
| `GET /auth/scopes` | Available permissions with localized labels and required flags |
| `POST /auth/qr/issue`, `/auth/qr/poll` | Timed QR sign-in: issue a code, poll its status |
| `GET/POST /auth/device`, `/auth/device/success` | RFC 8628 verification page |
| `GET/POST /auth/logout` | Hydra logout handler |
| `GET /health`, `/health/ready` | Liveness / readiness (Mongo, Redis, Hydra) |

`openapi.json` (committed) describes the JSON API; the HTML handlers are excluded from it.

## Configuration

See [`.env.example`](.env.example) for environment variables. Set `HYDRA_PUBLIC_URL` to Hydra's public issuer and `PORTAL_ORIGIN` to the student portal origin. `AUTH_CHANNEL_SECRET` and `SESSION_SECRET` must each be at least 32 bytes in staging and production. Rotating `SESSION_SECRET` changes sandbox subjects.

- `TRUSTED_PROXIES`: CIDRs of the reverse proxies in front of the service. `X-Forwarded-For` is read only from them, and every limit and audit entry uses the resulting client IP. Required in staging and production: without it, everyone behind a proxy shares one address.
- `GEOIP_DATABASE_PATH`: optional local city database (`.mmdb`) for the place shown with a sign-in request. No external lookups; without it the place is "location unknown".
- `FACE_SIGNIN_ENABLED`, `DOCS_CLIENT_ID`: offer Face ID on the sign-in page; the only client that may ask for `apps:manage`.
- `CLI_CLIENT_ID`: built-in public client of 21ID CLI (device flow; `openid profile offline_access apps:manage` only, consent is asked every time). Create or update it on each deployment with `python -m app.register_cli`.
- `HYDRA_INTERNAL_PUBLIC_URL`: Hydra public API as seen from this service. With it set, and the reverse proxy sending `<issuer>/oauth2/device/auth` here instead of Hydra, the device page shows the address and place of the device that asked for the code. Without the route the page shows only the warning.
- Access tokens of the `DOCS_CLIENT_ID` and `CLI_CLIENT_ID` clients carry `auth_time` in the introspection `ext`: epoch seconds of the student's actual sign-in, not of the consent. A remembered or QR sign-in has none, so the console treats it as not recent; `prompt=login` produces a new value.

See the [hardware authentication contract](docs/contracts/hardware-auth.md) for optional passkey and card settings, private routes, storage access, and reader integration.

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
SERVE_PUBLIC_CORS_ALLOWED_ORIGINS=https://docs.21id.uz
SERVE_PUBLIC_CORS_ALLOWED_METHODS=GET,POST
SERVE_PUBLIC_CORS_ALLOWED_HEADERS=Authorization,Content-Type
SERVE_PUBLIC_CORS_ALLOW_CREDENTIALS=false
SERVE_PUBLIC_CORS_OPTIONS_PASSTHROUGH=true
OIDC_SUBJECT_IDENTIFIERS_SUPPORTED_TYPES=public,pairwise
# Generate a persistent deployment-specific secret of at least 16 characters.
OIDC_SUBJECT_IDENTIFIERS_PAIRWISE_SALT=...
```

Keep a specific, nonempty global CORS origin list. Hydra adds the approved client-specific `allowed_cors_origins` for code exchange and UserInfo. Pass `OPTIONS` through to Hydra at the proxy. See the [Hydra CORS implementation](https://github.com/ory/hydra/blob/v26.2.0/x/oauth2cors/cors.go).

On GitHub, set **Settings → Pages → Build and deployment → Source** to **GitHub Actions**. The developer documentation workflow publishes the static guide, `llm.txt`, and generated OpenAPI JSON when the documentation reaches `main`.

## Student portal integration

Portal verification returns a short-lived form token through `POST /auth/portal/complete`. The browser must still have the cookie set at login. The auth service and portal must use the same Mongo database. Give the auth service read and delete permissions on `web_handoffs`, insert access to `web_auth_photos`, read access to `web_profiles`, `web_apps`, and `web_test_invites`, and read/write/index access to `auth_portal_bindings`. The portal serves profile photos and app icons through same-origin routes.

The permission catalog is defined in `app/application/claims.py`. The catalog drives consent, claim selection and the portal's `GET /auth/scopes` consumer. Add a localized `scope_<id>` label in all three locales when adding a permission.

## Sandbox clients

The developer portal registers each sandbox client with a separate ID, `subject_type: pairwise`, and `metadata.test_app_id`. Only the application owner and accepted testers can grant access while testing is enabled. A sandbox returns synthetic values for granted scopes and a stable client-specific OIDC subject. Hydra keeps the internal student subject for consent revocation. Configure pairwise subjects on Hydra before enabling sandbox clients. [Ory subject identifiers](https://www.ory.com/docs/hydra/guides/openid)

## Development

```bash
mise run fmt && mise run check && mise run test
mise run export-openapi     # after any API change
node --test tests/browser/*.test.mjs
```

Tests use in-memory fakes; no Docker needed. Stack: uv, ruff (`select=ALL`), ty, pytest. See [`AGENTS.md`](AGENTS.md).

## Timed QR sign-in

On a Hydra login challenge the original browser can POST form fields challenge and csrf_token to /auth/qr/issue. It receives a PNG data URI, expires_in (120 seconds), and an independent poll secret. POST poll and csrf_token to /auth/qr/poll every two seconds in the same browser. Responses have status pending, denied, expired, or approved with the Hydra redirect. Regenerating invalidates the previous scan and poll keys. A terminal result can be consumed once.

The QR URL stores only the scan secret in a fragment. The portal presents the registered app, redirect domain and requested scopes before the student decides. Both services need the same Mongo database. Auth creates auth_qr indexes at startup. Grant the portal find and update on auth_qr. The TTL index cleans up expired records, and the services check the deadline independently. Do not log QR values, cookies, challenge URLs, poll requests or form bodies.

See [Campus Atlas](examples/local/README.md) for the loopback demo.

## Security

Report vulnerabilities per [`SECURITY.md`](SECURITY.md). Pages send a strict CSP (`frame-ancestors 'none'`), standard POST forms carry a CSRF token, the portal handoff checks the browser origin and binding, and responses are `no-store`.

## License

GPL-3.0, see [`LICENSE`](LICENSE).
