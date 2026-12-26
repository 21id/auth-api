# Portal hardware authentication

The portal owns its browser session, account switching, and QR confirmation UI. Auth API verifies passkeys and 21ID Original cards and issues a single-use proof bound to the initiating portal browser. These private JSON POST routes return problem+json for rejected requests. Serve them to the portal and authorized reader networks only. The public browser-facing paths remain on the portal and `/auth/portal/complete`.

## Runtime settings

- `HARDWARE_PORTAL_TOKEN` enables WebAuthn and authorizes the portal bridge. Give the same credential to the portal backend. Keep the origin at its exact HTTPS scheme, domain, and optional port in `PORTAL_ORIGIN`. Local WebAuthn uses `http://localhost` with the demo port. The RP ID is the origin's DNS hostname. Changing the hostname invalidates use of existing credentials at the new RP.
- `HARDWARE_READER_TOKEN` authorizes only the reader relay. Give this independent credential to authorized readers and require a TLS-protected private endpoint. Both tokens require at least 32 bytes.
- `HARDWARE_VAULT_URL`, `HARDWARE_VAULT_TOKEN`, and `HARDWARE_VAULT_MOUNT` configure Vault KV v2. Require check and set on that mount and provision its credentials through the deployment secret channel. The reader and portal need no Vault access. The narrow issuance scopes are listed below.
- `ISSUANCE_PORTAL_TOKEN` enables the private issuance bridge. Share this independent, at-least-32-byte credential only with the portal backend, never the browser or reader. It must differ from both hardware tokens and the Vault token. Issuance also requires the Vault connection. `ISSUANCE_ADMIN_IDS` is the comma/space-separated allowlist of lowercase Mongo student ObjectIds for privileged key operations; empty denies them. Align approved operators with the portal's `GLOBAL_ADMIN_IDS`; the portal still requires its existing operator controls and fresh second authentication for reveal/backup.
- The auth API needs read/write and index access to `auth_passkeys` and `auth_hardware_ceremonies`, read/update access to `physical_cards`, and its existing `audit` and `auth_qr` access. The portal needs read access to `auth_passkeys` for session revocation. Keep the user's Mongo record read-only in auth API.

## Local deployment boundary and recovery

These notes cover local configuration only; they do not change existing production routing or authorize deployment, real charges, Telegram delivery or credential exports. The assigned `.env.example` files leave issuance credentials empty and `MULTICARD_LIVE_ENABLED=false`. Enabling that flag makes real provider requests, not sandbox requests. Merchant store and fiscal settings belong only in the portal backend; `ISSUANCE_FISCAL_VAT_PERCENT` is declared but is not currently included in its receipt item.

**Block `/auth/issuance-keys` and every descendant before any broad public `/auth` forwarding.** For nginx, deny both the exact location `= /auth/issuance-keys` and the `^~ /auth/issuance-keys/` prefix before the general auth proxy location. For Traefik, exclude both the exact path and its slash-prefixed descendants from the public auth router, or use an explicitly higher-priority deny router. Do not rely on declaration order or a bearer token as network isolation. Only the portal backend on the internal service bridge may reach the issuance routes; do not publish a separate auth-api port that bypasses the proxy boundary. Keep the existing hardware/reader network restrictions as well.

For a local Compose setup, inject the dedicated issuance token into auth-api and web-app only, and the Vault token into auth-api only. Use the internal service address for `AUTH_INTERNAL` (for example `http://auth-api:8000`); the browser must not call it directly. Keep Vault and Hydra admin off public ingress. No Compose or production configuration is changed by these notes.

Grant the auth workload only these Vault KV v2 capabilities (replace `<mount>` with `HARDWARE_VAULT_MOUNT`; policy paths omit `/v1/`):

| Path | Capabilities | Purpose |
| --- | --- | --- |
| `<mount>/data/21id-original/*` | `create`, `read`, `update` | Prepare with CAS=0, read existing material, bind a UID with version CAS. |
| `<mount>/data/21id-original-uid/*` | `create`, `read` | CAS=0 UID ownership claims and retry checks. |
| `<mount>/metadata/21id-original` | `list` | Enumerate only card entries for bounded encrypted backup pages. |

Do not grant root, general mount listing, delete, destroy, metadata writes or access to unrelated namespaces. Mount configuration and recovery remain a separate operator responsibility. Preserve existing policy requirements for other workloads; do not broaden their tokens or grant the portal/reader Vault access.

Preparation and binding retain existing key material on retry. After an interrupted operation, recover Vault connectivity and retry the same card ID and UID through the authorized workflow; never delete a UID claim, overwrite material, rotate a card key or allocate a replacement merely to clear an error. A conflicting UID owner requires operator investigation, not bypassing CAS.

Encrypted backup is a privileged recovery aid, not a complete Vault snapshot: it pages the card-only namespace (limit 1–100) and excludes the UID-claim namespace and Mongo state. Retain all pages/cursors and keep the RSA private key outside the services; use synthetic material only locally. Operational recovery needs a separately authorized Vault recovery plan preserving KV versions/CAS, UID claims and matching Mongo card references. There is no automatic restore endpoint. Do not import plaintext keys into the portal or treat an encrypted card export as sufficient to rebuild UID ownership. After a separately approved restore, validate card/reference/UID consistency in an isolated environment before reconnecting readers.

## Portal calls

