#!/usr/bin/env bash
# Executed by docker.sh on stdin inside the target container.
set -euo pipefail
export PATH="$HOME/.orca/cli/bin:$PATH"
# Reset any configured credential helpers, including persistent stores.
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=''
export GIT_TERMINAL_PROMPT=0
GIT_ASKPASS="$(mktemp)"
export GIT_ASKPASS
trap 'rm -- "$GIT_ASKPASS"' EXIT
cat > "$GIT_ASKPASS" <<'ASKPASS'
#!/usr/bin/env bash
case "$1" in
    "Username for 'https://github.com': "*) printf '%s\n' x-access-token ;;
    "Password for 'https://x-access-token@github.com': "*) printf '%s\n' "$GH_TOKEN" ;;
    *) exit 1 ;;
esac
ASKPASS
chmod 700 "$GIT_ASKPASS"
orca vm env doctor --run-setup --json
