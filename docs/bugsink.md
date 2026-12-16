# Private error reporting with Bugsink

This is repository-only preparation, not a deployed service or a working account. No DSNs or real login credentials are committed. Start nothing against production as part of this example.

## Versions and storage

Checked 2026-12-15: the [official latest release API](https://api.github.com/repos/bugsink/bugsink/releases/latest) identifies [Bugsink 2.7.2](https://github.com/bugsink/bugsink/releases/tag/2.7.2) as stable. The Compose example pins that version, not `latest` or `2`. Its release notes include security fixes and warn that existing installations at 2.6.3 or earlier must migrate through 2.7.1 before 2.7.2. This example is for a fresh database; never point it at an existing installation without reviewing that migration path.

The [upstream Compose sample](https://github.com/bugsink/bugsink/blob/main/docker-compose-sample.yaml) uses PostgreSQL 18. We retain that supported major and pin 18.7, its current minor according to the [PostgreSQL version policy](https://www.postgresql.org/support/versioning/), rather than migrating to the newly released major 19. Image pulls and platform compatibility remain operator verification steps.

Named volumes retain PostgreSQL data at `/var/lib/postgresql` and Bugsink's local queue at `/data`. Events and uploads use database storage by default. Do not substitute SQLite on a Docker volume: the [Docker guide](https://www.bugsink.com/docs/docker-install/) warns about WAL filesystem guarantees. Keep volume backups together with the signing secret. Never run `down -v` on a retained installation. Stopping containers is not a backup; an operator must test backup/restore in an isolated environment before relying on this service.

## Prepare locally (does not start Docker)

From the auth-api root:

```sh
sh examples/bugsink/bootstrap.sh
```

The generator creates `$HOME/.config/21id-bugsink/bootstrap.env`, outside this checkout, with directory mode 0700 and file mode 0600. It generates independent random database and signing secrets and an initial random password for **alex@sayfi.uz**, prints only the file path, and refuses to overwrite an existing file. Read the password locally using a trusted editor or import it into a password manager; never paste the file into chat, Git, tickets or CI logs. Local users with Docker access can inspect container environments and must be trusted.

This command prepares credentials only. An account is created only when a future authorized operator starts Bugsink against an empty database. `CREATE_SUPERUSER` has no effect if any users already exist; it is not a password-reset mechanism. After first login, change the password through the panel and remove `BUGSINK_CREATE_SUPERUSER` from the private environment. Retain the other secrets. No email is sent by default.

## Future authorized local operation

These are operator instructions, not actions performed by this change:

```sh
docker compose --env-file "$HOME/.config/21id-bugsink/bootstrap.env" -f examples/bugsink/compose.yaml up -d
docker compose --env-file "$HOME/.config/21id-bugsink/bootstrap.env" -f examples/bugsink/compose.yaml ps
```

Require healthy services and visit `http://localhost:8099` to exercise login, project creation and a synthetic error before considering the installation usable. The panel binds **127.0.0.1 only**, registration is disabled (`CB_NOBODY`), and upstream phone-home is disabled. No public ingress, proxy or firewall is provisioned. Access from elsewhere requires a separately authorized VPN/SSH tunnel or HTTPS reverse proxy with private access control. Preserve the private panel, configure `BASE_URL` to the actual reachable origin, enable `BEHIND_HTTPS_PROXY` only behind a trusted TLS proxy and configure [proxy headers](https://www.bugsink.com/docs/proxy-headers/) correctly. Never expose this plain-HTTP example directly to the internet.

SMTP is optional. In the private environment set `BUGSINK_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `BUGSINK_EMAIL_HOST`, `BUGSINK_EMAIL_PORT`, `BUGSINK_EMAIL_HOST_USER`, `BUGSINK_EMAIL_HOST_PASSWORD`, and `BUGSINK_FROM_EMAIL`. The default is STARTTLS on port 587. For implicit TLS use port 465, `BUGSINK_EMAIL_USE_TLS=false` and `BUGSINK_EMAIL_USE_SSL=true`; never enable both. Restart to apply changes. With the default dummy backend, invitation, alert and password-reset emails are intentionally not delivered. See [supported settings](https://www.bugsink.com/docs/settings/).

## Projects and DSNs

After authorized startup, log in as the bootstrap operator, create a private team and one private project per repository/environment (for example `bot-local`, `auth-api-local`, `web-app-local`, `api-local`, `mailer-local`). Restrict membership. In each project's SDK setup/settings page copy its generated DSN into that application's private runtime configuration. Do not invent a DSN or reuse one project's key across repositories. See [projects](https://www.bugsink.com/docs/projects/) and [SDK compatibility](https://www.bugsink.com/sentry-sdk-compatible/).

The DSN host must be reachable from the sending process. `localhost:8099` works for host processes, not sibling containers; choose an authorized private hostname/network and matching `BASE_URL` before integrating containerized senders. A DSN is an ingestion credential, not panel authentication. Keep server DSNs out of source and logs; browser DSNs are necessarily visible, so apply ingestion limits and use separate projects. Never put panel or administrative credentials in a browser.

The bot reads `SENTRY_DSN` and `ENVIRONMENT` in `bot/app/__main__.py`, with tracing disabled, default PII disabled and local-variable capture disabled. Its `before_send` hook uses `bot/app/utilities/telemetry.py::sanitize_event`: events without an accepted exception are dropped, including non-exception messages. It rebuilds exception events from allowlisted exception type identifiers and application-only stack locations (`app` modules, validated function names and positive line numbers). Only fixed Python platform, an allowed level and a validated version/commit release may also survive. Raw exception messages, filenames, source context, local variables, request/user data, breadcrumbs, arbitrary extras, tags and other raw payload fields are discarded; the original exception hint is not forwarded. Environment is not retained in the sanitized payload.

Changing a DSN alone is **not proof of personal-data safety**. Review this sanitizer and inspect a stored synthetic event before enabling bot forwarding. For auth-api, web-app, api, mailer and other services, separately implement/review the supported Sentry SDK integration before setting a DSN; a new environment variable alone does not add instrumentation.

## Personal-data boundary and acceptance

Send only explicitly allowlisted operational data; the bot's narrower exception/type/location contract above does not forward arbitrary service, environment or error-code fields. Disable tracing, profiling, session replay, screenshots, attachments and local variables. Strip request bodies, query strings, headers, cookies, URLs with tokens, user objects, arbitrary extras, breadcrumbs and sensitive exception messages at the SDK boundary. `send_default_pii=false` alone is insufficient. Never send names, email addresses, Telegram/chat IDs, Mongo subjects, biometric images/templates, OAuth codes/tokens, QR/poll secrets, SMTP credentials or database records. Do not copy production errors to validate the integration.

Before enabling each project, capture a deliberately synthetic exception with recognizable fake identifiers/tokens and inspect the actual stored event in the private panel. Require no identifiers or secrets in messages, stack context, breadcrumbs or request data; also verify denied panel access and that a restart preserves the synthetic event. Confirm project isolation, rate limits and retention with the operator. No such event has been sent by this repository change. Server-side scrubbing and a private panel do not replace client-side sanitization.