Send `Authorization: Bearer <portal-token>` from the portal backend. The subject is the lowercase Mongo ObjectId string of a verified student. For enrollment and revocation derive it from the authenticated account. Create a cryptographically random browser binding in a protected portal cookie and derive the `binding` field from it in the backend. The browser never supplies its own subject, binding, token, or credential lifecycle actions for other accounts.

| Path under `/auth/hardware` | Request and response |
| --- | --- |
| `/methods` | `{}` returns `{passkey,id_card}`: which factors this deployment offers. |
| `/passkey/register/options` | `{subject,binding}` returns `{ceremony,publicKey}`. Pass the options to browser WebAuthn registration. |
| `/passkey/register/verify` | `{subject,binding,ceremony,label,credential}` where credential is the standard WebAuthn JSON. Returns `{subject,id}`. |
| `/passkey/login/options` | `{binding,subject?}` returns `{ceremony,publicKey}`. Omit subject for discoverable passkeys. |
| `/passkey/login/verify` | `{binding,ceremony,credential}` returns `{proof,subject,id}`. |
| `/passkey/list`, `/passkey/revoke` | List accepts `{subject}` and returns devices and recent history. Revoke accepts `{subject,id}` and deactivates that credential for both future and existing sessions. |
| `/card/issue` | `{subject,card_id,uid}` prepares the key for the matching card in production. The UID is 14 uppercase hex characters beginning with `04`. Returns `{ok:true}`. |
| `/card/options` | `{binding,subject?}` creates a reader rendezvous `{ceremony,expires_in}`. Send only the rendezvous token to the reader operator. |
| `/card/poll`, `/card/cancel` | `{ceremony,binding}`. Poll returns pending, expired, or approved. An approved response includes a proof once. Cancel removes the rendezvous. |
| `/proof/consume` | `{proof,binding}` returns `{subject,id,method}` after a fresh active factor check. |
| `/qr/approve` | After the portal has shown the application's details and obtained the student's approval, `{scan,proof,binding}` consumes the proof and confirms the pending QR. |

Passkey registration requires a discoverable credential, user verification, and the exact configured origin on a top-level page. Authentication additionally verifies the signature, account and nonzero signature counters. Platform authenticators handle device verification, such as biometrics or PIN. The server receives WebAuthn credential data and checks the user-verified bit.

Hardware ceremonies expire after 120 seconds and proofs after 60 seconds. All failure and success paths consume a matching valid WebAuthn ceremony at verification. A different browser cannot consume it. When bridging verification to OAuth, consume the proof and insert the normal 60-second `web_handoffs` record with `method`, `credential_id`, `subject`, `challenge`, and `browser`. The latter is SHA-256 over the UTF-8 concatenation of the original `__Host-21id_portal` cookie (local: `21id_portal`) and Hydra challenge. The OAuth handoff validates that binding and the active factor before allowing Hydra to accept the login. QR polling also rechecks the credential before accepting the original browser's request.

Recheck active credentials on every portal session request. For passkeys, match `auth_passkeys._id`, `subject` and `revoked_at:null`. For cards, match ObjectId `physical_cards._id` and `subject`, `status:active`, `card_type:"21ID Original"`, `technology:"MIFARE Ultralight C"`, and a nonempty string `key_ref`. The auth service stores a public passkey credential and an opaque Vault reference. Keep proofs, browser cookies, handoff tokens, raw reader frames, and Vault material out of logs.

## Reader and production boundaries

A production action prepares one randomly generated 128-bit key for a matching immutable card record. Issuance and activation depend on successful on-site personalization. Personalization requires a controlled integration owned by the auth backend, which is the only service with Vault access. The physical programming integration is pending. The portal and reader relay receive no key material. A card must be successfully personalized before it can authenticate.

The relay forwards NXP MF0ICU2 authentication frames without CRC bytes. Maintain the card's RF session for the entire exchange.

1. Read the UID and the full `AF` challenge frame from the chip. POST `{ceremony,uid,challenge}` to `/auth/hardware/reader/start` with the reader token. The response contains `exchange` and the encoded follow-up `command`.
2. Transceive the returned command, then POST `{exchange,response}` to `/auth/hardware/reader/finish`. `response` is the full `00` response with its 8-byte payload. The exchange expires after 30 seconds or with the rendezvous, whichever comes first.
3. The original browser receives the proof from its own bound poll. The reader receives only `{ok:true}` after successful mutual authentication.

For a reader integration smoke test, feed the parser a synthetic challenge such as `AF0000000000000000` and response such as `000000000000000000`. Both represent 9-byte frames before any reader-specific wrapping. An unknown UID must fail, and a fabricated response must never approve a login. The in-memory `test_card_relay_keeps_proof_in_browser_and_rejects_replay` uses NXP's published vector to check command framing, two-key 3DES CBC, browser ownership, expiry, and replay. Test with the actual reader and a personalized test card before operational use.

References: [WebAuthn Level 3](https://www.w3.org/TR/webauthn-3/), [Yubico FIDO2 server](https://developers.yubico.com/python-fido2/API_Documentation/autoapi/fido2/server/index.html), [NXP MF0ICU2 §7.5.5–7.5.7](https://www.nxp.com/docs/en/data-sheet/MF0ICU2.pdf), [Vault KV v2 API](https://developer.hashicorp.com/vault/api-docs/secret/kv/kv-v2).
