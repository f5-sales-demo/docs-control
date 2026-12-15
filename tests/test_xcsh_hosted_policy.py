"""Behavioral coverage for current xcsh hosted route policy."""

import copy
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "xcsh_hosted_auditor", ROOT / "scripts/audit-runner-workflows.py"
)
assert SPEC is not None
assert SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class XcshHostedPolicyTests(unittest.TestCase):
    def test_qualified_xcsh_images_keep_resource_profiles_and_socket_boundary(self):
        shared_profiles = copy.deepcopy(self.policy["profiles"])
        pins = {
            "socketless": "26b5415d6d62ce46d7f22c146954f3eabe0fcf228bc78791ce51fd77dc6a1bc3",
            "compute": "26b5415d6d62ce46d7f22c146954f3eabe0fcf228bc78791ce51fd77dc6a1bc3",
            "container-build": "2ad97a7dfa9e240e81b4771af9b9a47c1c48d89f5cd3d8449cdd46fccb879cc0",
        }
        for route, digest in pins.items():
            self.policy["repositories"]["f5-sales-demo/xcsh"]["runner"][
                "arc_scale_sets"
            ][route]["image"] = (
                "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + digest
            )
        self.routes = MODULE.repository_routes(self.policy, "f5-sales-demo/xcsh")
        assert shared_profiles == self.policy["profiles"]
        assert (
            self.routes["profiles_by_label"]["xcsh-container-build"]
            == "container-build"
        )
        assert self.routes["profiles_by_label"]["xcsh-socketless"] == "ubuntu-24.04"
        errors = self.audit(
            ".github/workflows/ci.yml",
            "unqualified",
            "xcsh-container-build",
            docker=True,
        )
        assert not any(
            "Docker workload requires a Docker socket profile" in error
            for error in errors
        )
        assert any("complete same-repository guard" in error for error in errors)
        self.test_socketless_route_still_cannot_run_docker()
        self.policy["repositories"]["f5-sales-demo/xcsh"]["runner"]["arc_scale_sets"][
            "socketless"
        ]["image"] = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + "0" * 64
        rejected = False
        try:
            MODULE.repository_routes(self.policy, "f5-sales-demo/xcsh")
        except MODULE.AuditError:
            rejected = True
        assert rejected

    def setUp(self):
        self.policy, self.exceptions = MODULE.load_policy(
            ROOT / ".github/config/self-hosted-runner-policy.json",
            "f5-sales-demo/xcsh",
        )
        self.routes = MODULE.repository_routes(self.policy, "f5-sales-demo/xcsh")

    def audit(self, path, name, label, docker=False):
        job = {
            "runs-on": label,
            "steps": [{"run": "docker version" if docker else "echo verify"}],
        }
        workflow = {"on": {"pull_request": {}}, "jobs": {name: job}}
        return MODULE.audit_job(
            "f5-sales-demo/xcsh",
            path,
            name,
            job,
            self.policy["profiles"],
            self.routes,
            self.exceptions,
            (self.policy["defaults"]["profile"], workflow),
        )

    def test_current_mac_release_and_recovery_routes(self):
        for path, name, label in [
            (".github/workflows/ci.yml", "create-release", "macos-15"),
            (".github/workflows/ci.yml", "update-homebrew", "macos-15"),
            (
                ".github/workflows/release-github-backfill.yml",
                "backfill",
                "macos-latest",
            ),
        ]:
            with self.subTest(job=name):
                assert self.audit(path, name, label) == []

    def test_old_mac_label_cannot_replace_current_routes(self):
        for path, name in [
            (".github/workflows/ci.yml", "create-release"),
            (".github/workflows/ci.yml", "update-homebrew"),
            (".github/workflows/release-github-backfill.yml", "backfill"),
        ]:
            with self.subTest(job=name):
                assert self.audit(path, name, "macos-14")

    def test_other_hosted_labels_cannot_replace_pinned_arm_verification(self):
        for name in ("create-release", "update-homebrew"):
            for label in ("macos-26", "macos-15-intel", "ubuntu-24.04"):
                with self.subTest(job=name, label=label):
                    assert self.audit(".github/workflows/ci.yml", name, label)

    def test_exact_native_arm_container_build_route(self):
        assert (
            self.audit(
                ".github/workflows/container.yml",
                "container-build-arm64",
                "ubuntu-24.04-arm",
                docker=True,
            )
            == []
        )

    def test_restricted_eks_arm64_jobs_require_exact_guards_and_socketless_gate(self):
        repository = "f5-sales-demo/xcsh"
        path = ".github/workflows/container.yml"
        label = "xcsh-container-build-arm64"
        for job_id in ("container-build-arm64", "publish-ghcr-arm64"):
            guard = MODULE.XCSH_ARM64_CONTAINER_GUARDS[(repository, path, job_id)]
            job = {
                "runs-on": label,
                "if": guard,
                "needs": ["trust-gate"],
                "steps": [{"run": "docker version"}],
            }
            jobs = {"trust-gate": {"runs-on": "xcsh-socketless"}, job_id: job}
            workflow = {
                "on": {"pull_request": {}, "push": {}, "workflow_dispatch": {}},
                "jobs": jobs,
            }
            arguments = (self.policy["profiles"], self.routes, self.exceptions)
            context = (self.policy["defaults"]["profile"], workflow)
            assert (
                MODULE.audit_job(repository, path, job_id, job, *arguments, context)
                == []
            )
            changes: tuple[dict[str, object], ...] = ({"if": "always()"}, {"needs": []})
            for changed in changes:
                changed_job = {**job, **changed}
                changed_workflow = {
                    **workflow,
                    "jobs": {**jobs, job_id: changed_job},
                }
                assert MODULE.audit_job(
                    repository,
                    path,
                    job_id,
                    changed_job,
                    *arguments,
                    (self.policy["defaults"]["profile"], changed_workflow),
                )
            assert MODULE.audit_job(
                repository, path, "unapproved", job, *arguments, context
            )

    def test_wrong_arm_label_and_unknown_hosted_job_are_rejected(self):
        for name, label in [
            ("container-build-arm64", "ubuntu-24.04"),
            ("unqualified-arm-build", "ubuntu-24.04-arm"),
        ]:
            with self.subTest(job=name, label=label):
                assert self.audit(
                    ".github/workflows/container.yml", name, label, docker=True
                )

    def test_socketless_route_still_cannot_run_docker(self):
        errors = self.audit(
            ".github/workflows/container.yml",
            "unqualified-build",
            "xcsh-socketless",
            docker=True,
        )
        assert any(
            "Docker workload requires a Docker socket profile" in e for e in errors
        )


if __name__ == "__main__":
    unittest.main()
