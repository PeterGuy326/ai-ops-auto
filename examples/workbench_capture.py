"""Run a fully local, synthetic task and verify its durable artifact receipt."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    with tempfile.TemporaryDirectory(prefix="workbench-example-") as scratch:
        folder = Path(scratch)
        env = {**os.environ, "DATA_DIR": str(folder / "data")}
        def write(name, data):
            path = folder / name
            path.write_text(json.dumps(data), encoding="utf-8")
            return str(path)
        def run(*args):
            proc = subprocess.run([sys.executable, "-m", "ai_ops.cli", "agent", "harness", *args],
                                  env=env, text=True, capture_output=True)
            if proc.returncode:
                raise RuntimeError(proc.stdout or proc.stderr)
            return json.loads(proc.stdout)

        source = folder / "demo.html"
        source.write_text("<title>Sample</title><style>body{background:navy;color:white}</style>"
                          "<h1>Frame sample</h1>", encoding="utf-8")
        preset = write("presets.json", {"demo": {"kind": "page", "source": str(source),
                       "output": str(folder / "artifacts"), "seconds": 2}})
        grants = {"role": "producer", "capability": "local.capture", "channel": "offline",
                  "account": "fixture"}
        sop = write("sop.json", {"steps": [{**grants, "name": "record", "inputs": {"preset": "demo"},
                                             "acceptance": "Decode the captured frames"}]})
        deployment = write("bindings.json", {"bindings": [{**grants, "bot": "local-recorder",
                           "max_budget": 0, "external_effect": False,
                           "command": [sys.executable, "-m", "ai_ops.agent_contract.media_worker", preset]}]})
        run("edit", "recipe", "0", sop)
        run("edit", "script", "0", write("script.json", {"body": "Synthetic demo"}))
        run("plan", "example", "record and decode", "local demo", "recipe", "1", "script")
        run("edit", "script", "1", write("script.json", {"body": "Approved demo"}))
        receipt = run("work", "example", deployment)["result"]
        persisted = run("read", "example")["steps"][0]
        assert persisted["revision"] == 2 and persisted["result"] == receipt
        assert Path(receipt["artifact"]).is_file() and receipt["decoded"]
        print(json.dumps({key: receipt[key] for key in ("duration_seconds", "width", "height", "tracks", "decoded")}))


if __name__ == "__main__":
    main()
