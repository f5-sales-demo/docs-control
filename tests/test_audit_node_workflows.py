"""Test shell-level Node use installed by workflow actions."""

import sys
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

with patch.object(
    sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]
):
    audit = import_module("audit_node_workflows")


@pytest.mark.parametrize(
    ("wrapper_options", "node_setup", "expected"),
    [
        ({}, {}, (True, set())),
        ({}, {"node-version": "26.15.1"}, (True, {"26.15.1"})),
        ({"terraform_wrapper": False}, {}, (False, set())),
        ({"terraform_wrapper": "false"}, {}, (False, set())),
    ],
)
def test_terraform_wrapper_uses_job_node(wrapper_options, node_setup, expected):
    steps = [{"uses": "hashicorp/setup-terraform@v4", "with": wrapper_options}]
    if node_setup:
        steps.insert(0, {"uses": "actions/setup-node@v7", "with": node_setup})
    tree = SimpleNamespace(repository="example/project")

    # pylint: disable-next=protected-access
    assert audit._job_spec({"steps": steps}, tree, tree, {}, "example") == expected
