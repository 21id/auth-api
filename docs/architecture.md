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
    B->>A: GET /login?login_challenge
    B->>A: POST /login (student login)
    A->>R: request (attempt, number) signed
    R->>T: push with 3 numbers
    A-->>B: attempt page shows the number, polls /v1/attempts/{id}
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
    P -->|wrong_number, delivery_failed, timeout, too_many_tries| F[offer OTP via Telegram or e-mail]
    F -->|code ok| OK
    F -->|5 wrong tries| X[failed]
```

Each method run is a new attempt linked by `previous_id`; the binding cookie ties all of them to one browser.

## Device flow

The device shows a QR code to Hydra's verification URL (`/device`). The student confirms the user code, logs in as above, and consents (device name and room from client metadata are shown on the consent page). The user code lives 120 s.

## Data

- `user` (bot-owned, read-only): `_id` = public `sub`, `nickname`, `name`, `surname`, `campus`, `wave_name`, `parallel`, `personal_email`, `phone_number`, `telegram_id`, `is_verified`, `language`.
- `auth_attempt` (TTL-indexed) and `audit` (this service).
- Consent claims are put into the ID token by scope. Only known scopes that are registered for the client are granted; Hydra stores the grant, so introspection returns exactly it.
- Cross-app scopes (`app_actions`, owned by web-app) are read-only here; unapproved ones work for sandbox clients only.
- `security_events` (shared with web and bot, 365 days) records sign-in, consent, QR, passkey and factor revocation.
