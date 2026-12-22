#!/usr/bin/env python3
"""Inventory Python usage on the organization's current default branches."""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import functools
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import yaml

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

REPO_PARTS = 2
ACTION_PARTS = 3
BASELINE = Path(__file__).resolve().parents[1] / ".github/config/python-version"
WORKFLOW = re.compile(r"(?:\.github/)?workflows/[^/]+\.ya?ml$")
VERSION = re.compile(r"3\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
ACTION_PIN = re.compile(r"(?:actions/setup-python|astral-sh/setup-uv)@")
ENV_REF = re.compile(r"\$\{\{\s*(env|matrix)\.([\w-]+)\s*\}\}")
PYTHON_COMMAND = re.compile(
    r"(?m)(?:^|[\s;&|\"'(])"
    r"(?:python(?:3(?:\.\d+)?)?(?:\.exe)?|pip(?:3)?|pytest|tox|nox|mkdocs|uvx)"
    r"(?:\s|$)|\buv\s+(?:run|sync|pip|venv|build|python)\b"
)
SCRIPT_PATH = re.compile(
    r"(?<![\w./-])(?:\./)?((?:[\w.-]+/)*[\w.-]+\.(?:py|sh|ps1))(?=[\s\"';&|]|$)"
)
IMAGE = re.compile(r"(?:^|/)python(?::([^@\s]+))?(?:@sha256:[0-9a-f]{64})?$")


def _github(endpoint: str, *, paginate: bool = False) -> Any:
    command = ["gh", "api"]
    if paginate:
        command += ["--paginate", "--slurp"]
    result = subprocess.run(  # noqa: S603 - Fixed gh subcommand, no shell.
        [*command, endpoint],
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if result.returncode:
        msg = f"GitHub lookup failed for {endpoint}: {result.stderr.strip()}"
        raise AuditError(msg)
    return json.loads(result.stdout)


@functools.cache
def _blob(repository: str, sha: str) -> str:
    payload = _github(f"repos/{repository}/git/blobs/{sha}")
    if payload.get("encoding") != "base64":
        msg = f"{repository}: unexpected encoding for blob {sha}"
        raise AuditError(msg)
    return base64.b64decode(payload["content"]).decode("utf-8")


class AuditError(RuntimeError):
    """Incomplete or invalid GitHub audit input."""


class Tree:
    """Tracked files at one immutable repository revision."""

    def __init__(self, repository: str, revision: str) -> None:
        """Read the recursive Git tree without checking out executables."""
        self.repository = repository
        self.revision = revision
        payload = _github(
            f"repos/{repository}/git/trees/{quote(revision, safe='')}?recursive=1"
        )
        self.truncated = bool(payload.get("truncated"))
        self.paths = self._files(payload["tree"])
        self.root = payload["sha"]
        if self.truncated:
            # Enumerate workflow directories independently. Resolve other files on
            # demand so a large unrelated subtree cannot hide a workflow.
            for prefix in (".github/workflows", "workflows"):
                directory = self._entry(prefix)
                if directory and directory["type"] == "tree":
                    self.paths.update(
                        {
                            f"{prefix}/{name}": sha
                            for name, sha in self._files(
                                self._directory(directory["sha"]).values()
                            ).items()
                        }
                    )

    @staticmethod
    def _files(entries: Iterable[dict]) -> dict[str, str]:
        return {
            obj["path"]: obj["sha"]
            for obj in entries
            if obj["type"] == "blob" and obj["mode"] != "120000"
        }

    def _directory(self, sha: str) -> dict:
        return _directory(self.repository, sha)

    def _entry(self, path: str) -> dict | None:
        sha = self.root
        entry = None
        for part in PurePosixPath(path).parts:
            entry = self._directory(sha).get(part)
            if entry is None:
                return None
            sha = entry["sha"]
        return entry

    def contains(self, path: str) -> bool:
        """Check for a tracked regular file, including in large trees."""
        if path in self.paths:
            return True
        if not self.truncated:
            return False
        entry = self._entry(path)
        if not entry or entry["type"] != "blob" or entry["mode"] == "120000":
            return False
        self.paths[path] = entry["sha"]
        return True

    def read(self, path: str) -> str:
        """Read a tracked UTF-8 blob."""
        if not self.contains(path):
            msg = f"{self.repository}@{self.revision}: missing {path}"
            raise AuditError(msg)
        return _blob(self.repository, self.paths[path])

    def _python_script(self, path: str, seen: set[str]) -> bool:
        if path in seen or not self.contains(path):
            return False
        seen.add(path)
        if path.endswith(".py"):
            return True
        return self.python_run(self.read(path), seen)

    def python_run(self, command: str, seen: set[str] | None = None) -> bool:
        """Identify Python commands or explicit script calls in a run step."""
        if PYTHON_COMMAND.search(command):
            return True
        if seen is None:
            seen = set()
        return any(
            self._python_script(path, seen) for path in SCRIPT_PATH.findall(command)
        )


@functools.cache
def _directory(repository: str, sha: str) -> dict:
    payload = _github(f"repos/{repository}/git/trees/{sha}")
    if payload.get("truncated"):
        msg = f"{repository}: Git directory {sha} is truncated"
        raise AuditError(msg)
    return {entry["path"]: entry for entry in payload["tree"]}


@functools.cache
def _tree(repository: str, revision: str) -> Tree:
    return Tree(repository, revision)


def _values(value: object, env: dict, matrix: dict) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    value = str(value)
    match = ENV_REF.fullmatch(value)
    if not match:
        return value.splitlines()
    namespace = env if match[1] == "env" else matrix
    resolved = namespace.get(match[2], value)
    if isinstance(resolved, list):
        return [str(item) for item in resolved]
    return str(resolved).splitlines()


def _action_steps(
    source: Tree, context: Tree, steps: list, org: str, seen: set
) -> Iterator[tuple[Tree, dict]]:
    workspace_paths: dict[str, Tree] = {}
    for step in steps:
        yield source, step
        uses = step.get("uses", "")
        if uses.startswith("actions/checkout@"):
            inputs = step.get("with", {})
            prefix = inputs.get("path", "").strip("/")
            repo = inputs.get("repository", context.repository)
            revision = inputs.get("ref", "")
            if (
                prefix
                and repo == context.repository
                and revision in {"", "${{ github.sha }}"}
            ):
                workspace_paths[prefix + "/"] = context
        if uses.startswith("./"):
            target_tree = context
            path = uses.removeprefix("./")
            prefixes = [prefix for prefix in workspace_paths if path.startswith(prefix)]
            if prefixes:
                prefix = max(prefixes, key=len)
                target_tree = workspace_paths[prefix]
                path = path.removeprefix(prefix)
        else:
            remote, sep, ref = uses.partition("@")
            parts = remote.split("/", 2)
            if not sep or len(parts) < REPO_PARTS or parts[0].lower() != org.lower():
                continue
            repo = "/".join(parts[:2])
            target_tree = _tree(repo, ref)
            path = parts[2] if len(parts) == ACTION_PARTS else ""
        for name in ("action.yml", "action.yaml"):
            target = str(PurePosixPath(path) / name)
            if target_tree.contains(target):
                break
        else:
            msg = f"{target_tree.repository}@{target_tree.revision}: missing action {path}"
            raise AuditError(msg)
        key = (target_tree.repository, target_tree.revision, target)
        if key in seen:
            msg = f"Recursive composite action: {key}"
            raise AuditError(msg)
        action = yaml.safe_load(target_tree.read(target))
        runs = action.get("runs", {})
        if runs.get("using") == "composite":
            seen.add(key)
            yield from _action_steps(
                target_tree, context, runs.get("steps", []), org, seen
            )
            seen.remove(key)
        elif runs.get("using") == "docker":
            yield target_tree, {"uses": "docker://" + runs.get("image", "")}


def _docker_spec(image: str, source: Tree) -> tuple[bool, list[str]]:
    match = IMAGE.search(image)
    if match:
        tag = (match[1] or "implicit").split("-", 1)[0]
        return True, [tag]
    if PurePosixPath(image).name.startswith("Dockerfile") and source.contains(image):
        content = source.read(image)
        explicit = re.findall(r"(?mi)^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", content)
        for base in explicit:
            is_python, result = _docker_spec(base, source)
            if is_python:
                return True, result
        return source.python_run(content), []
    return False, []


def _audit_workflow(
    source: Tree, context: Tree, path: str, org: str, version: str, seen: set
) -> Iterator[dict]:
    key = (source.repository, source.revision, path)
    if key in seen:
        msg = f"Recursive reusable workflow: {key}"
        raise AuditError(msg)
    seen.add(key)
    workflow = yaml.safe_load(source.read(path))
    for job_id, job in workflow.get("jobs", {}).items():
        uses = job.get("uses", "")
        if uses.startswith("./"):
            yield from _audit_workflow(
                source, context, uses.removeprefix("./"), org, version, seen
            )
            continue
        if uses.lower().startswith(org.lower() + "/") and "@" in uses:
            remote, _, ref = uses.partition("@")
            owner, repo, target = remote.split("/", 2)
            yield from _audit_workflow(
                _tree(f"{owner}/{repo}", ref), context, target, org, version, seen
            )
            continue
        env = {**workflow.get("env", {}), **job.get("env", {})}
        matrix = job.get("strategy", {}).get("matrix", {})
        if not isinstance(matrix, dict):
            matrix = {}
        pins = []
        python = False
        container = job.get("container", "")
        image = container.get("image", "") if isinstance(container, dict) else container
        if image:
            python, pins = _docker_spec(image, source)
        for action_source, step in _action_steps(
            source, context, job.get("steps", []), org, set()
        ):
            action = step.get("uses", "")
            inputs = step.get("with", {})
            command = step.get("run", "")
            step_env = {**env, **step.get("env", {})}
            if ACTION_PIN.match(action):
                selected = inputs.get("python-version")
                version_file = inputs.get("python-version-file")
                if selected:
                    python = True
                    pins.extend(_values(selected, step_env, matrix))
                elif version_file:
                    python = True
                    if context.contains(version_file):
                        pins.extend(context.read(version_file).splitlines())
                    else:
                        pins.append(f"unresolved file {version_file}")
                elif action.startswith("actions/setup-python@"):
                    python = True
                    pins.append("implicit")
            if action.startswith("docker/build-push-action@"):
                dockerfile = inputs.get("file", "Dockerfile").removeprefix("./")
                is_python, docker_pins = _docker_spec(dockerfile, context)
                python = python or is_python
                pins.extend(docker_pins)
            if action.startswith("docker://"):
                is_python, docker_pins = _docker_spec(
                    action.removeprefix("docker://"), action_source
                )
                python = python or is_python
                pins.extend(docker_pins)
            if command and (
                step.get("shell", "").startswith("python")
                or action_source.python_run(command)
                or (context is not action_source and context.python_run(command))
            ):
                python = True
                if "UV_PYTHON" in step_env and re.search(r"\buvx?\s", command):
                    pins.extend(_values(step_env["UV_PYTHON"], step_env, matrix))
                pins.extend(
                    re.findall(
                        r"\buv\s+(?:run|venv|sync|python install)\b[^\n]*?--python[= ]+['\"]?([0-9.]+)",
                        command,
                    )
                )
        if python:
            yield {
                "source": source.repository,
                "revision": source.revision,
                "path": path,
                "job": job_id,
                "pins": sorted(set(pins)),
                "status": "exact-pin" if set(pins) == {version} else "review",
            }
    seen.remove(key)


def _inventory(repo: dict, org: str, version: str) -> dict:
    name = repo["full_name"]
    branch = repo["default_branch"]
    if repo["archived"] or repo["disabled"]:
        return {
            "repository": name,
            "status": "archived" if repo["archived"] else "disabled",
        }
    try:
        try:
            ref = _github(f"repos/{name}/git/ref/heads/{quote(branch, safe='')}")
        except RuntimeError as error:
            if repo["size"] == 0 and "(HTTP 409)" in str(error):
                return {"repository": name, "status": "empty"}
            raise
        sha = ref["object"]["sha"]
        source = _tree(name, sha)
        workflows = sorted(path for path in source.paths if WORKFLOW.fullmatch(path))
        hits = []
        errors = []
        for path in workflows:
            try:
                hits.extend(_audit_workflow(source, source, path, org, version, set()))
            except (
                RuntimeError,
                KeyError,
                ValueError,
                TypeError,
                AttributeError,
                yaml.YAMLError,
            ) as error:
                errors.append(f"{path}: {error}")
        return {
            "repository": name,
            "status": "audited",
            "commit": sha,
            "workflows": len(workflows),
            "python_jobs": hits,
            "errors": errors,
        }
    except (RuntimeError, subprocess.TimeoutExpired, KeyError, ValueError) as error:
        return {"repository": name, "status": "error", "error": str(error)}


def _main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization", default="f5-sales-demo")
    parser.add_argument("--repository", action="append", default=[])
    args = parser.parse_args()
    version = BASELINE.read_text(encoding="utf-8").strip()
    if not VERSION.fullmatch(version) or not re.fullmatch(
        r"[a-zA-Z0-9-]+", args.organization
    ):
        parser.error("A valid organization and exact CPython baseline are required")
    repositories = sorted(
        [
            repo
            for page in _github(
                f"orgs/{args.organization}/repos?per_page=100&type=all", paginate=True
            )
            for repo in page
            if not args.repository or repo["name"] in args.repository
        ],
        key=lambda repo: repo["name"],
    )
    unknown = set(args.repository) - {repo["name"] for repo in repositories}
    if unknown:
        parser.error("Unknown repositories: " + ", ".join(sorted(unknown)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda repo: _inventory(repo, args.organization, version), repositories
            )
        )
    print(json.dumps({"baseline": version, "repositories": results}, indent=2))
    return int(
        any(
            result["status"] in {"error", "disabled"}
            or result.get("errors")
            or any(job["status"] == "review" for job in result.get("python_jobs", []))
            for result in results
        )
    )


if __name__ == "__main__":
    sys.exit(_main())
