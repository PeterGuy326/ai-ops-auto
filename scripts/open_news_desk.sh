#!/usr/bin/env bash
# Open the WSL-hosted admin page in the owner's default Windows browser.
set -eu
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
unit=aiops-serve.service
systemctl --user start "$unit"
for attempt in {1..40}; do
  if curl -fsS --max-time 2 --output /dev/null http://127.0.0.1:8000/admin/ 2>/dev/null; then
    exec rundll32.exe url.dll,FileProtocolHandler 'http://127.0.0.1:8000/admin/#/accounts'
  fi
  sleep 0.5
done
echo "本地管理页启动超时，请查看 aiops-serve.service 的日志。" >&2
exit 1
