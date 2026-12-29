"""Verify the selected shared Biome version before any lint execution."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/super-linter.yml"
VERSION_KEY = "QUALIFIED_BIOME_VERSION"
EXPECTED_VERSION = "2.6.9"
SETUP_ACTION = "biomejs/setup-biome@4c91541eaada48f67d7dbd7833600ce162b68f51"


def selected_guard() -> tuple[str, dict[str, str]]:
    """Read the real ordinary workflow's selection and guard."""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["lint"]
    environment = job.get("env", {})
    assert environment.get(VERSION_KEY) == EXPECTED_VERSION
    steps = job["steps"]
    setup = [
        s for s in steps if str(s.get("uses", "")).startswith("biomejs/setup-biome@")
    ]
    assert len(setup) == 1
    assert setup[0]["uses"] == SETUP_ACTION
    assert setup[0]["with"]["version"] == "${{ env.QUALIFIED_BIOME_VERSION }}"
    guards = [s for s in steps if s.get("name") == "Verify selected Biome"]
    assert len(guards) == 1
    guard = guards[0]
    assert steps.index(setup[0]) < steps.index(guard)
    assert setup[0]["if"] == "github.repository != 'f5-sales-demo/xcsh'"
    select, restore, install = (
        next(step for step in steps if step["name"] == name)
        for name in (
            "Select qualified xcsh Biome asset",
            "Restore xcsh Biome cache from main",
            "Verify or download xcsh Biome",
        )
    )
    for step in (select, restore, install):
        assert step["if"] == "github.repository == 'f5-sales-demo/xcsh'"
    assert steps.index(select) < steps.index(restore) < steps.index(install)
    assert steps.index(install) < steps.index(guard)
    assert restore["with"]["path"] == "~/.cache/xcsh-qualified-biome"
    assert restore["with"]["key"] == "${{ steps.xcsh_biome.outputs.cache_key }}"
    assert "scripts/install-qualified-biome.sh" in select["run"]
    assert '"$QUALIFIED_BIOME_VERSION" "$RUNNER_ARCH"' in install["run"]
    lint = next(s for s in steps if s.get("name") == "Run Biome")
    assert steps.index(guard) < steps.index(lint)
    assert not guard.get("continue-on-error", False)
    assert not lint.get("continue-on-error", False)
    assert "always()" not in str(lint.get("if", ""))
    return guard["run"], {VERSION_KEY: environment[VERSION_KEY]}


def run_guard(
    tmp_path: Path, output: str, status: int = 0
) -> subprocess.CompletedProcess[str]:
    """Exercise that exact shell guard against an owned CLI fixture."""
    guard, environment = selected_guard()
    binary = tmp_path / "biome"
    binary.write_text(
        "#!/bin/sh\nprintf '%s' " + shlex.quote(output) + f"\nexit {status}\n",
        encoding="utf-8",
    )
    binary.chmod(0o700)
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(  # noqa: S603 - audited repository guard, owned quoted CLI fixture
        [
            bash,
            "--noprofile",
            "--norc",
            "-c",
            guard + "\nprintf lint-ran > lint-marker\n",
        ],
        cwd=tmp_path,
        env={
            **environment,
            "PATH": str(tmp_path) + os.pathsep + os.defpath,
            "LC_ALL": "C",
        },
        text=True,
        capture_output=True,
        check=False,
    )


def test_one_current_selection_binds_setup_guard_and_lint() -> None:
    """The installed version and actual check cannot drift independently."""
    selected_guard()


def test_current_version_reaches_lint(tmp_path: Path) -> None:
    """The verified current version permits the following lint step."""
    result = run_guard(tmp_path, "Version: 2.6.9\n")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "lint-marker").read_text() == "lint-ran"


@pytest.mark.parametrize(
    "output",
    [
        "Version: 2.5.6\n",
        "",
        "not a version\n",
        "Version: 2.6.9\nVersion: 2.6.9\n",
        "Version: 2.6.9 $(touch injection-marker)\n",
    ],
)
def test_wrong_or_ambiguous_output_refuses_before_lint(
    tmp_path: Path, output: str
) -> None:
    """Unexpected output cannot submit lint or execute embedded shell text."""
    result = run_guard(tmp_path, output)
    assert result.returncode != 0
    assert not (tmp_path / "lint-marker").exists()
    assert not (tmp_path / "injection-marker").exists()


def test_failed_producer_cannot_pass_with_correct_looking_output(
    tmp_path: Path,
) -> None:
    """Matching stdout cannot override a failed version producer."""
    result = run_guard(tmp_path, "Version: 2.6.9\n", status=17)
    assert result.returncode != 0
    assert not (tmp_path / "lint-marker").exists()
