# Security policy

## Report a vulnerability

Report suspected vulnerabilities privately through [GitHub Security](https://github.com/21id/auth-api/security/advisories/new) or email [alex@sayfi.uz](mailto:alex@sayfi.uz). Expect an acknowledgement within 72 hours. Include the affected version, impact, and steps to reproduce. Remove tokens, credentials, and personal data from reports.

## Supported versions

The latest released version receives security fixes.

## Deployment

Keep Hydra's admin port and the databases on the private network. Expose Hydra's public OAuth endpoints over HTTPS. Register exact HTTPS redirect URIs and specific CORS origins for browser clients. Require S256 PKCE and protect signing keys, session secrets, and the auth channel secret.

CI checks the dependency lock, scans the source and container images, and runs CodeQL. Release images are signed with cosign and published to GHCR.
