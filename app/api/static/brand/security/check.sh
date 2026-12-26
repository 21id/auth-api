#!/usr/bin/env bash
# Static part of RULES.md. Usage: check.sh [repo-dir]. Exit 1 on a finding.
# Exceptions: security-check.ignore in the repo root, one "RULE path-glob # reason" per line.
set -uo pipefail
cd "${1:-.}" || exit 2
ignore=security-check.ignore
fail=0
if [ -f "$ignore" ] && grep -vE '^[[:space:]]*(#.*)?$' "$ignore" | grep -qvE '#[[:space:]]*[^[:space:]]'; then
  echo "$ignore: every entry needs a '# reason'"; exit 1
fi
ignored() { # rule file
  [ -f "$ignore" ] || return 1
  local rule glob rest
  while read -r rule glob rest; do
    # shellcheck disable=SC2254
    [ "$rule" = "$1" ] && case "$2" in $glob) return 0 ;; esac
  done < "$ignore"
  return 1
}
report() { ignored "$1" "$2" || { echo "$2: [$1] $3"; fail=1; }; }

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  files=$(git ls-files --cached --others --exclude-standard)
else
  files=$(find . -type f -not -path '*/node_modules/*' -not -path '*/.venv/*' -not -path '*/.git/*' | sed 's|^\./||')
fi

while IFS= read -r f; do
  [ -f "$f" ] || continue
  base=${f##*/}
  case "$base" in
    .env|.env.local|.env.production|.env.staging) report R-SECRET-FILE "$f" "environment file in the repository" ;;
    *.pem|*.p12|*.pfx|id_rsa|id_ed25519) report R-SECRET-FILE "$f" "key material in the repository" ;;
  esac
  case "$f" in */node_modules/*|*.lock|*.woff2|*.png|*.webp|*.jpg|*.ico) continue ;; esac
  grep -qIE -e '-----BEGIN ([A-Z]+ )?PRIVATE KEY-----|[0-9]{8,10}:AA[A-Za-z0-9_-]{33}|gh[pousr]_[A-Za-z0-9]{36}|AKIA[0-9A-Z]{16}' "$f" \
    && report R-SECRET-VALUE "$f" "looks like a private key or token"
  case "$f" in
    *Dockerfile*)
      # Stage names from "AS x" are not images and need no digest.
      stages=$(awk 'toupper($1)=="FROM" && toupper($(NF-1))=="AS" {print $NF}' "$f")
      while read -r image; do
        case "$image" in *@sha256:*|scratch|'') continue ;; esac
        printf '%s\n' "$stages" | grep -qxF "$image" || report R-IMAGE-PIN "$f" "base image without digest: $image"
      done < <(awk 'toupper($1)=="FROM" {i=2; if ($2 ~ /^--/) i=3; print $i}' "$f") ;;
    .github/workflows/*)
      grep -E '^[[:space:]]*(- )?uses:' "$f" | grep -vE 'uses:[[:space:]]*(\./|[^@[:space:]]+@[0-9a-f]{40})' >/dev/null \
        && report R-ACTION-PIN "$f" "action not pinned to a commit SHA"
      grep -qE '^[^#]*pull_request_target' "$f" && report R-PR-TARGET "$f" "pull_request_target"
      grep -qE '^permissions:' "$f" || report R-PERMS "$f" "no top-level permissions block" ;;
  esac
  case "$base" in
    *.conf|*.yml|*.yaml|Caddyfile)
      grep -qE '^[^#]*(set_real_ip_from[[:space:]]+(0\.0\.0\.0/0|::/0)|trusted_?proxies.*0\.0\.0\.0/0|forwardedHeaders\.insecure)' "$f" \
        && report R-TRUST-ALL "$f" "trusts forwarded headers from every address"
      grep -qE '^[^#]*/var/run/docker\.sock' "$f" && report R-DOCKER-SOCK "$f" "mounts the Docker socket (root on the server)"
      grep -qE '^[^#]*privileged:[[:space:]]*true' "$f" && report R-PRIVILEGED "$f" "privileged container" ;;
  esac
done <<< "$files"

[ "$fail" = 0 ] && echo "security check: ok"
exit "$fail"
