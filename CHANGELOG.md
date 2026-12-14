# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Added
- Rebuilt on the FastAPI template: Ory Hydra login, consent, logout and RFC 8628 device-verification handlers.
- Telegram push with number matching, OTP fallback (Telegram or e-mail) through HMAC-signed Redis streams to the bot.
- Read-only scopes `openid`, `profile`, `s21:campus`, `email`, `phone`, `telegram`; `sub` = Mongo user id.
- Extensible `AuthMethod` / `MethodRegistry` / `FlowPolicy`.
- compose stack (Hydra + Postgres, Mongo, Redis), CSP and CSRF protection, en/ru/uz UI.

### Removed
- BREAKING: the old `/v1/verification/*` API.
