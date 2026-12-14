# Contributing

1. `mise run setup`; `mise run stack` if you need Hydra/Mongo/Redis.
2. Branch from `main`; keep changes focused.
3. Before pushing: `mise run fmt && mise run check && mise run test`.
4. If the HTTP contract changed: `mise run export-openapi` and commit `openapi.json`.
5. Changes to the bot channel must match `docs/contracts/bot-auth-channel.md` and be agreed with the bot.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`; append `!` or a `BREAKING CHANGE:` footer for breaking changes. Update `CHANGELOG.md` under `[Unreleased]`.
