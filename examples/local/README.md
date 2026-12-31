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

Open http://localhost:8765/card for the digital card. The synthetic student is a global admin, and Campus Atlas appears with its approved permissions. The demo data resets when the portal restarts. Stop the three foreground processes with Ctrl+C.

## Passkeys

Open http://localhost:8765 and add a passkey from Devices. Open the portal sign-in page or use the Campus Atlas button and choose **Sign in with a passkey**. You can use a platform authenticator or Chrome DevTools' virtual WebAuthn authenticator with resident keys and user verification enabled. Use the `localhost` hostname in the browser for passkeys. Other portal pages, including `/apps`, also respond on `127.0.0.1:8765` with a separate demo session.

## Local Vault for 21ID Original

From the auth-api root, start the local Vault and initialize it before the demo server.

```sh
docker compose --profile hardware up -d vault
.venv/bin/python -m scripts.local_vault
```

The script initializes and unseals Vault, enables KV v2 with required check and set, and writes the scoped auth configuration to the ignored `examples/local/.vault-local/` directory with owner-only permissions. The demo reads the generated environment on startup. Keep that directory private and keep it with the Compose volume. After a Vault restart or after the development lease expires, run the script again and restart the demo to load the current credential. Stop only Vault with `docker compose stop vault` to retain its data.

The production workflow can prepare a card's Vault key. Physical programming requires a controlled auth-backend integration and remains pending. A personalized test card and an authorized reader relay are needed for physical sign-in. The [hardware contract](../../docs/contracts/hardware-auth.md) includes the relay frames and a synthetic verification test.
