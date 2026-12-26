# 21ID OAuth server — execution plan

Status: carried out, kept as history; [`architecture.md`](./architecture.md) describes the current service · 2026-11-12
Design rationale: [`oauth-server-plan.md`](./oauth-server-plan.md). This file is the build order; where they differ, this file wins.

## 0. Decisions locked (2026-11-12)

| # | Decision | Consequence |
|---|---|---|
| D1 | **Ory Hydra** is the authorization server | Protocol endpoints, tokens and keys live in Hydra (+ Postgres). We build the login/consent app, bot integration and resource APIs. |
| D2 | **Face ID deferred** | Not built now. Attaches later as an `AuthMethod` plugin (§6). |
| D3 | **Face ID and ID cards/NFC not built now**; build an extensible auth-method framework | New methods are plugins, not forks (§6). |
| D4 | No School 21 actions/Lavka | No School 21 or Lavka write scopes, no DPoP. Current scopes: `GET /auth/scopes` (includes `messages:send` and cross-app actions). |
| D5 | **Onboarding via the 21ID bot**; 21ID Mongo is the user DB | No web sign-up. A user must be verified in the bot before any OAuth login. |
| D6 | **Public `sub`** = bot `User._id` (Mongo ObjectId hex) | Same `sub` for every client; apps can correlate users. 21ID acts as broker (§8). |
| — | One student = one account | No account switcher. "Not you?" just logs out. |
| — | Login: **Telegram push + number match** by default; fallback **OTP via Telegram or e-mail**; plus **passkey** (P4) | §4. |
| — | **Anonymous device challenge** with TTL for smart devices | §5, RFC 8628 device grant. |

## 1. Architecture

```mermaid
flowchart LR
  C[Client app / device] -->|OIDC| H[Ory Hydra<br/>public :4444]
  H -->|login_challenge / consent_challenge| L[21ID login-consent app<br/>FastAPI + web UI]
  L -->|admin API :4445 private net| H
  L <-->|users, factors, grants audit| M[(Mongo 21ID)]
  H <--> P[(Postgres Hydra)]
  L <-->|signed internal RPC / Redis streams| B[21ID bot]
  B <--> M
  C -->|access token| R[21ID resource API<br/>/userinfo extras, /v1/students]
  R -->|introspect| H
  R --> M
```

