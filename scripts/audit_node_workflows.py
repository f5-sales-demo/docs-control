#!/usr/bin/env python3
"""Inventory job Node.js runtimes on the organization's current default branches."""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING

from audit_python_workflows import _action_steps, _main, _values
from sync_node_version import BASELINE, VERSION

if TYPE_CHECKING:
    from audit_python_workflows import Tree

NODE_COMMAND = re.compile(
    r"""(?:^|[\s;&|"'(])(?:node(?:js)?|npm|npx|pnpm|yarn|corepack|semantic-release)(?:\s|$)""",
    re.MULTILINE,
)
SCRIPT = re.compile(
    r"""(?<![\w./-])(?:\./)?((?:[\w.-]+/)*[\w.-]+\.(?:sh|bash|ps1|[cm]?js))(?=[\s"';&|]|$)"""
)
NODE_IMAGE = re.compile(r"(?:^|/)node(?::([^@\s]+))?(?:@sha256:[a-f0-9]{64})?$")
FROM = re.compile(r"(?im)^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)")


def _node_command(source: Tree, command: str, seen: set[str]) -> bool:
    code = "\n".join(
        line for line in command.splitlines() if not line.lstrip().startswith("#")
    )
    if NODE_COMMAND.search(code) or re.match(r"^#![^\n]*\bnode\b", command):
        return True
    for path in SCRIPT.findall(code):
        if path not in seen and source.contains(path):
            seen.add(path)
            if _node_command(source, source.read(path), seen):
                return True
    return False


def _image_versions(image: str) -> set[str]:
    match = NODE_IMAGE.search(image)
    if not match:
        return set()
    return {(match[1] or "implicit image tag").split("-", 1)[0].removeprefix("v")}


def _setup_versions(options: dict, source: Tree, env: dict, matrix: dict) -> set[str]:
    version = options.get("node-version")
    if version:
        return {value.removeprefix("v") for value in _values(version, env, matrix)}
    version_file = options.get("node-version-file")
    if version_file and source.contains(version_file):
        value = source.read(version_file).strip().removeprefix("v")
        if VERSION.fullmatch(value):
            return {value}
    return {
        f"unresolved version file {version_file}" if version_file else "implicit setup"
    }


def _docker_versions(step: dict, source: Tree) -> set[str]:
    uses = step.get("uses", "")
    if uses.startswith("docker://"):
        image = uses.removeprefix("docker://")
        pins = _image_versions(image)
    elif uses.startswith("docker/build-push-action@"):
        image = step.get("with", {}).get("file", "Dockerfile")
        pins = set()
    else:
        return set()
    if source.contains(image.removeprefix("./")):
        for base in FROM.findall(source.read(image.removeprefix("./"))):
            pins.update(_image_versions(base))
    return pins


def _job_spec(
    job: dict, source: Tree, context: Tree, env: dict, organization: str
) -> tuple[bool, set[str]]:
    job_env = {**env, **job.get("env", {})}
    matrix = job.get("strategy", {}).get("matrix", {})
    if not isinstance(matrix, dict):
        matrix = {}
    image = job.get("container", "")
    if isinstance(image, dict):
        image = image.get("image", "")
    pins = _image_versions(image)
    uses_node = bool(pins)
    for action_source, step in _action_steps(
        source, context, job.get("steps", []), organization, set()
    ):
        action = step.get("uses", "")
        if action.startswith("actions/setup-node@"):
            step_env = {**job_env, **step.get("env", {})}
            pins.update(
                _setup_versions(step.get("with", {}), context, step_env, matrix)
            )
            uses_node = True
        elif action.startswith("hashicorp/setup-terraform@"):
            # The installed CLI wrapper selects Node from the job PATH.
            wrapper = step.get("with", {}).get("terraform_wrapper", True)
            uses_node = uses_node or str(wrapper).lower() != "false"
        else:
            docker_pins = _docker_versions(step, action_source)
            pins.update(docker_pins)
            command = step.get("run", "")
            uses_node = (
                uses_node
                or bool(docker_pins)
                or _node_command(action_source, command, set())
            )
    return uses_node, pins


if __name__ == "__main__":
    sys.exit(_main(BASELINE, VERSION, _job_spec, "node_jobs", "Node.js"))
