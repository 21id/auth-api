# Campus Atlas

This example runs real Ory Hydra with a synthetic Alex Sample account. Keep the ports private to localhost. The student portal uses in-memory data and a test cookie. Telegram, S3 and production databases are not connected.

Use the auth-api repository root in all terminals. Install the locked development dependencies in both sibling projects. Run npm ci and npm run build in ../web-app/frontend. Use the SQLite-enabled Hydra 26.2.0 build.

Run each command in its own terminal.

```sh
DSN=memory SECRETS_SYSTEM="$(openssl rand -hex 32)" hydra serve all --dev -c examples/local/hydra.yml
```

```sh
PYTHONPATH="$PWD:$PWD/../web-app:$PWD/../web-app/.venv/lib/python3.14/site-packages" .venv/bin/python examples/local/server.py
```

```sh
.venv/bin/python -m http.server 9999 --bind 127.0.0.1 --directory examples/local/site
```

Visit http://127.0.0.1:9999/ and click Sign in with 21ID. Continue as Alex, request a synthetic school email code, or choose QR and open the local approval link in a second tab. The demo displays its code in the portal and sends no real email. Return to the first tab, choose permissions and slide to confirm. Campus Atlas displays the consented UserInfo fields. The app receives the token in the button event but never prints or persists it.

Open http://127.0.0.1:8765/card for the digital card. The fixture resets when the portal restarts. Stop all three processes with Ctrl+C.
