# Architecture

```mermaid
flowchart LR
    Client[OAuth client] -->|authorize + PKCE| Hydra
    Hydra -->|login/consent/logout/device challenge| App[auth-api]
    App -->|admin API| Hydra
    App <-->|Redis streams, HMAC| Bot[21ID bot]
    Bot -->|push / OTP| TG[Telegram / e-mail]
    App --> Mongo[(21ID Mongo)]
    Bot --> Mongo
```

## Login with push and number match

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as auth-api
    participant R as Redis streams
    participant T as Bot
    participant H as Hydra
    B->>A: GET /auth/login?login_challenge
    B->>A: POST /auth/login (student login)
    A->>R: request (attempt, number) signed
    R->>T: push with 3 numbers
    A-->>B: attempt page shows the number, polls /auth/v1/attempts/{id}
    T->>R: result (approved | wrong_number | not_me | ...)
    R->>A: result, verified and consumed
    B->>A: POST complete (binding cookie)
    A->>H: accept login (sub, amr, acr)
    H-->>B: redirect to consent
```

## Fallback rules

```mermaid
flowchart TD
    P[push attempt] -->|approved| OK[accept login]
    P -->|not_me| L[lock challenge]
    P -->|wrong_number, timeout, too_many_tries| F[offer OTP via Telegram or e-mail]
    F -->|code ok| OK
    F -->|5 wrong tries| X[failed]
```

Each method run is a new attempt linked by `previous_id`; the binding cookie ties all of them to one browser.

## Device flow

The device shows a QR code to Hydra's verification URL (`/auth/device`). The student confirms the user code, logs in as above, and consents (device name and room from client metadata are shown on the consent page). The user code lives 120 s.

## QR sign-in

The browser that started the login posts `challenge` and `csrf_token` to `/auth/qr/issue`
and gets a QR image, `expires_in` (120 seconds) and a poll secret, which it sends to
`/auth/qr/poll` every two seconds. The answer is pending, denied, expired or approved with
the Hydra redirect, and an answer is given once. A new code cancels the previous one.

The QR holds only a scan secret, in the URL fragment. The portal shows the app, redirect
domain and permissions before the student decides. Never log QR values, cookies, challenge
URLs, poll requests or form bodies.

## Portal handoff

The portal checks the student and returns a short-lived form token through
`POST /auth/portal/complete`. It counts only in the browser that has the cookie set at
login.

## Remembered sign-in and consent

Hydra remembers a sign-in for `REMEMBER_LOGIN_SECONDS`, 30 days like a portal session, and
does not extend it. While it lives, `/auth/login` shows no page. The consent page puts the ID
of the Hydra login session in the `__Host-21id_login` cookie; the portal shares the host and
ends that session when the student signs out or changes the active account. A QR sign-in is
not remembered: it is often made on somebody else's computer.

An answer on the consent page is remembered for `REMEMBER_CONSENT_SECONDS`, including scopes
that were left off. The only record is Hydra's consent session, so revoking an app forgets the
answer. The student is asked again when the app requests a scope it has not asked for before,
when a scope became required, or when the app sends `prompt=consent`. There is always a page
for a device code, a redirect address that is not `https`, the CLI, and `apps:manage`.

## Sandbox clients

Each sandbox client has its own ID, `subject_type: pairwise` and `metadata.test_app_id`.
Only the app's owner and accepted testers can sign in; granted scopes return made-up values
and a subject that is stable for that client. Hydra keeps the real subject so that consent
can be revoked.

## Token claims

Access tokens of the docs and CLI clients carry `auth_time` in the introspection `ext`: the
time the student actually signed in. A remembered or QR sign-in has none, so it does not
count as recent; `prompt=login` gives a new value.

## Data

- `user` (bot-owned, read-only): `_id` = public `sub`, `nickname`, `name`, `surname`, `campus`, `wave_name`, `parallel`, `personal_email`, `phone_number`, `telegram_id`, `is_verified`, `language`, `account_type` (`adm` or `sup` for staff without a School 21 login, absent for students; grants no rights).
- `auth_attempt` (TTL-indexed) and `audit` (this service).
- Consent claims are put into the ID token by scope. Only known scopes that are registered for the client are granted; Hydra stores the grant, so introspection returns exactly it.
- Cross-app scopes (`app_actions`, owned by web-app) are read-only here; unapproved ones work for sandbox clients only.
- `security_events` (shared with web and bot, 365 days) records sign-in, consent, QR, passkey and factor revocation.
