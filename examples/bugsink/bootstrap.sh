#!/bin/sh
# Generate only local configuration; never start Docker or contact a service.
set -eu
umask 077
: "${HOME:?HOME must identify a private operator home}"
directory="$HOME/.config/21id-bugsink"
if [ -L "$directory" ]; then
    printf '%s\n' 'Refusing a symlinked configuration directory.' >&2
    exit 1
fi
mkdir -p "$directory"
chmod 700 "$directory"
file="$directory/bootstrap.env"
secret_key=$(openssl rand -hex 32)
database_password=$(openssl rand -hex 32)
bootstrap_password=$(openssl rand -hex 24)
# noclobber prevents replacement of an existing credential, including symlinks.
(set -C; : > "$file") 2>/dev/null || {
    printf '%s\n' 'Bootstrap environment already exists; leaving it unchanged.' >&2
    exit 1
}
chmod 600 "$file"
{
    printf 'BUGSINK_SECRET_KEY=%s\n' "$secret_key"
    printf 'BUGSINK_DB_PASSWORD=%s\n' "$database_password"
    printf 'BUGSINK_CREATE_SUPERUSER=alex@sayfi.uz:%s\n' "$bootstrap_password"
} > "$file"
printf 'Created private bootstrap environment: %s\n' "$file"
