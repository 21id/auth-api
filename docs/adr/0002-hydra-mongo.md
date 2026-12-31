# ADR 0002: Ory Hydra as the OAuth server, Mongo as the user store

Status: accepted

## Decision
- Ory Hydra v26.2.0 is the OAuth/OIDC server; auth-api only implements login, consent, logout and device verification.
- Users live in the 21ID Mongo `user` collection owned by the bot. Onboarding only via the bot. Public `sub` is `User._id` hex; one student = one account.
- Login uses a Telegram push with number matching; OTP via Telegram or e-mail is the fallback; `not_me` locks the challenge. Methods are pluggable (`AuthMethod`); Face ID, passkeys and ID cards come in through the student portal handoff.
- Bot channel: HMAC-signed Redis streams (`docs/contracts/bot-auth-channel.md`).
- Scopes come from one registry (`GET /auth/scopes`): student information, `messages:send`, `apps:manage` and approved cross-app actions. No Lavka scopes.

## Deviations from `docs/oauth-server-plan.md`
- PAR (pushed authorization requests) is not supported by Hydra v26.2.0 (no configuration key); PKCE is enforced instead.
- Hydra's admin API has no "get device request" call, only `accept` with a `user_code`. The device page therefore asks the student to confirm the user code, and the device name/room are shown on the consent page.

## Consequences
Hydra needs its own Postgres. The app keeps its state (attempts, audit) in Mongo and never writes to `user`.
