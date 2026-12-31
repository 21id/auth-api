# Contributing

1. `mise run setup`, then `mise run stack` for everything in Docker. To run the app on the host: `cp .env.example .env`, `docker compose up -d hydra mongo redis`, `mise run dev`.
2. Keep changes focused.
3. Before pushing: `mise run fmt && mise run check && mise run test`.
4. If the HTTP contract changed: `mise run export-openapi` and commit `openapi.json`.
5. Changes to the bot channel must match `docs/contracts/bot-auth-channel.md` and be agreed with the bot.

Unit tests use in-memory fakes and need no Docker. Browser tests: `node --test tests/browser/*.test.mjs`.

## Demos

- [Campus Atlas](examples/local/README.md): sign-in with a real Hydra and a made-up student.
- [Demo client](examples/demo-client/index.html): register `demo-html` through Hydra's admin API (`http://127.0.0.1:4445`) with redirect URI `http://127.0.0.1:9999/`, `allowed_cors_origins` `http://127.0.0.1:9999`, the `authorization_code` grant and `token_endpoint_auth_method: none`. Run `python -m http.server 9999 --bind 127.0.0.1` in its folder.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`; append `!` or a `BREAKING CHANGE:` footer for breaking changes. Update `CHANGELOG.md` under `[Unreleased]`.
