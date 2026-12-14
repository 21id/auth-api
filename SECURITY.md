# Security Policy

## Reporting a vulnerability

Do not open a public issue. Use GitHub's private vulnerability reporting (Security tab -> "Report a vulnerability") or email the maintainer listed in the repository profile. Expect an acknowledgement within 72 hours.

## Supported versions

Only the latest released version receives security fixes.

## Practices

- Dependencies are locked (`uv.lock`) and updated via Dependabot.
- CI runs gitleaks, Trivy (filesystem + image) and CodeQL.
- Release images are signed with cosign (keyless) and published to GHCR.
