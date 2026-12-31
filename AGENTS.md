# AGENTS.md

FastAPI login/consent service in front of Ory Hydra; Mongo + Redis. Python 3.14, uv.

## Commands (run before finishing)

```bash
uv run ruff check . && uv run ruff format --check .
uv run ty check
uv run pytest                              # in-memory fakes, no Docker
uv run python -m scripts.export_openapi    # after ANY API/schema change; commit openapi.json
```
Equivalents: `mise run check|test|fmt|export-openapi`. CI fails on a stale `openapi.json`.

## Architecture / layering

`app/domain` <- `app/application` <- `app/infrastructure`, `app/api`. Dependencies point inward only.
- `domain`: pydantic/dataclass entities, `AuthMethod`, `MethodRegistry`, `FlowPolicy`, HMAC signing, `DomainError`s. No FastAPI/Mongo/Redis imports.
- `application`: `ports.py` (Protocols) and services (`login`, `consent`, `device`, `logout`, `results`, `claims`). No HTTP knowledge.
- `infrastructure`: Mongo repositories, Redis streams channel, Hydra admin client. Mapped to domain types at the boundary.
- `api`: routers, Jinja templates, static assets, problem+json handlers, DI (`deps.py`). Routers call services only.
- `app/main.py` wires everything (`build_services`) and owns middleware (request id, security headers, CSP).

## Conventions

- Errors: raise a `DomainError` subclass, map it in `app/api/problems.py` (RFC 9457 problem+json for JSON routes, `error.html` for pages).
- Config only via `app/config.py` `Settings`; document each variable in `.env.example`.
- The `user` collection belongs to the bot: read-only here. Never write to it.
- The bot channel is frozen in `docs/contracts/bot-auth-channel.md`; change it only together with the bot. Signature = HMAC-SHA256 over canonical JSON (`sort_keys`, compact separators, `ensure_ascii=False`, `sig` excluded) in `app/domain/signing.py`.
- UI text lives in `app/api/i18n.py` (en) and its sibling modules (ru, uz, uz_new, tg); no inline scripts/styles (CSP).
- POST forms must depend on `require_csrf`.
- Every hosted page that waits for the student offers a way out: `cancel.html` rejects the login request with `access_denied`.
- Permissions are defined once in `app/application/claims.py`; consent, claims and `GET /auth/scopes` read them. A new one needs its texts in `app/application/scope_texts.py`.
- Tests use `tests/fakes.py` and the `world`/`client` fixtures. Cover new behaviour with unit tests.
- Ruff `select = ALL`; add a targeted `# noqa: CODE` with reason only when unavoidable.

## Adding an auth method

1. Implement `AuthMethod` (`app/domain/methods.py`): `id`, `amr`, `acr`, `available(user)`, `start(ctx)`, `finish(attempt, response, now)`. If it needs the bot, emit an `OutboundRequest` and extend the channel contract with the bot first.
2. Register the instance in `MethodRegistry` in `build_services` (`app/main.py`).
3. Add its id to `FlowPolicy.primary` or `FlowPolicy.fallbacks` (`app/domain/policy.py`), and add `fb_<id>` / failure texts to `app/api/i18n.py`.
4. Unit-test outcomes and fallback rules with fakes.

## Don't

- Don't import infrastructure from domain/application; no business logic in routers.
- Don't hand-edit `openapi.json` or `uv.lock`.
- Don't commit `.env`, `.venv`; don't touch `temp-*`.
- Don't add Lavka/write scopes or grant unknown scopes.
- Don't pin dependencies loosely; Docker builds use `uv sync --frozen`.

## Brand

Follow `../brand/BRAND.md`: official logo files only, `--id21-*` tokens, Manrope and JetBrains Mono. Never edit vendored copies; change brand/ and run `node ../brand/vendor.mjs <dir>`. Run `node <dir>/check-brand.mjs .` before finishing.

## Security (check before finishing)

Read the checklist at the top of `../brand/security/RULES.md` and confirm your change meets it, then run `bash ../brand/security/check.sh .`. Name any rule you could not meet in your report.

## CodeGraph

For structural questions (how something works, who calls it, what a change breaks), start with CodeGraph, run from this repository's root:

- `codegraph explore "<question or symbol names>"`: relevant source and call paths
- `codegraph query <name>`: find symbols (`--kind`, `--limit`, `--json`)
- `codegraph node <symbol>` or `codegraph node -f <file>`: one symbol with its callers and callees, or one file with its dependents
- `codegraph callers <symbol>` and `codegraph impact <symbol>`: who calls it, what a change affects
- `codegraph affected <changed files>`: test files affected by a change

Run `codegraph sync` after editing. If there is no index, run `codegraph init --yes .`. Use grep or LSP instead when you already know the target, or when CodeGraph is not installed.
