# Bugsink (private local example)

See [setup, bootstrap credentials, storage and SDK privacy requirements](../../docs/bugsink.md).

`bootstrap.sh` only generates a protected environment file outside Git. It does not start services or create an account. `compose.yaml` is an independent, loopback-only stack; do not merge it into production routing without a separate review.

Focused regression checks from the auth-api root (not service startup):

```sh
uv run pytest examples/bugsink/test_bootstrap.py
```
