# Deployment

[`.env.example`](../.env.example) describes every setting. `AUTH_CHANNEL_SECRET` and
`SESSION_SECRET` need at least 32 bytes each; changing `SESSION_SECRET` changes sandbox
subjects.

## Settings that need more than a value

- `TRUSTED_PROXIES`: CIDRs of the reverse proxies. `X-Forwarded-For` is read only from
  them, and every limit and audit entry uses the result. Required in staging and
  production, otherwise everyone behind the proxy shares one address.
- `CAMPUS_NETWORKS`: CIDRs of campus networks, where many students share one address. Only
  the per-address limits grow there, by `CAMPUS_IP_MULTIPLIER`; per-student limits stay. Set
  the same list in web-app.
- `MAX_ATTEMPTS_PER_CHALLENGE`: 5 by default. "Back" and "Other ways" continue the same login
  request, so an older value of 3 ends sign-ins early.
- `CLI_CLIENT_ID`, `PORTAL_CLIENT_ID`: run `python -m app.register_cli` on each deployment to
  create or update both clients. The student portal signs in through these pages; its redirect
  URI is `<PORTAL_ORIGIN>/api/signin/callback`, so run it before deploying web-app.
- `HYDRA_INTERNAL_PUBLIC_URL`: Hydra's public API as this service reaches it. Also route
  `<issuer>/oauth2/device/auth` here instead of to Hydra; the device page then shows the
  address and place of the device that asked for the code. Without it the page shows only
  the warning.
- Passkeys, cards and issuance: [hardware authentication](contracts/hardware-auth.md).

## Routing

- `https://app.21id.uz/auth/*` goes to this service with the `/auth` prefix kept, except
  the private routes named in the [hardware contract](contracts/hardware-auth.md). The rest
  of `app.21id.uz` is the portal.
- `https://auth.21id.uz` is Hydra's public service. Its admin API stays private.

Hydra settings:

```dotenv
URLS_SELF_ISSUER=https://auth.21id.uz
URLS_SELF_PUBLIC=https://auth.21id.uz
URLS_LOGIN=https://app.21id.uz/auth/login
URLS_CONSENT=https://app.21id.uz/auth/consent
URLS_LOGOUT=https://app.21id.uz/auth/logout
# Without these two Hydra shows its own technical pages
URLS_POST_LOGOUT_REDIRECT=https://app.21id.uz/auth/logout/success
URLS_ERROR=https://app.21id.uz/auth/error
URLS_DEVICE_VERIFICATION=https://app.21id.uz/auth/device
URLS_DEVICE_SUCCESS=https://app.21id.uz/auth/device/success
SERVE_PUBLIC_CORS_ENABLED=true
SERVE_PUBLIC_CORS_ALLOWED_ORIGINS=https://docs.21id.uz
SERVE_PUBLIC_CORS_ALLOWED_METHODS=GET,POST
SERVE_PUBLIC_CORS_ALLOWED_HEADERS=Authorization,Content-Type
SERVE_PUBLIC_CORS_ALLOW_CREDENTIALS=false
SERVE_PUBLIC_CORS_OPTIONS_PASSTHROUGH=true
OIDC_SUBJECT_IDENTIFIERS_SUPPORTED_TYPES=public,pairwise
# A persistent secret of at least 16 characters
OIDC_SUBJECT_IDENTIFIERS_PAIRWISE_SALT=...
```

Keep the global CORS origin list specific and not empty; Hydra adds each client's own
`allowed_cors_origins` ([implementation](https://github.com/ory/hydra/blob/v26.2.0/x/oauth2cors/cors.go)).
The proxy must pass `OPTIONS` through to Hydra.

## Shared Mongo database

This service, the portal and the bot use one database.

| Access for this service | Collections |
| --- | --- |
| Read | `user`, `web_profiles`, `web_apps`, `web_test_invites`, `app_actions` |
| Read, delete | `web_handoffs` |
| Insert | `web_auth_photos` |
| Read, write, index | `auth_portal_bindings`, `auth_attempt`, `auth_challenge`, `auth_qr`, `audit`, `security_events` |

The portal needs find and update on `auth_qr`.
