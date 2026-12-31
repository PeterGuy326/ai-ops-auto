"""Local Docker lifecycle for Orca's linked-worktree SSH recipe."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import tempfile
import time

HOST = "127.0.0.1"
LABEL = "ai-ops-auto.orca.instance"
STATE = Path(__file__).with_name("docker-state.json")


def output(*args):
    return sp.check_output(args, text=True).strip()


def identity():
    explicit = os.environ.get("ORCA_SSH_IDENTITY_FILE")
    keys = (
        [Path(explicit).expanduser()]
        if explicit
        else [Path.home() / ".ssh" / name for name in ("id_ed25519", "id_rsa")]
    )
    for key in keys:
        public = Path(f"{key}.pub")
        if key.is_file() and public.is_file():
            kind, data, *_ = public.read_text().split()
            if kind.startswith(("ssh-", "ecdsa-", "sk-")):
                return str(key.absolute()), f"{kind} {data}"
    raise RuntimeError("Set ORCA_SSH_IDENTITY_FILE to an existing SSH key with a .pub file.")


def host_pin(cid, port, key, *, remove=False):
    """Pin a Docker-verified host key, or drop just our still-matching record."""
    directory = Path.home() / ".ssh"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = (directory / "known_hosts").resolve()
    endpoint = f"[{HOST}]:{port}"
    record = f"{endpoint} {key} orca-{cid}"
    # Multiple workspaces can start at once. Don't let ssh-keygen -R overwrite
    # known_hosts.old or drop aliases for other hosts sharing the same line.
    with (directory / ".orca-ai-ops.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lines = path.read_text().splitlines() if path.exists() else []
        if remove:
            if record not in lines:
                return
            lines.remove(record)
        else:
            matches = set()
            if lines:
                lookup = sp.run(
                    ["ssh-keygen", "-F", endpoint, "-f", path],
                    text=True,
                    stdout=sp.PIPE,
                    check=False,
                )
                if lookup.returncode not in (0, 1):
                    raise RuntimeError("Could not inspect SSH known_hosts")
                matches = set(lookup.stdout.splitlines())
            kept = []
            for line in lines:
                if line in matches and not line.startswith(("#", "@")):
                    names, rest = line.split(maxsplit=1)
                    if names.startswith("|1|") or names == endpoint:
                        continue
                    if endpoint in names.split(","):
                        line = ",".join(x for x in names.split(",") if x != endpoint) + " " + rest
                kept.append(line)
            lines = kept + [record]
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as new:
            new.writelines(line + "\n" for line in lines)
        os.replace(new.name, path)


def target_key(cid):
    endpoint = output("docker", "port", cid, "22/tcp")
    host, port = endpoint.rsplit(":", 1)
    if host != HOST:
        raise RuntimeError(f"Unexpected Docker port mapping: {endpoint}")
    # Read through the local daemon by immutable container ID, never ssh-keyscan.
    for _ in range(100):
        probe = sp.run(
            ["docker", "exec", cid, "cat", "/etc/ssh/ssh_host_ed25519_key.pub"],
            text=True,
            capture_output=True,
        )
        if probe.returncode == 0 and probe.stdout.startswith("ssh-ed25519 "):
            return int(port), " ".join(probe.stdout.split()[:2])
        if "not running" in probe.stderr:
            break
        time.sleep(0.1)
    sp.run(["docker", "logs", "--tail", "20", cid], stdout=sys.stderr)
    raise RuntimeError(f"Cannot read SSH host key from {cid}: {probe.stderr.strip()}")


def container_name(instance):
    if not instance or not isinstance(instance, str):
        raise ValueError("Missing Orca VM instance ID")
    slug = re.sub(r"[^a-zA-Z0-9_-]", "-", instance)[:45]
    if slug != instance:
        slug += "-" + hashlib.sha256(instance.encode()).hexdigest()[:12]
    return f"orca-ai-ops-{slug}"


def find_container(instance):
    name = container_name(instance)
    return output(
        "docker",
        "ps",
        "-aq",
        "--no-trunc",
        "--filter",
        f"name=^/{name}$",
        "--filter",
        f"label={LABEL}={instance}",
    )


def forget_pin(path, cid):
    # Destroy may be called after create was killed, with no recipeResult.
    if path.exists():
        saved = json.loads(path.read_text())
        if cid and cid != saved["resourceId"]:
            return
        host_pin(saved["resourceId"], saved["port"], saved["key"], remove=True)
        path.unlink(missing_ok=True)


def connect(cid, keyfile, port):
    # The host key file appears just before sshd starts listening.
    for _ in range(15):
        check = sp.run(
            [
                "ssh",
                "-F",
                "/dev/null",
                "-o",
                "BatchMode=yes",
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "ConnectTimeout=3",
                "-i",
                keyfile,
                "-p",
                str(port),
                f"node@{HOST}",
                "codex --version",
            ],
            text=True,
            capture_output=True,
        )
        if check.returncode == 0:
            return
        transient = ("Connection refused", "Connection reset by peer", "Connection closed by")
        if check.returncode != 255 or not any(msg in check.stderr for msg in transient):
            break
        time.sleep(0.2)
    raise RuntimeError(f"SSH to {HOST}:{port} failed: {check.stderr.strip()}")


def check_codex(runtime):
    # A user can sign in later via the volume. Keep the same warning as
    # "orca vm env doctor", but fail on a broken CLI or Docker exec.
    status = sp.run(
        [*runtime, "codex", "login", "status"], text=True, stdout=sp.PIPE, stderr=sp.STDOUT
    )
    if status.returncode == 0:
        return
    if status.returncode == 1 and status.stdout.strip() == "Not logged in":
        print(
            "Warning: Codex is not signed in. Run scripts/orca-vm/docker.sh login on the host.",
            file=sys.stderr,
        )
        return
    raise RuntimeError(f"docker exec codex login status failed (exit {status.returncode})")


def main(action, image, volume, state_dir):
    config = json.loads(STATE.read_text())
    payload = {} if action == "create" else json.load(sys.stdin)
    result = payload.get("recipeResult") or {}
    data = result.get("userData") or {}
    instance = (
        os.environ.get("ORCA_VM_INSTANCE_ID")
        or payload.get("instanceId")
        or data.get("instanceId", "")
    )
    name = container_name(instance)
    journal = Path(state_dir) / f"{name}.json"
    cid = find_container(instance)
    if cid and data.get("resourceId", cid) != cid:
        raise RuntimeError("Container no longer matches the Orca lifecycle payload")
    if action in ("destroy", "suspend"):
        if cid:
            if action == "suspend":
                output("docker", "stop", cid)
            else:
                output("docker", "rm", "--force", cid)
        forget_pin(journal, cid or data.get("resourceId"))
        return {}

    keyfile, public = identity()
    fresh = not cid
    started = False
    try:
        if fresh:
            if action == "resume":
                raise RuntimeError("Workspace container is missing. Cannot resume its checkout.")
            # Docker creates the named volume if necessary. Only the explicit
            # login command mounts it writable.
            cid = output(
                "docker",
                "create",
                "--init",  # Reap orphaned subprocesses from tools and test runners.
                "--pull",
                "never",
                "--name",
                name,
                "--label",
                f"{LABEL}={instance}",
                "--publish",
                f"{HOST}::22",
                "--mount",
                f"type=volume,src={volume},dst=/var/lib/orca-codex,readonly",
                "--env",
                f"ORCA_SSH_PUBLIC_KEY={public}",
                image,
            )
        if fresh or output("docker", "inspect", "--format", "{{.State.Running}}", cid) != "true":
            output("docker", "start", cid)
            started = True

        port, key = target_key(cid)
        if data.get("hostKey", key) != key:
            raise RuntimeError("The workspace SSH host key changed on resume")
        # Persist only the public pin before changing known_hosts. This also
        # handles a retry after Docker assigned a different loopback port.
        forget_pin(journal, None)
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text(json.dumps({"resourceId": cid, "port": port, "key": key}))
        host_pin(cid, port, key)
        connect(cid, keyfile, port)
        runtime = ["docker", "exec", "--user", "node", "--env", "GIT_TERMINAL_PROMPT=0", cid]
        check_codex(runtime)
        root = config["projectRoot"]
        if fresh or sp.run([*runtime, "test", "-d", f"{root}/.git"]).returncode:
            # Public clone. No desktop files, tokens or agent home enter the image.
            sp.run(
                [
                    *runtime,
                    "git",
                    "clone",
                    "--branch",
                    config["repoRef"],
                    "--",
                    config["repoUrl"],
                    root,
                ],
                check=True,
                stdout=sys.stderr,
            )
        return {
            "schemaVersion": 1,
            "connection": {
                "type": "ssh",
                "projectRoot": root,
                "target": {
                    "label": name,
                    "host": HOST,
                    "port": port,
                    "username": "node",
                    "identityFile": keyfile,
                    "identitiesOnly": True,
                },
            },
            "userData": {
                "provider": "docker",
                "resourceId": cid,
                "instanceId": instance,
                "hostKey": key,
            },
        }
    except BaseException:
        if fresh and cid:
            sp.run(["docker", "rm", "--force", cid], stdout=sp.DEVNULL)
        elif started:
            sp.run(["docker", "stop", cid], stdout=sp.DEVNULL)
        if cid:
            forget_pin(journal, cid)
        raise


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        print(json.dumps(main(*sys.argv[1:])))
    except (KeyError, OSError, ValueError, RuntimeError, sp.CalledProcessError) as error:
        sys.exit(str(error))
