# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Added
- Staff accounts without a School 21 login: apps get an `account_type` claim (`adm` or `sup`) with `profile`, and no code goes to a school mailbox. Students have no such claim.
- Apps no longer ask to sign in and agree again on every visit. A sign-in is remembered for 30 days (`REMEMBER_LOGIN`, `REMEMBER_LOGIN_SECONDS`, now on by default) and an answer on the consent page for `REMEMBER_CONSENT_SECONDS`, until the student signs out of 21ID or removes the app. New permissions are asked about; `prompt=consent` asks again. Device codes, the CLI and managing apps are confirmed every time.
- A mini-app's permissions are required on the consent page, listed as coming with the app; the ones its owner marks optional stay boxes.
- Permission `ai:use`: the app may use the AI API of 21ID. Students read that what they write there is sent to Anthropic.
- Permissions `school:logtime:read`, `school:feedback:read` and `messages:moderated` (granted by an administrator).
- The pages that wait for Telegram link to signing in through the bot, for students who get no message.
- An account locked for deletion is treated as unverified, so apps and terminals refuse it.
- Signing in 21ID CLI now lists "Manage your apps" as needed, with Cancel to refuse; ongoing access stays optional. Sign-in pages request an app icon only when the app has one.
- An open student portal session is offered first when an app starts a sign-in. `prompt` (other than `consent`) and `max_age` keep the sign-in page.
- Going back, correcting a nickname or choosing another way continues the same sign-in, also for devices.
- `CAMPUS_NETWORKS` raises per-address limits where many students share an address.
- `admin_granted` in the permission catalog.
- Built-in `21id-cli` client (device flow, `apps:manage`, consent asked every time), registered with `python -m app.register_cli`; the device page warns about codes sent by others and, with the device endpoint relayed, shows where the request came from.
- Permissions `school:students:read` (granted by an administrator) and a fuller `school:read` description.
- Sign-in requests show the device, IP and place; `TRUSTED_PROXIES` and an optional local GeoIP database (`GEOIP_DATABASE_PATH`).
- Bot channel v2: permissions can be approved in Telegram after the number match; sensitive ones stay on the consent page.
- Limits and "Not me" apply to the source that asked, so a stranger cannot lock a student out. Unknown and unverified nicknames get the same waiting page, with nothing sent. "Don't allow" in Telegram ends the login.
- QR codes renew themselves; Face ID sessions can approve QR and terminal sign-ins. Refreshed sign-in page, now also in uz_new and tg.
- Device passkeys with user verification, registration, history, revocation, and browser-bound OAuth and QR sign-in.
- Vault-backed key provisioning for 21ID Original cards and challenge-response sign-in through an authorized MIFARE Ultralight C reader.
- Browser-bound student portal sign-in with school email or Face ID, including students without linked Telegram.
- Sandbox OAuth clients with tester access checks, synthetic scoped claims, and client-specific OIDC subjects.
- A shared permission catalog for consent and developer app registration.
- Two-minute QR sign-in with browser-bound polling, the Campus Atlas demo and a separate code-review badge.
- Mobile consent, accessible scope controls and the hosted blue button.
- Embeddable Auth with 21ID button for registered HTTPS origins, using S256 PKCE.
- Optional ongoing OAuth access with explicit consent to `offline_access`.
- A coarse browser and operating system label to the authorization audit.
- Ory Hydra login, consent, logout and RFC 8628 device-verification handlers.
- Telegram push with number matching, OTP fallback (Telegram or e-mail) through HMAC-signed Redis streams to the bot.
- Read-only scopes `openid`, `profile`, `s21:campus`, `email`, `phone`, `telegram`; `sub` = Mongo user id.
- Extensible `AuthMethod` / `MethodRegistry` / `FlowPolicy`.
- compose stack (Hydra + Postgres, Mongo, Redis), CSP and CSRF protection, en/ru/uz UI.

### Changed
- The sign-in page says that a typed nickname is confirmed in Telegram and lists every other method in a compact grid; a typed nickname carries over to school email and Face ID.
- While waiting for Telegram or a code, "Other ways to sign in" starts over with another nickname or method at once. Leaving or cancelling no longer blocks the next try.
- Consent has one action, the slider; the plain button is shown only without scripts.
- Sign-in, consent and device pages use the 21ID brand: official logo, light and dark themes with a switch.
- Sign-in and consent show the application icon, and remembered student accounts show the photo, nickname, and name with an account switch.
- The hosted sign-in button offers both logo placements.
- The sign-in and consent interface is served under `/auth`.
- New OAuth grants use the name, surname and phone saved in the portal.

### Fixed
- Seeded Campus Atlas with its approved redirect and scopes and enabled demo administration for the synthetic student.
- Built OTP redirects from the stored attempt and wrote canonical locale codes to cookies.

### Removed
- BREAKING: the old `/v1/verification/*` API.
