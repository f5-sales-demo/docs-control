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
    from collections.abc import Callable, Iterable, Iterator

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


def _remote_reference(uses: str, organization: str) -> tuple[Tree, str] | None:
    remote, separator, revision = uses.partition("@")
    parts = remote.split("/", 2)
    if (
        not separator
        or len(parts) < REPO_PARTS
        or parts[0].lower() != organization.lower()
    ):
        return None
    repository = "/".join(parts[:REPO_PARTS])
    path = parts[2] if len(parts) == ACTION_PARTS else ""
    return _tree(repository, revision), path


def _action_target(
    uses: str, source: Tree, context: Tree, organization: str, workspace_paths: set[str]
) -> tuple[Tree, str] | None:
    if uses.startswith("$/"):
        return source, uses.removeprefix("$/")
    if not uses.startswith("./"):
        return _remote_reference(uses, organization)
    path = uses.removeprefix("./")
    matches = [prefix for prefix in workspace_paths if path.startswith(prefix)]
    if matches:
        path = path.removeprefix(max(matches, key=len))
    return context, path


def _checkout_path(step: dict, repository: str) -> str:
    if not step.get("uses", "").startswith("actions/checkout@"):
        return ""
    options = step.get("with", {})
    if options.get("repository", repository) != repository:
        return ""
    if options.get("ref", "") not in {"", "${{ github.sha }}"}:
        return ""
    path = options.get("path", "").strip("/")
    return path + "/" if path else ""


def _action_document(source: Tree, path: str) -> tuple[str, dict]:
    for name in ("action.yml", "action.yaml"):
        target = str(PurePosixPath(path) / name)
        if source.contains(target):
            return target, yaml.safe_load(source.read(target))
    msg = f"{source.repository}@{source.revision}: missing action {path}"
    raise AuditError(msg)


def _action_steps(
    source: Tree, context: Tree, steps: list, organization: str, seen: set
) -> Iterator[tuple[Tree, dict]]:
    workspace_paths: set[str] = set()
    for step in steps:
        yield source, step
        checkout = _checkout_path(step, context.repository)
        if checkout:
            workspace_paths.add(checkout)
        target = _action_target(
            step.get("uses", ""), source, context, organization, workspace_paths
        )
        if target is None:
            continue
        action_source, path = target
        path, action = _action_document(action_source, path)
        key = (action_source.repository, action_source.revision, path)
        if key in seen:
            msg = f"Recursive composite action: {key}"
            raise AuditError(msg)
        runs = action.get("runs", {})
        if runs.get("using") == "composite":
            seen.add(key)
            yield from _action_steps(
                action_source, context, runs.get("steps", []), organization, seen
            )
            seen.remove(key)
        elif runs.get("using") == "docker":
            yield action_source, {"uses": "docker://" + runs.get("image", "")}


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


def _setup_spec(
    action: str, options: dict, context: Tree, env: dict, matrix: dict
) -> tuple[bool, list[str]]:
    selected = options.get("python-version")
    if selected:
        return True, _values(selected, env, matrix)
    version_file = options.get("python-version-file")
    if version_file:
        if context.contains(version_file):
            return True, context.read(version_file).splitlines()
        return True, [f"unresolved file {version_file}"]
    if action.startswith("actions/setup-python@"):
        return True, ["implicit"]
    return False, []


def _command_pins(command: str, env: dict, matrix: dict) -> list[str]:
    pins = re.findall(
        r"\buv\s+(?:run|venv|sync|python install)\b[^\n]*?--python[= ]+['\"]?([0-9.]+)",
        command,
    )
    if "UV_PYTHON" in env and re.search(r"\buvx?\s", command):
        pins.extend(_values(env["UV_PYTHON"], env, matrix))
    if (
        "RUNNER_TOOL_CACHE" in command
        and "/Python/$PYTHON_VERSION" in command
        and "PYTHON_VERSION" in env
    ):
        pins.extend(_values(env["PYTHON_VERSION"], env, matrix))
    return pins


def _step_spec(
    source: Tree, context: Tree, step: dict, env: dict, matrix: dict
) -> tuple[bool, list[str]]:
    action = step.get("uses", "")
    options = step.get("with", {})
    step_env = {**env, **step.get("env", {})}
    if ACTION_PIN.match(action):
        return _setup_spec(action, options, context, step_env, matrix)
    if action.startswith("docker/build-push-action@"):
        return _docker_spec(
            options.get("file", "Dockerfile").removeprefix("./"), context
        )
    if action.startswith("docker://"):
        return _docker_spec(action.removeprefix("docker://"), source)
    command = step.get("run", "")
    if command and (
        step.get("shell", "").startswith("python")
        or source.python_run(command)
        or (context is not source and context.python_run(command))
    ):
        return True, _command_pins(command, step_env, matrix)
    return False, []


