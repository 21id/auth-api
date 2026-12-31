# Contract: auth-api ⇄ 21ID bot auth channel (v2)

Transport: the shared Redis instance, **Redis Streams**. Both services already use Redis.
Integrity: every message carries `sig` = hex HMAC-SHA256 of the canonical payload using the shared secret `AUTH_CHANNEL_SECRET` (≥32 bytes, same value in both services). Canonical payload = JSON of all fields except `sig`, keys sorted, separators `(",", ":")`, UTF-8. Receivers MUST verify `sig` with a constant-time compare and drop invalid or expired messages (log a warning, no PII). Canonical JSON sorts keys at every level.

Versions: `push_approve` is `v: 2`, `otp` stays `v: 1`. auth-api accepts results with `v: 1` or `v: 2` while the bot rolls out; a `v: 1` approval leaves consent to the web page.

## Stream `21id:auth:requests` (auth-api → bot)

Producer: auth-api `XADD 21id:auth:requests MAXLEN ~ 10000 * data <json>`.
Consumer: bot, consumer group `bot` (create with `MKSTREAM` if missing, start at `$`), `XREADGROUP` block, `XACK` after handling. One field `data` holding the JSON object:

| Field | Type | Notes |
|---|---|---|
| `v` | int | `2` for `push_approve`, `1` for `otp` |
| `type` | `"push_approve"` \| `"otp"` | |
| `attempt_id` | string | 32 hex chars (uuid4 hex) |
| `user_id` | string | Mongo `User._id` hex = OIDC `sub` |
| `telegram_id` | int | from `User.telegram_id` |
| `login` | string | School 21 nickname (`User.nickname`) |
| `client_name` | string | e.g. `CoinPay` |
| `client_domain` | string | host of the registered redirect URI, e.g. `coinpay.uz`; empty for device-flow clients (no redirect URI) — the bot then omits it |
| `numbers` | int[3] | push only: three distinct ints 10–99; one is shown on the web page; bot does NOT know which |
| `channel` | `"telegram"` \| `"email"` | otp only |
| `code` | string | otp only: 6 digits, plaintext for delivery; auth-api stores only its hash |
| `device_hint` | string | ≤80 chars, e.g. `Chrome on macOS`; may be empty |
| `locale` | string | user language if known (`en`,`ru`,`uz`,`uz_new`,`tg`), else empty → bot uses the user's stored language |
| `expires_at` | int | unix seconds; bot must not show or act after this |
| `sig` | string | see above |

`push_approve` adds:

| Field | Type | Notes |
|---|---|---|
| `ip` | string | client IP of the browser asking to sign in; `""` if unknown |
| `city`, `country` | string \| null | English names from the local GeoIP database; null → "location unknown" |
| `device` | string | same value as `device_hint` |
| `app` | object | `{name: string, domain: string, reviewed: bool}` |
| `scopes` | object[] | `{id: string, title: string, sensitive: bool}`; `title` is one string already in the student's language; `openid` omitted; may be empty |
| `consent_mode` | `"none"` \| `"chat"` \| `"page"` | `chat` only if no requested scope is sensitive or belongs to another app; `page` otherwise |
| `consent_url` | null | always null: the consent page exists only after the browser finishes login. `page` means "finish in the browser", with no button |

Bot behaviour:
- `push_approve`: DM `telegram_id`: "Sign in to *{client_name}* ({client_domain})? Device: {device_hint}. Tap the number shown on the screen." Buttons: the three numbers (shuffled) + "Not me". Callback data must fit 64 bytes: `aa:{attempt_id}:{n}` and `aa:{attempt_id}:x`. After a tap or expiry, edit the message to the final state (approved / rejected / expired) and remove buttons. Second taps are ignored.
- `consent_mode: "chat"`: after the number tap, show the app and `scopes`, and collect Allow / Deny (or "review on the page"). Send **one** result with `chosen`, `consent` and `granted_scopes`.
- `otp` + `telegram`: DM the code ("Your 21ID sign-in code for {client_name}: {code}. Never share it."), then emit `delivered`.
- `otp` + `email`: send the code with the bot's existing mailer to the School 21 address used at registration (`{login}@student.21-school.ru`), then emit `delivered`.
- Send failure (blocked bot, SMTP error) → emit `delivery_failed`.

## Stream `21id:auth:results` (bot → auth-api)

Producer: bot `XADD 21id:auth:results MAXLEN ~ 10000 * data <json>`. Consumer: auth-api group `auth-api`.

| Field | Type | Notes |
|---|---|---|
| `v` | int | `2` (`1` still accepted) |
| `attempt_id` | string | |
| `outcome` | `"chosen"` \| `"not_me"` \| `"delivered"` \| `"delivery_failed"` | |
| `chosen` | int \| null | the tapped number for `chosen` |
| `consent` | `"granted"` \| `"denied"` \| `"page"` \| null | v2; only meaningful for `consent_mode: "chat"` |
| `granted_scopes` | string[] | v2; ids from the offered `scopes`, at most 64 |
| `at` | int | unix seconds |
| `sig` | string | |

auth-api decides: `chosen == correct` → approved; wrong number → attempt failed, fallback offered; `not_me` → attempt **locked**, no fallback, audited, and that source IP is blocked for this student (not the whole account); timeout → fallback offered. `delivery_failed` is only audited: the attempt stays pending until it times out, so the browser cannot tell it from a request for an unknown nickname.

## Chat consent

auth-api never trusts `granted_scopes`: it keeps only ids requested by this attempt, ignores the answer unless it offered `chat`, and applies it once, when the same browser (attempt cookie) reaches the consent step of the same login challenge with the same student, client and scope set, and no scope has become sensitive. Anything else shows the consent page.

`consent: "denied"` is terminal, whatever number was tapped: the attempt is denied, the browser cannot complete it and auth-api rejects the Hydra login request (`access_denied`). auth-api finds the attempt at the consent step through the Hydra login `context`.

## Non-goals
No client registration over this channel. No tokens cross it. Bot never receives the correct number.
