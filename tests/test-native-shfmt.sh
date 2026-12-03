#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
python3 - "$repo_root/.github/workflows/super-linter.yml" <<'PYTEST'
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

workflow = yaml.safe_load(Path(sys.argv[1]).read_text())
steps = {step.get("name"): step for step in workflow["jobs"]["lint"]["steps"]}
step = steps["Run native shell formatting"]
assert step.get("continue-on-error", False) is False
assert steps["Run Super-Linter"]["env"]["VALIDATE_SHELL_SHFMT"] is False
assert "shfmt_v3.15.0_linux_amd64" in step["run"]
assert "f2492d84c0608cccadabf7b1f94f0b669352f17c5d19ecac5f1418b6835f5e41" in step["run"]
script = step["run"].split("# BEGIN SHFMT VALIDATION\n", 1)[1].split(
    "\n# END SHFMT VALIDATION", 1
)[0]
formatter = shutil.which("shfmt")
assert formatter is not None
assert subprocess.check_output([formatter, "--version"], text=True).strip() == "v3.15.0"

with tempfile.TemporaryDirectory(prefix="native-shfmt-test-") as directory:
    root = Path(directory)
    tool_dir = root / "tools"
    tool_dir.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    (root / ".editorconfig").write_text("root = true\n[*]\nindent_style = space\nindent_size = 2\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    fixtures = {
        "file with spaces.sh": "#!/bin/sh\necho good\n",
        "-leading.sh": "#!/bin/sh\necho good\n",
        "new\nline.sh": "#!/bin/sh\necho good\n",
        "script": "#!/usr/bin/env bash\necho good\n",
        "regular.txt": "if then this is ordinary text\n",
        "vendor/ignored.sh": "if then\n",
    }
    for name, content in fixtures.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "candidate"], cwd=root, check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    env = os.environ | {
        "EVENT_NAME": "pull_request", "BASE_SHA": base, "HEAD_SHA": head,
        "SHFMT_BIN": formatter, "SHFMT_DIR": str(tool_dir),
    }
    def run(**changes):
        return subprocess.run(
            ["bash", "-c", "set -euo pipefail\n" + script], cwd=root, env=env | changes,
            capture_output=True, text=True, check=False,
        )
    result = run()
    assert result.returncode == 0, (base, head, result.stderr)
    targets = (tool_dir / "files").read_bytes().split(b"\0")[:-1]
    assert set(targets) == {
        b"./file with spaces.sh", b"./-leading.sh", b"./new\nline.sh", b"./script",
    }, targets
    result = run(EVENT_NAME="workflow_dispatch")
    assert result.returncode == 0, (base, head, result.stderr)
    result = run(BASE_SHA="invalid")
    assert result.returncode != 0, result.stderr
    assert run(EVENT_NAME="push").returncode != 0
    (root / "file with spaces.sh").write_text("#!/bin/sh\nif then\n")
    assert run().returncode != 0
    (root / "file with spaces.sh").write_text("#!/bin/sh\nif true;then\necho bad\nfi\n")
    assert run().returncode != 0
    (root / "file with spaces.sh").write_text("#!/bin/sh\necho good\n")
    (root / "file with spaces.sh").unlink()
    (root / "file with spaces.sh").symlink_to("regular.txt")
    assert run().returncode != 0
    (root / "file with spaces.sh").unlink()
    assert run().returncode == 0
print("Native shfmt discovery, formats, failures and path handling passed")
PYTEST
