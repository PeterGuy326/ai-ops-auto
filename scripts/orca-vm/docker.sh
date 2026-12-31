#!/usr/bin/env bash
# Run "build" and "login" once on the local Linux/WSL Docker host.
set -euo pipefail
cd "$(dirname "$0")"
action="${1:?expected build, login, status, doctor, create, suspend, resume or destroy}"

# The SSH target is always loopback. Never send a login or a build to a remote daemon.
endpoint="$(docker context inspect --format '{{(index .Endpoints "docker").Host}}')"
if [[ "$endpoint" != unix://* || "${DOCKER_HOST:-unix://}" != unix://* ]]; then
    echo 'Select a local Docker context with a Unix socket.' >&2
    exit 1
fi

json_value() {
    python3 -c 'import json,sys; print(json.load(open(sys.argv[2]))[sys.argv[1]])' \
        "$1" "${2:-docker-state.json}"
}

# Share the locally built, immutable image ID across worktrees without tracking it.
state="$(git rev-parse --path-format=absolute --git-common-dir)/orca-vm"
image="${ORCA_DOCKER_IMAGE:-$(json_value baseName)}"
if [[ "$action" != build && -z "${ORCA_DOCKER_IMAGE:-}" && -s "$state/docker.json" ]]; then
    image="$(json_value snapshotId "$state/docker.json")"
fi
volume="${ORCA_CODEX_VOLUME:-$(json_value authVolume)}"
mount="type=volume,src=$volume,dst=/var/lib/orca-codex"

case "$action" in
    build)
        docker build --tag "$image" . >&2
        mkdir -p "$state"
        snapshot="$(docker image inspect "$image" --format '{"snapshotId":{{json .Id}}}')"
        printf '%s\n' "$snapshot" > "$state/docker.json.$$"
        mv "$state/docker.json.$$" "$state/docker.json"
        printf '%s\n' "$snapshot"
        ;;
    doctor)
        container="${2:?expected a workspace container ID}"
        worktree="${3:-$(json_value projectRoot)}"
        format='{{if index .Config.Labels "ai-ops-auto.orca.instance"}}{{.Id}}{{end}}'
        cid="$(docker container inspect --format "$format" "$container")"
        if [[ ! "$cid" =~ ^[0-9a-f]{64}$ ]]; then
            echo 'Refusing to pass Git credentials to an unrelated container.' >&2
            exit 1
        fi
        git_cmd=(docker exec --user node --workdir "$worktree" "$cid" git remote get-url)
        repo_url="$(json_value repoUrl)"
        if [[ "$("${git_cmd[@]}" origin)" != "$repo_url" ||
              "$("${git_cmd[@]}" --push --all origin)" != "$repo_url" ]]; then
            echo 'Refusing to pass Git credentials to an unexpected remote.' >&2
            exit 1
        fi
        # Only the variable name goes on the command line. The value lives
        # for this exec, never in the image, container config or Git URL.
        export GH_TOKEN
        GH_TOKEN="$(gh auth token --hostname github.com)"
        docker exec -i --user node --workdir "$worktree" --env GH_TOKEN "$cid" bash -s < doctor.sh
        ;;
    login|status)
        if [[ "$action" == login ]]; then
            # User-run device flow. Only Codex writes credentials, outside image layers.
            docker volume create "$volume" >/dev/null
            docker run --rm --pull never -it --user node --mount "$mount" \
                -e CODEX_HOME=/var/lib/orca-codex --entrypoint codex "$image" login --device-auth >&2
        fi
        docker volume inspect "$volume" >/dev/null
        docker run --rm --pull never --user node --mount "$mount,readonly" \
            --entrypoint codex "$image" login status >&2
        printf '{"signedIn":true}\n'
        ;;
    create|suspend|resume|destroy)
        exec python3 lifecycle.py "$action" "$image" "$volume" "$state"
        ;;
    *)
        echo "Unknown Docker workspace action: $action" >&2
        exit 2
        ;;
esac
