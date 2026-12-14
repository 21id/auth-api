# 21ID OAuth / OIDC server — plan

> Superseded by [`execution-plan.md`](./execution-plan.md) where they differ. §7 (Face ID) and §8 (NFC) are deferred; content kept as reference for future auth-method plugins.

Status: draft for review · 2026-11-12 · owner: auth-api
delivery_mode: standard

Sources: [RFC 9700 OAuth 2.0 Security BCP](https://www.rfc-editor.org/rfc/rfc9700),
[Google OAuth best practices](https://developers.google.com/identity/protocols/oauth2/resources/best-practices),
[Google granular permissions](https://developers.google.com/identity/protocols/oauth2/resources/granular-permissions),
[CEN/TS 18099 injection attack detection](https://standards.iteh.ai/catalog/standards/cen/43336798-87a4-49d1-9a0b-4e74c73345a7/cen-ts-18099-2024),
[BSI TR-03147 injection guidance](https://www.bsi.bund.de/SharedDocs/Downloads/EN/BSI/Publications/TechGuidelines/TR03147/Evaluation_Guidance_Injection_Attacks.html),
[Web NFC support](https://caniuse.com/webnfc).

---

## 1. Review of the proposed flow (diagram)

The overall split is right: the bot handles registration, the API handles auth and consent, and data comes from local and external sources. Five steps need changes before this is a safe OAuth server.

| Step | As drawn | Problem | Change |
|---|---|---|---|
| 7 | Service creates a one-time auth attempt | Good idea, but it's a custom protocol | Make it standard **PAR** (RFC 9126): the client POSTs its params server-to-server and gets a `request_uri`. Tampering with the URL params becomes impossible. |
| 8–13 | OTP sent via the bot, typed into the web page | **Relayable.** A phishing site can proxy the page and the user will type the code there. RFC 9700 §4.15 and Google both warn about this class of attack. | Prefer **Telegram push approve with number matching**: the page shows `47`, the bot shows `12 / 47 / 83` and the user taps 47. Keep OTP as a fallback only. Add passkeys (WebAuthn) as the phishing-resistant default after first login. |
| 14 | Bot reports "consent & verification proved" | The bot is a confidential party, which is fine, but consent belongs on the page the user sees with the client's domain | Authentication may finish in the bot. **Consent is always given on the 21ID web screen** (your mock-up). The bot calls an internal, mTLS- or HMAC-signed endpoint, never the public API. |
| 15 | "Redirect back, returning JWT" | A token in the front channel is the deprecated implicit flow. It leaks via history, referrers and logs. | Redirect returns only `code` + `state` (+ `iss`, RFC 9207). The client exchanges the code at `/token` with **PKCE** and client authentication, and receives `id_token` (JWT), `access_token` and optionally `refresh_token`. |
| 16–18 | Client requests data | Needs a token with defined scopes; external sources must not be reached with user credentials | `GET /userinfo` and resource APIs check the access token's scopes. 21ID calls S21 or FreeIPA with **its own** service credentials, filtered by the user's grant. |
| 4–5 | Bot adds the TG↔student relation | The identity is currently keyed by Telegram | The subject is the Mongo `_id` (as `bot/CLAUDE.md` already says). Use a **pairwise `sub`** per client so apps can't correlate users with each other. |

Existing `auth-api` defects to remove during cutover (from the 2026-11-11 research): `create` crashes on a missing `request_id`; the `verify_approve_` callback has no handler; `/verify` doesn't require consent; there are no ownership checks; registration is open; `/applications/me` leaks the secret hash.
The current `/v1/verification/*` API is **replaced**, not extended.

## 2. Target flow

```mermaid
sequenceDiagram
  participant U as User
  participant C as Client (e.g. Rooms Booking)
  participant AS as 21ID Auth (web)
  participant B as 21ID Bot
  participant API as 21ID API / Resource
  C->>AS: POST /oauth/par (client auth, PKCE challenge, scopes, redirect_uri)
  AS-->>C: request_uri (60 s)
  C->>U: 302 /oauth/authorize?client_id&request_uri
  U->>AS: open auth screen
  AS->>U: choose method (Telegram / passkey / Face / NFC / e-mail OTP)
  AS->>B: push "Sign in to CoinPay?" + number match
  U->>B: tap matching number
  B->>AS: internal signed callback (auth done, amr=tg)
  AS->>U: consent screen (scopes, client domain)
  U->>AS: slide to authorize
  AS-->>U: 302 redirect_uri?code&state&iss
  C->>AS: POST /oauth/token (code, code_verifier, client auth)
  AS-->>C: id_token, access_token (+refresh)
  C->>API: GET /userinfo or /v1/s21/... (Bearer / DPoP)
  API-->>C: data allowed by grant
```

## 3. Protocol decisions (RFC 9700 + Google)

| Topic | Decision |
|---|---|
| Grant types | `authorization_code` with **PKCE S256 required for every client**, `refresh_token`. **No** implicit or password grants. `client_credentials` only for 21ID-internal services. |
| Request | **PAR required** for confidential clients; JAR optional later. |
| Redirect URIs | Exact string match, pre-registered, https only (localhost loopback for dev). No wildcards. |
| CSRF / mix-up | `state` required; `iss` in the response (RFC 9207); `nonce` required when `openid` is requested. |
| Client auth | `private_key_jwt` preferred, `client_secret_basic` allowed. Secrets are shown once and stored hashed. |
| Tokens | Access token: JWT, 10 min, `aud` = the resource. ID token: RS256/ES256, keys in JWKS, rotated. Refresh: rotating, single use, with reuse detection that revokes the family. Max lifetime 30 days, idle 7 days. |
| Sender-constraining | **DPoP** (RFC 9449) optional per client, required for high-risk scopes (`*:write`). Google recommends this too. |
| Step-up | `acr_values`/`max_age`. Write scopes such as `lavka.order:write` require a fresh strong factor (passkey or face, `acr=21id:high`). |
| Consent | **Granular** (Google model): `openid` and the basic profile are mandatory, every other scope can be toggled. **Incremental**: clients request extra scopes when they need them. Remember the grant per client+scope; users revoke it from "Connected apps". |
| Discovery | `/.well-known/openid-configuration`, `/.well-known/jwks.json`. |
| Revocation | RFC 7009 `/oauth/revoke`; RFC 7662 `/oauth/introspect` for resource servers. Back-channel logout later. |
| Hardening | Consent page: `frame-ancestors 'none'`, CSRF token, rate limits per IP/user/client, audit log for every grant. |

### Implementation choice (technical default, overridable)

| Option | Pros | Cons |
|---|---|---|
| **Ory Hydra** (OpenID Certified) + our FastAPI login/consent app — **recommended** | The protocol, PAR, DPoP, rotation and JWKS are done and certified. 21ID only builds the login/consent UI and the factors. | One more service (Go, Postgres). |
| Authlib inside `auth-api` | Single Python service, same stack as the bot. | We would own the protocol correctness, and PAR/DPoP need custom code. |
| Keycloak | Feature-complete; School 21 already uses it upstream. | Heavy, Java. Custom factors (Telegram, face, NFC) are SPI plugins. |

Check current stable versions when implementing (per RULES).

## 4. Scopes ↔ consent screen

Mapped to the mock-up's three groups:

| Group (UI) | Scope | Claims / action | Default |
|---|---|---|---|
| 21ID account data | `openid` | `sub` (pairwise) | mandatory |
| | `profile` | name, avatar, nickname | mandatory |
| | `s21:campus` | campus, wave | toggle |
| | `email` | personal e-mail (+`email_verified`) | toggle |
| | `phone` | phone (+`phone_number_verified`) | toggle |
| School 21 account information | `s21:lavka.balance:read` | Lavka balance | toggle |
| | `s21:idcard:read` | ID card number/status | toggle |
| Actions on your behalf | `s21:lavka.order:write` | create an order | toggle, **step-up + DPoP** |

**Risk:** "actions on your behalf" in School 21 systems means 21ID acts with its own service account on the user's behalf. That needs explicit permission from School 21. 21ID must never hold users' platform passwords.

## 5. Client registration and trust

- Clients are created by an admin or through a developer portal, **not** open self-registration.
- Tiers: `unverified` (shows a warning, limited scopes) → `trusted` ("Trusted application by 21ID" badge after review) → `first-party`.
- Stored per client: name, logo, homepage, privacy-policy URL, ToS URL, redirect URIs, allowed scopes, auth method, JWKS URI, tier, owner contacts.
- Google's policies require the consent screen to show the app name, its domain and its privacy-policy link. Adopt the same.
- "Подать жалобу на сервис" (report this service) → creates an abuse ticket linked to the `client_id`; an admin can suspend the client and revoke its tokens.

## 6. Authentication methods (factors)

| Method | Assurance | Phishing-resistant | Use |
|---|---|---|---|
| Telegram push + number match | medium | partly | default |
| E-mail OTP (School 21 mail) | low | no | fallback, recovery |
| Passkey (WebAuthn) | high | **yes** | offered after first login |
| Face (1:1, liveness + IAD) | high | yes, if IAD passes | step-up, passwordless on campus |
| NFC ID card | high (possession) | yes, with crypto cards | campus kiosks, step-up |

Every login records `amr`/`acr` in the session and the ID token. Clients can require a minimum `acr`.

## 7. Face ID plan (replaces `21face` demo) — DEFERRED, not in current scope

### 7.1 Threats
- **Presentation attacks**: printed photo, screen replay, mask. Covered by PAD, tested to ISO/IEC 30107-3.
- **Injection attacks**: deepfake through a virtual camera, an emulator, a hooked SDK or a tampered API call. Covered by IAD, tested to CEN/TS 18099 and BSI TR-03147. Liveness alone doesn't stop injection.
- Replay of a captured, valid session; 1:N enumeration; theft of templates.

### 7.2 Controls (layered)
1. **Server-issued challenge.** Every capture starts with `POST /face/sessions` → `session_id`, nonce, random action sequence (turn left, blink, move closer) and a random screen-colour flash sequence. Valid for 60 s, single use.
2. **Active + passive liveness.** Actions must match the challenge order and timing. Passive checks: texture, moiré, depth from motion, and the reflection of the flashed colours on the face (fails for screens and injected streams that don't react).
3. **Injection attack detection.**
   - *Native/Mini-App path:* platform attestation (Play Integrity / App Attest). The SDK signs frames with the session nonce and checks for emulator, root, hooks and virtual cameras.
   - *Web path:* virtual-camera device-label heuristics, frame-timing jitter analysis, colour-flash response, and a deepfake-artifact classifier. Web is lower assurance, so it gets `acr=21id:medium` at most.
4. **Deepfake classifier** (anti-AI) on the server, applied to frames and to the flash-response signal. Version the model and retrain it on new generators.
5. **1:1 only.** Match against the claimed user's template, never a gallery search. Tune the threshold to a target FAR of ≤1:10 000 and measure FRR on real campus data.
6. **Risk signals.** Combine the scores with device, IP and velocity. Several failures trigger a cooldown and fallback to another factor.

### 7.3 Enrollment
- Only after the account is verified (OTP or Telegram), with explicit biometric consent. Record the version and timestamp.
- Optional anchor: match against the official School 21 photo or ID card photo, if School 21 permits.
- Store **only templates**, encrypted (envelope key in KMS/Vault), in a separate service and DB. No raw images after processing. No `pickle`.
- User can delete; automatic purge after N months of inactivity. A DPIA is needed under the Uzbekistan personal-data law (ZRU-547) — legal check required.

### 7.4 Infrastructure

```mermaid
flowchart LR
  UI[Auth page / Mini App / native] -->|frames + nonce| GW[face-gateway<br/>rate limit, mTLS]
  GW --> LV[liveness + IAD workers<br/>GPU]
  GW --> DF[deepfake classifier]
  LV --> M[matcher 1:1]
  DF --> M
  M --> TS[(template store<br/>encrypted, isolated)]
  M -->|signed result, scores, acr| AS[21ID Auth]
  AS --> AUD[(audit log)]
```

Build vs buy (product/budget decision):

| Option | Pros | Cons |
|---|---|---|
| Vendor SDK with 30107-3 + 18099 test letters (e.g. iProov, FaceTec, HyperVerge, Aware) | Certified PAD + IAD; fastest | Cost per check; data leaves our infra unless on-prem |
| Self-hosted open models (InsightFace/ArcFace + open PAD) | Data stays local; cheap | No certification; IAD must be built in-house; ongoing ML work |
| Hybrid: self-hosted matcher, vendor liveness | Templates stay local | Two integrations |

## 8. NFC plan — DEFERRED, not in current scope

Facts:
- **Web NFC** is Chrome on Android only and reads NDEF only. There is no iOS Safari support; iOS needs a native app with Core NFC.
- A card **UID or NDEF payload alone can be cloned**. It is not an authenticator.

Options:

| Option | How it works | Security | Needs |
|---|---|---|---|
| A. Campus kiosk / reader (PC/SC, ACR122U-class) | Card tapped on a 21ID reader at the entrance or a terminal; kiosk shows a QR or approves a pending login | Strong when the card is a crypto card (DESFire EV2/EV3 mutual auth, AES keys in SAM/HSM) | Hardware; card type and keys from School 21 |
| B. Phone reads the card (native app, Android + iOS) | App does challenge-response with the card | Same as A, needs app distribution | Native app, card keys |
| C. Card stores an FIDO2/passkey (NFC security key form factor) | Standard WebAuthn over NFC | Highest, phishing-resistant, works on iOS and Android browsers | New cards |
| D. UID/NDEF read via Web NFC | Read only | **Weak (clonable)**: only as a convenience hint, never as a factor | — |

Recommendation: A for campus presence and step-up; C if new cards are issued. **Prerequisite:** find out which chip the current School 21 ID cards use and whether School 21 will share keys or issue 21ID applications on the card.

## 9. Consent UI/UX review (mock-ups)

Keep:
- Account chip at the top, app name and trust badge, three grouped scope sections, explicit Cancel, the complaint link.

Change:
1. **Show the real redirect domain**, taken from the registered `redirect_uri` rather than client-supplied text. Unverified apps get a warning instead of the green badge.
2. **Add an account switcher** ("Not you? Switch account") under the avatar.
3. **Per-scope toggles** for optional scopes (§4). Mandatory scopes are locked.
4. **Mark write actions** visually as sensitive (warning colour). Tapping them may trigger step-up (face or passkey) before the slide.
5. **Slide to authorize**: good friction against accidental taps, but it needs an accessible fallback (a button for VoiceOver/TalkBack and keyboard users). Frame 4's filled green state with no label is ambiguous; keep the "Authorizing…" text in it.
6. **Cancel** → `error=access_denied` redirect to the client, not a dead end.
7. **Language**: the complaint link is Russian while the rest is English. Use the user's locale (en/ru/uz/uz_new/tg, same as the bot).
8. Add links to the client's privacy policy and ToS, plus "Manage access later in 21ID → Connected apps".
9. Security: `frame-ancestors 'none'`, no auto-submit, rate-limited slide endpoint.
10. Also needed: the same screen inside a **Telegram Mini App** (login started in the bot), plus error and expired-request screens.

## 10. Data model (new collections)

- `oauth_client`: see §5.
- `grant`: user_id, client_id, scopes[], created/updated, revoked_at.
- `auth_session`: user_id, amr[], acr, device, ip, expires.
- `auth_request` (PAR): request_uri, client_id, params, PKCE challenge, state, nonce, expires 60 s.
- `auth_code`: hash, request ref, user, scopes, expires 60 s, used.
- `refresh_token`: hash, family_id, client, user, scopes, dpop_jkt, rotated_from, revoked.
- `factor`: user_id, type (tg, email, passkey, face, nfc), metadata (WebAuthn credential, face template ref, card ref).
- `consent_audit` and `abuse_report`.
- Mongo `user` stays owned by the bot. Both services share one domain schema; the TG↔user link is just a `factor`.

(If Hydra is chosen, protocol tables live in its Postgres; Mongo keeps users, factors, face/NFC refs and audit.)

## 11. Phases

1. **Foundation**: pick the AS (Hydra vs Authlib), OpenAPI contract for login/consent/internal bot callbacks, client registry plus admin tooling, JWKS and key rotation. Retire `/v1/verification/*`.
2. **Core OIDC**: PAR, auth code + PKCE, token, userinfo, revoke, introspect, discovery. Telegram push with number match, e-mail OTP fallback. Consent UI (§9). Connected-apps page.
3. **Hardening**: passkeys, DPoP, refresh rotation with reuse detection, rate limits, audit, abuse flow, conformance run with the OpenID conformance suite.
4. **School 21 data scopes**: Lavka read, then write with step-up (after School 21 agreement).
5. **Face**: vendor/self-host PoC, threat tests (prints, replays, virtual cam, deepfake), DPIA, campus pilot.
6. **NFC**: card survey, kiosk pilot (option A), then option C if cards are reissued.

## 12. Open decisions (need your call)

1. AS engine: Hydra (recommended) vs Authlib vs Keycloak.
2. Face: buy vs self-host vs hybrid; budget per check.
3. NFC: which School 21 card chip; kiosk vs phone vs FIDO2 cards.
4. Which School 21 data and actions are in scope (Lavka, others), and School 21's permission for them.
5. Client onboarding: invite-only vs a public developer portal with review.
6. Pairwise vs public `sub` for first-party School 21 apps.