def _job_spec(
    job: dict, source: Tree, context: Tree, env: dict, org: str
) -> tuple[bool, set[str]]:
    effective_env = {**env, **job.get("env", {})}
    matrix = job.get("strategy", {}).get("matrix", {})
    if not isinstance(matrix, dict):
        matrix = {}
    image = job.get("container", "")
    if isinstance(image, dict):
        image = image.get("image", "")
    python, image_pins = _docker_spec(image, source)
    pins = set(image_pins)
    for action_source, step in _action_steps(
        source, context, job.get("steps", []), org, set()
    ):
        is_python, step_pins = _step_spec(
            action_source, context, step, effective_env, matrix
        )
        python = python or is_python
        pins.update(step_pins)
    return python, pins


def _audit_workflow(
    source: Tree,
    context: Tree,
    path: str,
    org: str,
    seen: set,
    job_spec: Callable[..., tuple[bool, set[str]]] = _job_spec,
) -> Iterator[dict]:
    key = (source.repository, source.revision, path)
    if key in seen:
        msg = f"Recursive reusable workflow: {key}"
        raise AuditError(msg)
    seen.add(key)
    workflow = yaml.safe_load(source.read(path))
    for job_id, job in workflow.get("jobs", {}).items():
        uses = job.get("uses", "")
        target: tuple[Tree, str] | None
        if uses.startswith(("./", "$/")):
            target = source, uses[2:]
        else:
            target = _remote_reference(uses, org)
        if target is not None:
            yield from _audit_workflow(
                target[0], context, target[1], org, seen, job_spec
            )
            continue
        uses_runtime, pins = job_spec(
            job, source, context, workflow.get("env", {}), org
        )
        if uses_runtime:
            yield {
                "source": source.repository,
                "revision": source.revision,
                "path": path,
                "job": job_id,
                "pins": sorted(pins),
            }
    seen.remove(key)


def _inventory(
    repo: dict,
    org: str,
    version: str,
    job_spec: Callable[..., tuple[bool, set[str]]] = _job_spec,
    job_key: str = "python_jobs",
) -> dict:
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
        hits: list[dict] = []
        errors = []
        for path in workflows:
            try:
                hits.extend(_audit_workflow(source, source, path, org, set(), job_spec))
            except (
                RuntimeError,
                KeyError,
                ValueError,
                TypeError,
                AttributeError,
                yaml.YAMLError,
            ) as error:
                errors.append(f"{path}: {error}")
        for hit in hits:
            hit["status"] = "exact-pin" if hit["pins"] == [version] else "review"
        return {
            "repository": name,
            "status": "audited",
            "commit": sha,
            "workflows": len(workflows),
            job_key: hits,
            "errors": errors,
        }
    except (RuntimeError, subprocess.TimeoutExpired, KeyError, ValueError) as error:
        return {"repository": name, "status": "error", "error": str(error)}


def _main(
    baseline: Path = BASELINE,
    version_pattern: re.Pattern[str] = VERSION,
    job_spec: Callable[..., tuple[bool, set[str]]] = _job_spec,
    job_key: str = "python_jobs",
    runtime: str = "CPython",
) -> int:
    parser = argparse.ArgumentParser(
        description=f"Inventory {runtime} on the organization's current default branches."
    )
    parser.add_argument("--organization", default="f5-sales-demo")
    parser.add_argument("--repository", action="append", default=[])
    args = parser.parse_args()
    version = baseline.read_text(encoding="utf-8").strip()
    if not version_pattern.fullmatch(version) or not re.fullmatch(
        r"[a-zA-Z0-9-]+", args.organization
    ):
        parser.error(f"A valid organization and exact {runtime} baseline are required")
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
                lambda repo: _inventory(
                    repo, args.organization, version, job_spec, job_key
                ),
                repositories,
            )
        )
    print(json.dumps({"baseline": version, "repositories": results}, indent=2))
    return int(
        any(
            result["status"] in {"error", "disabled"}
            or result.get("errors")
            or any(job["status"] == "review" for job in result.get(job_key, []))
            for result in results
        )
    )


if __name__ == "__main__":
    sys.exit(_main())