Services (all new except bot):
- **hydra** (latest stable at implementation time; verify device-grant support in that version — Ory docs page exists: https://www.ory.com/docs/oauth2-oidc/device-authorization). Admin port on private network only.
- **login-consent app** (`auth-api` repo, replaces current code): Hydra login/consent/logout/device-verification handlers, web UI, auth-method plugins, passkey (WebAuthn) RP.
- **resource API**: student data beyond ID-token claims; validates tokens via Hydra introspection or JWKS.
- **bot**: gets a new internal channel for push-approve and OTP delivery.

## 2. Identity and scopes (student info only)

Source: `bot/app/domain/user/user.py` (`User`). All read-only.

| Scope | Claims | Source field | Consent |
|---|---|---|---|
| `openid` | `sub` | `_id` | locked |
| `profile` | `preferred_username`, `given_name`, `family_name` | `login`, `name`, `surname` | locked |
| `s21:campus` | `s21_campus`, `s21_wave`, `s21_parallel` | `campus`, `className`, `parallelName` | toggle |
| `email` | `email`, `email_verified` | `personal_email` | toggle |
| `phone` | `phone_number`, `phone_number_verified` | `phone_number` | toggle |
| `telegram` | `telegram_id` | `telegram_id` | toggle |

Rules:
- Login only if `is_verified == true` (invariant from `User.validate_verified`: verified ⇒ `telegram_id` set, so Telegram push is always available).
- `email_verified`/`phone_number_verified` = true only if a `VerificationRecord` proves it; otherwise false. Check record types in `app/domain/verification/` during Phase 1.
- `telegram_id` is a cross-service identifier (lets apps message the user via their own bots). Keep it a separate toggleable scope, never in `profile`.
- Claims are read live from Mongo at consent time (Hydra `session.id_token` / `access_token` extras) and in `/userinfo`. Unverified users → `access_denied` with a "finish verification in @bot" page.

## 3. Login/consent app — extensible auth methods (D3)

Mirror the bot's pluggable verification design (`bot/app/domain/verification/`):

```python
class AuthMethod(Protocol):
    id: str                 # "tg_push", "otp_tg", "otp_email", "passkey"; later "face", "id_card"
    amr: list[str]          # RFC 8176 values, e.g. ["swk"], ["otp"], ["hwk","user"]
    acr: str                # "21id:low" | "21id:mid" | "21id:high"
    def available(self, user, ctx) -> bool
    async def start(self, user, ctx) -> Step      # what UI to render
    async def finish(self, user, ctx, input) -> Result
```

- Registry selects methods by `available()` and the client's requested `acr_values`.
- A **flow** is an ordered policy (e.g. `default = [tg_push] → fallback [otp_tg, otp_email]`; `high = [passkey]`). Flows are config, so custom flows (kiosks, cards, device-only) need no code changes in the core.
- Result → `accept login request` in Hydra with `subject=_id`, `amr`, `acr`, `remember` per policy.

## 4. Login methods

### 4.1 Telegram push + number match (default)
1. User enters School 21 login (or it comes from `login_hint`); app looks up user → `telegram_id`.
2. App creates `auth_attempt {id, user_id, client_id, numbers[3], correct, expires 120 s, ip, ua}`; web shows the **correct** number.
3. Bot sends: "Sign in to *{client name}* ({domain}) from {city/UA}? Tap the number shown on screen" + 3 buttons + "Not me".
4. Correct tap → attempt `approved`; web (long-poll/SSE) proceeds. Wrong tap or "Not me" → attempt `denied`, burned; "Not me" also flags the attempt in audit.
5. Number-match **failure** = wrong number, timeout, or Telegram unreachable → offer fallback.

### 4.2 OTP fallback (Telegram or e-mail)
- 6 digits, 5 min TTL, 5 tries, hashed at rest, single use, bound to the `auth_attempt`.
- Telegram channel via bot; e-mail via School 21 address (the existing bot OTP path; reuse or move `mailer/`).
- Lower assurance (`acr=21id:low`, relayable by phishing). Rate-limit per user and per IP.

### 4.3 Passkey (WebAuthn)
- Enrol after a successful login (prompt "Add a passkey"), from the account page.
- RP ID = 21ID domain. `userVerification=required`. Store `factor{type:passkey, credential_id, public_key, sign_count, transports}`.
- Usable as primary login (discoverable credential) and step-up. `acr=21id:high`.

## 5. Anonymous device challenge (smart devices, room booking)

Standard: **OAuth 2.0 Device Authorization Grant, RFC 8628**, natively in Hydra.

Flow:
1. Device (registered client, `grant_types=[device_code]`, public client, no secret, or `private_key_jwt` if it has a secure element) calls `POST /oauth2/device/auth` → `device_code`, `user_code`, `verification_uri_complete`, `expires_in`, `interval`.
2. Device shows a **QR** of `verification_uri_complete` + short `user_code`. Anyone nearby can scan it — that is the "anonymous link".
2. Whoever scans goes through normal login (§4) and consent; the screen says **"Sign in on device: {device name} · {room}"** and shows the user code to compare.
4. Device polls the token endpoint; gets tokens for that student. First successful user wins; code is single use.

Parameters:
- TTL `expires_in` = 120 s (configurable per client); QR refreshes on expiry. Poll `interval` 5 s.
- Device tokens: short access token (≤ 15 min), **no refresh token** by default (shared device), scope limited to what the device client is allowed (e.g. `openid profile s21:campus`).
- Device clients are a separate trust tier `device`: bound to a room/location in client metadata, shown on the consent screen.

Risks and controls:
- **Remote phishing** (attacker shows someone a QR for their own device): mitigated by showing device name + room on consent, short TTL, and the user code to compare. Residual risk accepted for read-only scopes.
- **Shoulder-surf/QR swap** (sticker over the screen): QR is dynamic, so stickers go stale within TTL.
- Rate-limit device auth requests per client.

## 6. Extensible auth sources (Face ID, ID cards — not built now)

Core contract is the `AuthMethod` interface (§3). Nothing below is implemented in P0–P5; the core only guarantees these extension points:

- **Interface**: `id`, `amr` (RFC 8176 values), `acr` level (`21id:low|mid|high`), `available(user, ctx)`, `start(user, ctx) -> Step`, `finish(user, ctx, input) -> Result`.
- **Registry**: methods register by id; selection by `available()` + requested `acr_values`. Enabling a method is config.
- **Flow policies** (config): ordered lists / alternatives per client tier or `acr`, e.g. `high = [passkey | face | id_card]`. No core code change to add a method to a flow.
- **Factor storage**: `factor{user_id, type, ref, created, last_used}`; the method owns what `ref` points to. Core stores no biometric or card secrets.
- **UI**: `Step` is a typed descriptor (`redirect`, `poll`, `form`, `webauthn`, `custom:<id>`); new methods ship a Step renderer, not a new page flow.
- **Enrolment hook**: methods may expose `enrol()`, allowed only after a verified login (Telegram-verified session).

### 6.1 Face ID plugin (later)
- Separate isolated `face-service` (own deployment, DB, keys); login-consent talks to it over a private network only. Plugin = thin client.
- 1:1 verification against the logged-in/claimed user's template, never 1:N search.
- Server-issued challenge session, liveness/PAD plus injection and deepfake detection; encrypted templates only, no raw images kept.
- Enrolment only after a verified login plus explicit biometric consent.
- `amr=["face"]`; `acr=high` only from attested native capture, web capture capped at `mid`.
- **Before start**: DPIA and legal review (Uzbekistan biometric law), consent text and retention policy, vendor/own-stack decision with cost estimate, red-team test set.

### 6.2 ID card plugin (later)
- Variants: campus kiosk reader with cryptographic cards (e.g. DESFire with AES, challenge-response); phone NFC via a native app; FIDO2/CTAP2 cards (reuse WebAuthn path).
- Card UID alone is **never** a factor (cloneable); require a cryptographic challenge-response or FIDO2 assertion.
- Binding: card key/credential registered to the user after verified login; revocation list in `factor`.
- Kiosk readers authenticate to 21ID as `device` tier clients.
- **Before start**: survey of the actual card chips used on campus (type, crypto support, key provisioning), reader hardware choice, native-app decision for phone NFC.

## 7. Consent UI changes (from mock-ups)

- Remove account switcher; keep account chip + "Not you? Log out".
- Groups: "21ID account data" (campus, login, e-mail, phone, Telegram) only. Remove "School 21 account information" and "Actions on your behalf" until such scopes exist.
- Real domain from registered `redirect_uri`; trust badge from client tier; device clients show device name + room.
- Slide-to-authorize + accessible button fallback; Cancel → `error=access_denied`; complaint link localized; `frame-ancestors 'none'`.

## 8. Broker model (public `sub`, D6)

- Same `sub` everywhere → apps can join data on `sub`.
- Phase 5: app-to-app data requests via **RFC 8693 token exchange** or client-credentials + per-resource scopes, with 21ID as policy point. [INFERENCE] Hydra's token-exchange support must be verified; otherwise implemented in the resource API. Not in v1.
- Privacy cost of D6: any two clients can correlate a student. Users must see this in the privacy policy.

## 9. Data model

Hydra Postgres: clients, sessions, codes, tokens, consents, device codes, JWKs.
21ID Mongo (new collections): `auth_attempt`, `otp`, `factor` (passkey, later face/card refs), `client_meta` (tier, owner `user_id`, room/location, complaint contact), `audit`, `abuse_report`. `user` stays bot-owned; login-consent app has **read-only** access to `user`.

## 10. Phases and tasks

| Phase | Deliverables | Exit criteria |
|---|---|---|
| **P0 Contracts** | Bot channel contract exists: [`contracts/bot-auth-channel.md`](./contracts/bot-auth-channel.md). Remaining: OpenAPI for login-consent web/JSON endpoints, resource API; claim schema; threat model update | Contracts reviewed; Hydra version + device-grant + PAR support confirmed in a spike |
| **P1 Foundation** | docker-compose: Hydra + Postgres + login-consent + Mongo + Redis; delete `/v1/verification/*` and old token auth from `auth-api`; client admin via bot (owner = verified user, invite-only creation, admin approval for `trusted`) | `docker compose up` gives working discovery + JWKS |
| **P2 Core login** | Auth-method framework; tg_push+number match; OTP tg/email fallback; consent UI; scopes §2; `/userinfo`; revoke; "Connected apps" in bot | E2E: auth code + PKCE login with a sample client; fallback path tested; cancel → `access_denied` |
| **P3 Device flow** | RFC 8628 client tier, device verification page, QR demo client | Room-booking demo device signs a student in within TTL; expired/used codes rejected |
| **P4 Hardening** | Passkeys; refresh rotation + reuse detection; rate limits; audit; abuse/complaint flow; OpenID conformance suite run | Conformance pass for Basic OP + config OP |
| **P5 Broker** | App-to-app data access (§8) | Separate design review |
| Done differently | Face ID and ID cards sign in through the student portal handoff; Face ID is behind `FACE_SIGNIN_ENABLED` | - |

Owners (per AGENTS.md): P0 contract owner = main; P1–P3 backend (login-consent + bot RPC), frontend (consent UI from components library); P4 qa + security-reviewer; P5 backend.

## 11. Review of this plan

| # | Finding | Severity | Resolution |
|---|---|---|---|
| R1 | Public `sub` + `telegram_id` scope lets any client correlate and contact students across apps | High (privacy) | Accepted by D6; mitigate with toggleable `telegram` scope, privacy policy, per-client audit, admin approval for clients |
| R2 | OTP fallback is phishable (relay), and an attacker can force it by making the push fail | High | Offer fallback only after timeout or Telegram unreachable, never after "Not me" (that locks the attempt); OTP bound to the same `auth_attempt`; rate-limit; `acr=21id:low`; clients needing assurance request `acr=21id:high` |
| R3 | Device flow is phishable by design (RFC 8628 §5.4) | Medium | Read-only scopes, device + room on consent, 120 s TTL, no refresh tokens |
| R4 | Telegram as default factor depends on Telegram availability and account security | Medium | OTP e-mail fallback; promote passkey enrolment after first login |
| R6 | Shared Mongo between bot and login-consent couples schemas | Medium | login-consent read-only on `user`; schema changes owned by bot; contract test on the `User` shape |
| R7 | Hydra version capabilities (device grant, PAR, token exchange) not verified against the release to be pinned | Medium | P0 spike gate |
| R9 | `email_verified` semantics unclear in current bot data | Low | P1 check of `VerificationRecord` types |

## 12. Still open

1. Device token lifetime/scopes per device type (default above).
2. Who can register clients: any verified student via bot (invite-only), or admins only?
