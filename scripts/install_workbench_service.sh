#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "Usage: ${0##*/} install [aiops-serve[-INSTANCE].service] [PORT]" >&2
  echo "       ${0##*/} migrate [aiops-serve[-INSTANCE].service]" >&2
  exit 2
}

action=${1:-}
unit=${2:-aiops-serve.service}
port=${3:-8000}
[[ "$unit" =~ ^aiops-serve(-[a-zA-Z0-9_-]+)?\.service$ ]] || usage
case "$action" in
  install)
    [[ $# -le 3 && "$port" =~ ^[1-9][0-9]{0,4}$ && "$port" -le 65535 ]] || usage
    ;;
  migrate)
    [[ $# -le 2 ]] || usage
    ;;
  *) usage ;;
esac

project_dir=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
if [[ "$project_dir" == *$'\n'* || "$project_dir" == *$'\r'* || "$project_dir" == *%* ]]; then
  echo "Choose a single-line checkout path without % (reserved in Alembic configuration)." >&2
  exit 1
fi
ai_ops="$project_dir/.venv/bin/ai-ops"
if [[ ! -x "$ai_ops" ]]; then
  echo "Install the checkout into $project_dir/.venv first." >&2
  exit 1
fi

# The unit and the transient migration both read the app's .env in this checkout.
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
state=$(systemctl --user show --property=ActiveState --value "$unit")
if [[ "$state" != inactive && "$state" != failed ]]; then
  echo "$unit is $state. Stop it before installing or migrating." >&2
  exit 1
fi

if [[ "$action" == migrate ]]; then
  exec systemd-run --user --wait --collect --unit="${unit%.service}-migrate" \
    --working-directory="$project_dir" --property=UMask=0077 "$ai_ops" init-db
fi

if [[ ! -f "$project_dir/frontend/dist/index.html" ]]; then
  echo "Build frontend/dist before installing the workbench service." >&2
  exit 1
fi
# WorkingDirectory accepts a literal path. ExecStart needs command-line quoting.
command_path=$ai_ops
command_path=${command_path//\\/\\\\}
command_path=${command_path//\"/\\\"}

unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p -- "$unit_dir"
temp_unit=$(mktemp "$unit_dir/.${unit}.XXXXXX")
trap 'rm -f -- "$temp_unit"' EXIT
cat > "$temp_unit" <<UNIT
[Unit]
Description=AI Ops local workbench

[Service]
Type=exec
WorkingDirectory=$project_dir/.
Environment=DISPLAY=:0
Environment=AUTO_UPGRADE_DB=false
UMask=0077
ExecStart=:"$command_path" serve --host 127.0.0.1 --port $port --desktop-login
Restart=on-failure
RestartSec=3s

[Install]
WantedBy=default.target
UNIT
chmod 0644 "$temp_unit"
mv -f -- "$temp_unit" "$unit_dir/$unit"
systemctl --user daemon-reload
echo "Installed $unit for 127.0.0.1:$port. Run the migration before enabling or starting the service."
