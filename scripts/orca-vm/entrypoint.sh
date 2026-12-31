#!/usr/bin/env bash
set -euo pipefail

# No SSH server identity exists in the image. A restart retains this container's keys.
install -d -m 0755 /run/sshd
ssh-keygen -A >&2
printf '%s\n' "${ORCA_SSH_PUBLIC_KEY:?missing SSH public key}" > /run/sshd/authorized_keys
chmod 644 /run/sshd/authorized_keys
exec /usr/sbin/sshd -D -e -o PermitRootLogin=no -o AllowUsers=node \
    -o AuthorizedKeysFile=/run/sshd/authorized_keys -o AuthenticationMethods=publickey \
    -o PasswordAuthentication=no \
    -o KbdInteractiveAuthentication=no -o HostKey=/etc/ssh/ssh_host_ed25519_key
