# Contract: auth-api ⇄ 21ID bot auth channel (v1, frozen)

Transport: the shared Redis instance, **Redis Streams**. Both services already use Redis.
Integrity: every message carries `sig` = hex HMAC-SHA256 of the canonical payload using the shared secret `AUTH_CHANNEL_SECRET` (≥32 bytes, same value in both services). Canonical payload = JSON of all fields except `sig`, keys sorted, separators `(",", ":")`, UTF-8. Receivers MUST verify `sig` with a constant-time compare and drop invalid or expired messages (log a warning, no PII).

## Stream `21id:auth:requests` (auth-api → bot)

Producer: auth-api `XADD 21id:auth:requests MAXLEN ~ 10000 * data <json>`.
Consumer: bot, consumer group `bot` (create with `MKSTREAM` if missing, start at `$`), `XREADGROUP` block, `XACK` after handling. One field `data` holding the JSON object:

| Field | Type | Notes |
|---|---|---|
| `v` | int | `1` |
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

Bot behaviour:
- `push_approve`: DM `telegram_id`: "Sign in to *{client_name}* ({client_domain})? Device: {device_hint}. Tap the number shown on the screen." Buttons: the three numbers (shuffled) + "Not me". Callback data must fit 64 bytes: `aa:{attempt_id}:{n}` and `aa:{attempt_id}:x`. After a tap or expiry, edit the message to the final state (approved / rejected / expired) and remove buttons. Second taps are ignored.
- `otp` + `telegram`: DM the code ("Your 21ID sign-in code for {client_name}: {code}. Never share it."), then emit `delivered`.
- `otp` + `email`: send the code with the bot's existing mailer to the School 21 address used at registration (`{login}@student.21-school.ru`), then emit `delivered`.
- Send failure (blocked bot, SMTP error) → emit `delivery_failed`.

## Stream `21id:auth:results` (bot → auth-api)

Producer: bot `XADD 21id:auth:results MAXLEN ~ 10000 * data <json>`. Consumer: auth-api group `auth-api`.

| Field | Type | Notes |
|---|---|---|
| `v` | int | `1` |
| `attempt_id` | string | |
| `outcome` | `"chosen"` \| `"not_me"` \| `"delivered"` \| `"delivery_failed"` | |
| `chosen` | int \| null | the tapped number for `chosen` |
| `at` | int | unix seconds |
| `sig` | string | |

auth-api decides: `chosen == correct` → approved; wrong number → attempt failed, fallback offered; `not_me` → attempt **locked**, no fallback, audited; timeout or `delivery_failed` → fallback offered.

## Non-goals
No client registration over this channel. No tokens or consent cross it. Bot never receives the correct number.
