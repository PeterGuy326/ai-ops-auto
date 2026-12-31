# node:22-bookworm-slim provides the same Node and Python series used in CI.
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e

RUN apt-get -o Acquire::Retries=3 update \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
       ca-certificates curl ffmpeg fonts-noto-cjk gh git openssh-server procps \
       python3-venv ripgrep tzdata \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* \
    && install -d -o node -g node -m 0700 /home/node/.ssh /home/node/.codex /var/lib/orca-codex \
    && ln -s /var/lib/orca-codex/auth.json /home/node/.codex/auth.json

RUN python3 -m venv /opt/uv \
    && /opt/uv/bin/pip install --no-cache-dir uv==0.11.7 \
    && ln -s /opt/uv/bin/uv /usr/local/bin/uv \
    && npm install -g --no-audit --no-fund --cache /tmp/npm-cache @openai/codex@0.180.0 \
    && rm -rf /tmp/npm-cache \
    && uv --version && codex --version && gh --version && ffmpeg -version >/dev/null

COPY --chmod=755 entrypoint.sh /usr/local/bin/orca-docker-ssh-entrypoint
WORKDIR /home/node
EXPOSE 22
ENTRYPOINT ["/usr/local/bin/orca-docker-ssh-entrypoint"]
