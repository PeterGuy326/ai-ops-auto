#!/usr/bin/env bash
# Open the WSL-hosted admin page in the owner's default Windows browser.
set -eu
project_dir=$(cd -- "$(dirname -- "$0")/.." && pwd)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
unit=aiops-article-preview.service
if ! systemctl --user is-active --quiet "$unit"; then
  systemd-run --user --collect --unit="$unit" --working-directory="$project_dir" \
    --setenv="DISPLAY=${DISPLAY:-:0}" "$project_dir/.venv/bin/ai-ops" serve --host 127.0.0.1 --port 8000 --desktop-login \
    || systemctl --user is-active --quiet "$unit"
fi
for attempt in {1..40}; do
  if curl -fsS --max-time 2 --output /dev/null http://127.0.0.1:8000/admin/ 2>/dev/null; then
    exec rundll32.exe url.dll,FileProtocolHandler 'http://127.0.0.1:8000/admin/#/accounts'
  fi
  sleep 0.5
done
echo "本地管理页启动超时，请查看 aiops-article-preview.service 的日志。" >&2
exit 1
