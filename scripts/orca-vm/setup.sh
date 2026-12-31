#!/usr/bin/env bash
# Resolve the workspace from this script even if invoked from another directory.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Package installation, build scripts and the app have no use for Git credentials.
unset GH_TOKEN GITHUB_TOKEN GIT_ASKPASS VIRTUAL_ENV
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
uv sync --locked --extra dev --extra feishu --extra jobhunt
npm --prefix frontend ci --no-audit --no-fund
npm --prefix frontend run build

# Initialize the workspace's default SQLite database even if DATABASE_URL is inherited.
# Never start a worker, generate credentials, or change the developer's .env.
DATA_DIR=./data DATABASE_URL=sqlite:///./data/ai_ops.db AUTO_PUBLISH_ENABLED=false \
    .venv/bin/ai-ops init-db
