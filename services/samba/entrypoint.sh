#!/usr/bin/env bash
# Builds the image's multi-user list from the environment, then starts the
# image's own entrypoint. The list holds passwords, so it cannot live in git;
# the passwords stay in the server's .env.

set -Eeuo pipefail

users=/etc/samba/users.conf

for name in SAMBA_PASS_ANDREW SAMBA_PASS_YULIIA; do
    # The image splits list lines on ':' and prints a line it cannot parse,
    # password included, to the container log.
    if [[ ${!name} == *:* ]]; then
        printf '%s must not contain a colon.\n' "$name" >&2
        exit 1
    fi
done

(
    umask 077
    {
        # No password: nobody logs in as smbuser, shares only write as it.
        printf 'smbuser:%s:smb:%s::/shared\n' "$PUID" "$PGID"
        printf '%s:1001:smb:%s:%s:/shared\n' "$SAMBA_USER_ANDREW" "$PGID" "$SAMBA_PASS_ANDREW"
        printf '%s:1002:smb:%s:%s:/shared\n' "$SAMBA_USER_YULIIA" "$PGID" "$SAMBA_PASS_YULIIA"
    } > "$users"
)

exec /usr/bin/samba.sh
