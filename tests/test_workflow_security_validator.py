# mypy: ignore-errors
# pylint: disable=consider-using-with,too-many-public-methods,too-many-lines
"""Behavioral tests for exact self-hosted workflow exception enforcement."""

import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPT = (
    Path(__file__).resolve().parent.parent / "scripts/workflow_security_validator.py"
)
SPEC = importlib.util.spec_from_file_location("workflow_security_validator", SCRIPT)
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)


class WorkflowSecurityValidatorTests(unittest.TestCase):
    repository = "f5-sales-demo/terraform-provider-xcsh"
    workflow_path = ".github/workflows/acc-tests.yml"
    job_id = "real-api-tests"

    def test_xcsh_intel_signing_uses_only_its_protected_route(self):
        workflow = {
            "on": {"workflow_call": {}},
            "permissions": {"actions": "read", "contents": "read"},
        }
        job = {
            "if": validator.XCSH_INTEL_SIGNING_GUARD,
            "runs-on": validator.XCSH_INTEL_SIGNING_ROUTE,
            "environment": "release",
        }
        check = validator.allows_xcsh_intel_signing
        key = validator.XCSH_INTEL_SIGNING_JOB
        self.assertTrue(check("f5-sales-demo/xcsh", key, job, workflow))
        self.assertFalse(check("fork/xcsh", key, job, workflow))
        self.assertFalse(
            check("f5-sales-demo/xcsh", key, job | {"if": "true"}, workflow)
        )
        self.assertFalse(
            check("f5-sales-demo/xcsh", key, job | {"environment": "ci"}, workflow)
        )

    def test_xcsh_mdm_guest_routes_require_trusted_events_and_read_only_access(self):
        cases = (
            (
                validator.XCSH_ARM64_MDM_RELEASE,
                {"push": {"tags": ["v*"]}},
                validator.XCSH_ARM64_MDM_RELEASE_ROUTE,
                validator.XCSH_ARM64_MDM_RELEASE_GUARD,
                {"environment": "release"},
            ),
            (
                validator.XCSH_ARM64_MDM_RELEASE,
                {"push": {"tags": ["v*"]}},
                validator.XCSH_ARM64_MDM_LABEL,
                validator.XCSH_ARM64_MDM_RELEASE_GUARD,
                {"environment": "release"},
            ),
            (
                validator.XCSH_ARM64_MDM_QUALIFICATION,
                {"pull_request": {"branches": ["main"]}},
                validator.XCSH_ARM64_MDM_LABEL,
                validator.XCSH_ARM64_MDM_QUALIFICATION_GUARD,
                {},
            ),
        )
        for key, triggers, route, guard, extra in cases:
            with self.subTest(key=key):
                workflow = {"on": triggers, "permissions": {"contents": "read"}}
                job = {"if": guard, "runs-on": route, **extra}
                check = validator.allows_xcsh_arm64_mdm
                self.assertTrue(check("f5-sales-demo/xcsh", key, job, workflow))
                self.assertFalse(check("fork/xcsh", key, job, workflow))
                for change in (
                    {"if": "true"},
                    {"runs-on": "xcsh-imac-x64"},
                    {"permissions": {"contents": "write"}},
                    {"env": {"TOKEN": "${{ secrets.RELEASE_TOKEN }}"}},
                ):
                    self.assertFalse(
                        check("f5-sales-demo/xcsh", key, job | change, workflow)
                    )

    def test_xcsh_arm64_signing_group_requires_trusted_reusable_job(self):
        workflow = {
            "on": {"workflow_call": {}},
            "permissions": {"actions": "read", "contents": "read"},
        }
        job = {
            "runs-on": validator.XCSH_ARM64_SIGNING_ROUTE,
            "environment": "release",
            "if": validator.XCSH_ARM64_SIGNING_GUARD,
        }
        path = validator.XCSH_ARM64_SIGNING_WORKFLOW
        check = validator.allows_xcsh_arm64_signing
        self.assertTrue(check("f5-sales-demo/xcsh", path, "sign-arm64", job, workflow))
        self.assertFalse(check("fork/xcsh", path, "sign-arm64", job, workflow))
        self.assertFalse(check("f5-sales-demo/xcsh", path, "sign-other", job, workflow))
        for key, value in (
            ("runs-on", {"group": "Default", "labels": "xcsh-imac-release-arm64"}),
            ("environment", "ordinary-ci"),
            ("if", "github.event_name == 'pull_request_target'"),
            ("permissions", {"contents": "write"}),
        ):
            with self.subTest(field=key):
                self.assertFalse(
                    check(
                        "f5-sales-demo/xcsh",
                        path,
                        "sign-arm64",
                        job | {key: value},
                        workflow,
                    )
                )
        workflow["on"] = {"workflow_call": {}, "pull_request": {}}
        self.assertFalse(check("f5-sales-demo/xcsh", path, "sign-arm64", job, workflow))

    def test_xcsh_action_imac_requires_exact_read_only_trust(self):
        repository = "f5-sales-demo/xcsh-action"
        path = ".github/workflows/macos-imac-ci.yml"
        guard = (
            "github.repository == 'f5-sales-demo/xcsh-action' && "
            "((github.ref == 'refs/heads/main' && "
            "github.workflow_ref == 'f5-sales-demo/xcsh-action/.github/workflows/ci.yml@refs/heads/main' && "
            "(github.event_name == 'push' || github.event_name == 'workflow_dispatch')) || "
            "(github.event_name == 'pull_request' && "
            "github.event.pull_request.head.repo.full_name == github.repository && "
            "startsWith(github.workflow_ref, 'f5-sales-demo/xcsh-action/.github/workflows/ci.yml@refs/pull/')))"
        )
        workflow = {"on": {"workflow_call": {}}, "permissions": {"contents": "read"}}
        approve = validator.allows_xcsh_read_only_mac
        for job_id, arch in (
            ("test-arm64", "ARM64"),
            ("validate-arm64", "ARM64"),
            ("validate-x64", "X64"),
        ):
            with self.subTest(job=job_id):
                route = {"group": "xcsh-action-imac", "labels": ["xcsh-action", arch]}
                job = {"runs-on": route, "if": guard}
                self.assertTrue(approve(repository, path, job_id, job, workflow))
                self.assertFalse(
                    approve("fork/xcsh-action", path, job_id, job, workflow)
                )
                self.assertFalse(approve(repository, path, "other", job, workflow))
                self.assertFalse(
                    approve(
                        repository, ".github/workflows/other.yml", job_id, job, workflow
                    )
                )
                self.assertFalse(
                    approve(
                        repository,
                        path,
                        job_id,
                        job,
                        workflow | {"on": {"workflow_dispatch": {}}},
                    )
                )
                self.assertFalse(
                    approve(
                        repository,
                        path,
                        job_id,
                        job,
                        workflow | {"env": {"TOKEN": "${{ secrets.RELEASE_TOKEN }}"}},
                    )
                )
                for unsafe in (
                    {
                        "if": guard.replace(
                            "github.event.pull_request.head.repo.full_name == github.repository && ",
                            "",
                        )
                    },
                    {"if": guard.replace("/ci.yml@", "/other.yml@")},
                    {"permissions": {"contents": "write"}},
                    {"environment": "release"},
                    {"steps": [{"env": {"TOKEN": "${{ secrets.RELEASE_TOKEN }}"}}]},
                    {"runs-on": route | {"labels": ["xcsh-action"]}},
                ):
                    self.assertFalse(
                        approve(repository, path, job_id, job | unsafe, workflow)
                    )

    def test_xcsh_restricted_mac_routes_deny_forks_write_tokens_and_secrets(self):
        for path, job_name, route, trigger, guard, permissions in (
            (
                validator.XCSH_ARM64_VERIFY_WORKFLOW,
                "verify",
                validator.XCSH_ARM64_SIGNING_ROUTE,
                "workflow_call",
                validator.XCSH_ARM64_VERIFY_GUARD,
                {"actions": "read", "contents": "read"},
            ),
            (
                validator.XCSH_X64_CI_WORKFLOW,
                "run",
                validator.XCSH_X64_ROUTE,
                "workflow_call",
                validator.XCSH_X64_CI_GUARD,
                {"contents": "read"},
            ),
        ):
            with self.subTest(workflow=path):
                workflow = {"on": {trigger: {}}, "permissions": permissions}
                job = {"runs-on": route, "if": guard}
                check = validator.allows_xcsh_read_only_mac
                self.assertTrue(
                    check("f5-sales-demo/xcsh", path, job_name, job, workflow)
                )
                self.assertFalse(check("fork/xcsh", path, job_name, job, workflow))
                self.assertFalse(
                    check(
                        "f5-sales-demo/xcsh",
                        path,
                        job_name,
                        job | {"permissions": {"contents": "write"}},
                        workflow,
                    )
                )
                self.assertFalse(
                    check(
                        "f5-sales-demo/xcsh",
                        path,
                        job_name,
                        job | {"environment": "release"},
                        workflow,
                    )
                )
                self.assertFalse(
                    check(
                        "f5-sales-demo/xcsh",
                        path,
                        job_name,
                        job
                        | {
                            "steps": [
                                {"env": {"TOKEN": "${{ secrets.RELEASE_TOKEN }}"}}
                            ]
                        },
                        workflow,
                    )
                )

    def test_xcsh_trusted_image_guard_requires_same_repository_pull_requests(self):
        workflow = {"on": {"workflow_call": {}}, "permissions": {"contents": "read"}}
        guard = validator.XCSH_X64_TRUSTED_IMAGE_GUARD
        job = {"runs-on": validator.XCSH_X64_ROUTE, "if": guard}
        args = ("f5-sales-demo/xcsh", validator.XCSH_X64_CI_WORKFLOW, "run")
        self.assertTrue(validator.allows_xcsh_read_only_mac(*args, job, workflow))
        weaker = guard.replace(
            " && github.event.pull_request.head.repo.full_name == github.repository",
            "",
        )
        self.assertNotEqual(guard, weaker)
        self.assertFalse(
            validator.allows_xcsh_read_only_mac(*args, job | {"if": weaker}, workflow)
        )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.policy_path = self.root / "policy.json"
        self.governance_path = self.root / "governance.json"
        self.workflow = {
            "name": "Acceptance",
            "on": {
                "pull_request": {"branches": ["main"]},
                "workflow_dispatch": {},
            },
            "permissions": {},
            "jobs": {
                self.job_id: {
                    "runs-on": [
                        "self-hosted",
                        "Linux",
                        "X64",
                        "terraform-provider-xcsh",
                        "ubuntu-24.04",
                    ],
                    "environment": "acceptance-tests",
                    "if": "github.event_name != 'pull_request'",
                    "permissions": {"contents": "read"},
                    "steps": [
                        {
                            "uses": "actions/checkout@immutable",
                            "with": {"persist-credentials": False},
                        },
                        {
                            "env": {"TOKEN": "${{ secrets.XCSH_API_TOKEN }}"},
                            "run": 'test -n "$TOKEN"',
                        },
                    ],
                }
            },
        }
        self.spec = {
            "runs_on": [
                "self-hosted",
                "Linux",
                "X64",
                "terraform-provider-xcsh",
                "ubuntu-24.04",
            ],
            "environment": "acceptance-tests",
            "permissions": {"contents": "read"},
            "allowed_secrets": ["XCSH_API_TOKEN"],
            "triggers": copy.deepcopy(self.workflow["on"]),
            "if": "github.event_name != 'pull_request'",
        }
        self.policy = {
            "schema_version": 5,
            "docker": {
                "host_socket": "/run/f5-actions-runner/container-build/docker.sock",
                "runner_socket": "/run/docker.sock",
                "data_root": "/data/actions-runners/container-build-docker",
                "cache_max": "20g",
                "cgroup_parent": "f5-actions-container-build.slice",
                "minimum_version": "29.2.1",
                "target_version": "29.7.2",
            },
            "dispatcher": copy.deepcopy(validator.DISPATCHER_POLICY),
            "defaults": {"profile": "ubuntu-24.04"},
            "profiles": {"ubuntu-24.04": {}, "container-build": {}},
            "arc_attestations": {},
            "restricted_routes": {},
            "hosted_exceptions": {},
            "repositories": {
                self.repository: {
                    "runner": {"profiles": ["ubuntu-24.04", "container-build"]},
                    self.workflow_path: {self.job_id: self.spec},
                }
            },
        }
        self.findings = [self.finding()]
        self.governance = {
            "repo_classes": {"repos": {"terraform-provider-xcsh": "developer"}}
        }

    def test_canonical_policy_accepts_classification_only_runner_repository(self):
        root = SCRIPT.parent.parent
        policy = root / ".github/config/self-hosted-runner-policy.json"
        governance = root / ".claude/governance.json"
        validator.load_policy(policy, governance, "f5-sales-demo/order-of-operations")

        raw = json.loads(policy.read_text(encoding="utf-8"))
        raw["repositories"]["f5-sales-demo/self-hosted-runner"] = {}
        self.policy_path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaisesRegex(validator.PolicyError, "repository mismatch"):
            validator.load_policy(self.policy_path, governance, self.repository)

    def test_classification_only_runner_repository_requires_exact_delegation(self):
        governance = self.governance["repo_classes"]
        governance["repos"]["self-hosted-runner"] = "developer"
        governance["classes"] = {
            "developer": {"authority": "delegate", "delegate_to": "claude-code|codex"}
        }
        self.governance_path.write_text(json.dumps(self.governance), encoding="utf-8")
        self.assertEqual(
            validator.governed_repositories(self.governance_path), {self.repository}
        )

        governance["repos"]["self-hosted-runner"] = "content"
        self.governance_path.write_text(json.dumps(self.governance), encoding="utf-8")
        with self.assertRaisesRegex(validator.PolicyError, "developer delegation"):
            validator.governed_repositories(self.governance_path)

        del governance["repos"]["self-hosted-runner"]
        governance["repos"]["self-hosted-runner-extra"] = "developer"
        self.policy_path.write_text(json.dumps(self.policy), encoding="utf-8")
        self.governance_path.write_text(json.dumps(self.governance), encoding="utf-8")
        with self.assertRaisesRegex(validator.PolicyError, "repository mismatch"):
            validator.load_policy(
                self.policy_path, self.governance_path, self.repository
            )

    def test_all_arc_cohorts_are_excluded_from_dispatcher_contract(self):
        self.assertEqual(validator.DISPATCHER_POLICY["repositories"], [])
        self.assertEqual(len(validator.MANAGED_ARC_COHORT), 39)
        self.assertIn("f5-sales-demo/order-of-operations", validator.MANAGED_ARC_COHORT)
        self.assertIn("f5-sales-demo/blindfold-contract", validator.MANAGED_ARC_COHORT)
        self.assertIn("f5-sales-demo/docs-control", validator.MANAGED_ARC_COHORT)
        self.assertIn("f5-sales-demo/statistics", validator.MANAGED_ARC_COHORT)
        self.assertIn("f5-sales-demo/prompt-charity", validator.MANAGED_ARC_COHORT)
        self.assertIn("f5-sales-demo/ansible", validator.MANAGED_ARC_COHORT)
        self.assertNotIn(
            "f5-sales-demo/api-specs-enriched", validator.MANAGED_ARC_COHORT
        )
        self.assertNotIn(
            "f5-sales-demo/terraform-provider-xcsh", validator.MANAGED_ARC_COHORT
        )

        fixture_path = (
            Path(__file__).resolve().parent / "fixtures/workflow-security/policy.json"
        )
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.assertEqual(validator.DISPATCHER_POLICY, fixture["dispatcher"])

    def tearDown(self):
        self.temp.cleanup()

    def finding(
        self,
        ident="self-hosted-runner",
        route=None,
        locations=None,
        severity="Medium",
        path=None,
    ):
        if route is None:
            route = [{"Key": "jobs"}, {"Key": self.job_id}, {"Key": "runs-on"}]
        location = {
            "symbolic": {
                "key": {"Local": {"verbatim_path": path or self.workflow_path}},
                "route": {"route": route},
            }
        }
        return {
            "ident": ident,
            "locations": locations if locations is not None else [location],
            "determinations": {"severity": severity},
            "ignored": False,
        }

    def write_fixture(self, workflow=None, policy=None, governance=None):
        path = self.root / self.workflow_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(workflow or self.workflow, sort_keys=False), encoding="utf-8"
        )
        self.policy_path.write_text(json.dumps(policy or self.policy), encoding="utf-8")
        self.governance_path.write_text(
            json.dumps(governance or self.governance), encoding="utf-8"
        )

    @staticmethod
    def xcsh_arc_runner():
        return {
            "arc_scale_sets": {
                "socketless": {
                    "label": "xcsh-socketless",
                    "profile": "ubuntu-24.04",
                },
                "container-build": {
                    "label": "xcsh-container-build",
                    "profile": "container-build",
                },
                "compute": {
                    "label": "xcsh-compute",
                    "profile": "ubuntu-24.04",
                },
            }
        }

    @classmethod
    def xcsh_candidate_contract(cls):
        repository = "f5-sales-demo/xcsh"
        digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + "a" * 64
        runner = cls.xcsh_arc_runner()
        runner["arc_scale_sets"].update(validator.XCSH_CANDIDATE_SCALE_SETS)
        attestations = {
            "xcsh-compute-16-vcpu-candidate": {
                "label": "xcsh-compute-16-vcpu-candidate",
                "runner_profile": "compute-16-vcpu-candidate",
                "image": digest,
                "vm_size": "Standard_D16ads_v5",
                "cpu_limit": 15,
                "memory_limit_bytes": 56 * 1024**3,
                "docker_socket": False,
                "repositories": [repository],
            },
            "xcsh-compute-f32-candidate": {
                "label": "xcsh-compute-f32-candidate",
                "runner_profile": "compute-f32-candidate",
                "image": digest,
                "vm_size": "Standard_F32s_v2",
                "cpu_limit": 15,
                "memory_limit_bytes": 30 * 1024**3,
                "docker_socket": False,
                "repositories": [repository],
            },
        }
        restricted = {
            label: [
                {
                    "repository": grant_repository,
                    "workflow": workflow,
                    "job": job,
                }
                for grant_repository, workflow, job in sorted(grants)
            ]
            for label, grants in validator.XCSH_CANDIDATE_RESTRICTED_GRANTS.items()
        }
        return runner, attestations, restricted

    @staticmethod
    def managed_arc_runner():
        return {
            "arc_scale_sets": {
                "socketless": {
                    "label": "managed-socketless",
                    "profile": "ubuntu-24.04",
                },
                "container-build": {
                    "label": "managed-container-build",
                    "profile": "container-build",
                },
            }
        }

    @staticmethod
    def provider_arc_contract():
        repository = "f5-sales-demo/terraform-provider-xcsh"
        digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + "a" * 64
        runner = {
            "arc_scale_sets": {
                "socketless": {
                    "label": "managed-socketless",
                    "attestation": "terraform-provider-xcsh-d8",
                },
                "container-build": {
                    "label": "managed-container-build",
                    "profile": "container-build",
                },
                "compute": {
                    "label": "terraform-provider-xcsh-compute",
                    "attestation": "terraform-provider-xcsh-d16",
                },
            }
        }
        attestations = {
            "terraform-provider-xcsh-d8": {
                "label": "managed-socketless",
                "runner_profile": "socketless",
                "image": digest,
                "vm_size": "Standard_D8ads_v5",
                "cpu_limit": 7,
                "memory_limit_bytes": 28 * 1024**3,
                "docker_socket": False,
                "repositories": [repository],
            },
            "terraform-provider-xcsh-d16": {
                "label": "terraform-provider-xcsh-compute",
                "runner_profile": "compute",
                "image": digest,
                "vm_size": "Standard_D16ads_v5",
                "cpu_limit": 15,
                "memory_limit_bytes": 56 * 1024**3,
                "docker_socket": False,
                "repositories": [repository],
            },
        }
        restricted = {
            "terraform-provider-xcsh-compute": [
                {
                    "repository": repository,
                    "workflow": ".github/workflows/workload-benchmark.yml",
                    "job": "benchmark-d16",
                }
            ]
        }
        return runner, attestations, restricted

    def test_restricted_compute_inventory_is_job_and_expression_exact(self):
        repository = "f5-sales-demo/terraform-provider-xcsh"
        workflow_path = ".github/workflows/workload-benchmark.yml"
        runner, attestations, restricted = self.provider_arc_contract()
        workflow = {
            "name": "Benchmark",
            "on": {"pull_request": {"types": ["labeled"]}},
            "permissions": {},
            "jobs": {
                "benchmark-d16": {
                    "if": validator.BENCHMARK_TRUST_GUARD,
                    "runs-on": "terraform-provider-xcsh-compute",
                    "steps": [{"run": True}],
                }
            },
        }
        path = self.root / workflow_path
        path.parent.mkdir(parents=True, exist_ok=True)
        policy = copy.deepcopy(self.policy)
        policy["arc_attestations"] = attestations
        policy["restricted_routes"] = restricted
        policy["repositories"] = {repository: {"runner": runner}}
        governance = {
            "repo_classes": {"repos": {"terraform-provider-xcsh": "developer"}}
        }

        def validate_current():
            path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
            self.policy_path.write_text(json.dumps(policy), encoding="utf-8")
            self.governance_path.write_text(json.dumps(governance), encoding="utf-8")
            return validator.validate(
                [], self.root, repository, self.policy_path, self.governance_path
            )

        self.assertEqual(
            [(workflow_path, "benchmark-d16", ["jobs", "benchmark-d16", "runs-on"])],
            validate_current(),
        )
        workflow["jobs"]["benchmark-d16"]["if"] = "github.event_name == 'push'"
        with self.assertRaisesRegex(validator.PolicyError, "benchmark guard"):
            validate_current()
        workflow["jobs"]["benchmark-d16"]["if"] = validator.BENCHMARK_TRUST_GUARD
        workflow["jobs"]["benchmark-d16"].pop("if")
        with self.assertRaisesRegex(validator.PolicyError, "benchmark guard"):
            validate_current()
        workflow["jobs"]["benchmark-d16"]["runs-on"] = (
            validator.TRUSTED_COMPUTE_ROUTE_EXPRESSIONS[
                "terraform-provider-xcsh-compute"
            ]
        )
        self.assertEqual(1, len(validate_current()))
        for dynamic in ("${{ matrix.runner }}", "${{ github.event.inputs.runner }}"):
            workflow["jobs"]["benchmark-d16"]["runs-on"] = dynamic
            with (
                self.subTest(dynamic=dynamic),
                self.assertRaises(validator.PolicyError),
            ):
                validate_current()

    def test_managed_job_uses_baked_tools(self):
        root = Path(__file__).resolve().parents[1]
        workflow = yaml.safe_load(
            (root / "workflows/workflow-security-audit.yml").read_text()
        )
        script = next(
            step["run"]
            for step in workflow["jobs"]["audit"]["steps"]
            if step["name"] == "Reject every workflow security finding"
        )
        self.assertNotIn("uvx", script)
        self.assertNotIn("uv run", script)
        self.assertIn("zizmor --version", script)
        self.assertIn("1.29.0", script)
        self.assertIn('cache="${RUNNER_TOOL_CACHE:', script)
        self.assertIn('/Python/$PYTHON_VERSION"', script)
        self.assertIn('test -f "$cache/$arch.complete"', script)
        self.assertIn('"$python" scripts/workflow_security_validator.py', script)
        self.assertIn('"$python" scripts/audit-runner-workflows.py', script)
        self.assertIn("6.0.5", script)
        self.assertIn("--no-config --no-ignores --persona=auditor", script)
        hosted = workflow["jobs"]["workflow-security-audit"]
        self.assertEqual(hosted["runs-on"], "ubuntu-latest")
        self.assertIn(
            "uvx", next(step["run"] for step in hosted["steps"] if "run" in step)
        )

    def test_provider_shell_route_uses_exact_context(self):
        repository = "f5-sales-demo/terraform-provider-xcsh"
        expression = "${{ github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name != github.repository && 'ubuntu-latest' || 'managed-socketless' }}"
        self.assertEqual(
            validator.scoped_route_label(
                repository,
                ".github/workflows/ci.yml",
                "validate-shell-scripts",
                expression,
            ),
            "managed-socketless",
        )
        for context in (
            (repository, ".github/workflows/other.yml", "validate-shell-scripts"),
            (repository, ".github/workflows/ci.yml", "other"),
            (
                "f5-sales-demo/other",
                ".github/workflows/ci.yml",
                "validate-shell-scripts",
            ),
        ):
            self.assertEqual(
                validator.scoped_route_label(*context, expression), expression
            )
        altered = expression.replace("!=", "==")
        self.assertEqual(
            validator.scoped_route_label(
                repository,
                ".github/workflows/ci.yml",
                "validate-shell-scripts",
                altered,
            ),
            altered,
        )

    def test_arc_attestation_schema_rejects_incomplete_and_cross_repo_claims(self):
        runner, attestations, restricted = self.provider_arc_contract()
        validator.validate_arc_contract(attestations, restricted)
        malformed = copy.deepcopy(attestations)
        del malformed["terraform-provider-xcsh-d16"]["memory_limit_bytes"]
        with self.assertRaises(validator.PolicyError):
            validator.validate_arc_contract(malformed, restricted)
        cross_repo = copy.deepcopy(attestations)
        cross_repo["terraform-provider-xcsh-d16"]["repositories"] = [
            "f5-sales-demo/xcsh"
        ]
        with self.assertRaises(validator.PolicyError):
            validator.repository_runner_routes(
                {"runner": runner},
                self.policy["profiles"],
                "ubuntu-24.04",
                "f5-sales-demo/terraform-provider-xcsh",
                cross_repo,
                restricted,
            )

    def test_xcsh_candidate_contract_is_exact_and_temporary(self):
        runner, attestations, restricted = self.xcsh_candidate_contract()
        routes = validator.repository_runner_routes(
            {"runner": runner},
            self.policy["profiles"],
            "ubuntu-24.04",
            "f5-sales-demo/xcsh",
            attestations,
            restricted,
        )
        self.assertEqual(
            "ubuntu-24.04",
            validator.resolve_route("xcsh-compute-16-vcpu-candidate", routes),
        )
        self.assertEqual(
            "ubuntu-24.04",
            validator.resolve_route("xcsh-compute-f32-candidate", routes),
        )
        drifted = copy.deepcopy(runner)
        drifted["arc_scale_sets"]["extra-candidate"] = {
            "label": "xcsh-extra-candidate",
            "profile": "ubuntu-24.04",
        }
        with self.assertRaisesRegex(validator.PolicyError, "contract is invalid"):
            validator.repository_runner_routes(
                {"runner": drifted},
                self.policy["profiles"],
                "ubuntu-24.04",
                "f5-sales-demo/xcsh",
                attestations,
                restricted,
            )

    def test_xcsh_candidate_routes_accept_only_exact_manual_dispatch(self):
        repository = "f5-sales-demo/xcsh"
        workflow_path = ".github/workflows/compute-benchmark.yml"
        runner, attestations, restricted = self.xcsh_candidate_contract()
        workflow = {
            "name": "Manual compute qualification",
            "on": {"workflow_dispatch": {"inputs": {}}},
            "permissions": {},
            "jobs": {
                job_id: {
                    "runs-on": validator.XCSH_MANUAL_COMPUTE_ROUTE_EXPRESSION,
                    "steps": [{"run": True}],
                }
                for job_id in validator.XCSH_MANUAL_COMPUTE_ROUTE_LABELS
            },
        }
        path = self.root / workflow_path
        path.parent.mkdir(parents=True, exist_ok=True)
        policy = copy.deepcopy(self.policy)
        policy["arc_attestations"] = attestations
        policy["restricted_routes"] = restricted
        policy["repositories"] = {repository: {"runner": runner}}
        governance = {"repo_classes": {"repos": {"xcsh": "developer"}}}

        def validate_current():
            path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
            self.policy_path.write_text(json.dumps(policy), encoding="utf-8")
            self.governance_path.write_text(json.dumps(governance), encoding="utf-8")
            return validator.validate(
                [], self.root, repository, self.policy_path, self.governance_path
            )

        self.assertEqual(5, len(validate_current()))
        workflow["jobs"]["workload"]["runs-on"] = "${{ needs.route.outputs.label }}"
        with self.assertRaisesRegex(validator.PolicyError, "exact manual route"):
            validate_current()
        workflow["jobs"]["workload"]["runs-on"] = (
            validator.XCSH_MANUAL_COMPUTE_ROUTE_EXPRESSION
        )
        workflow["on"] = {"pull_request": {}}
        with self.assertRaisesRegex(validator.PolicyError, "workflow_dispatch"):
            validate_current()

        workflow["on"] = {"workflow_dispatch": {"inputs": {}}}
        policy["restricted_routes"]["xcsh-compute-f32-candidate"].append(
            {
                "repository": repository,
                "workflow": workflow_path,
                "job": "dag-control",
            }
        )
        with self.assertRaisesRegex(validator.PolicyError, "candidate grants"):
            validate_current()

    def test_managed_arc_labels_are_exact_and_cohort_bound(self):
        routes = validator.repository_runner_routes(
            {"runner": self.managed_arc_runner()},
            self.policy["profiles"],
            "ubuntu-24.04",
            "f5-sales-demo/administration",
        )
        self.assertEqual(
            "ubuntu-24.04", validator.resolve_route("managed-socketless", routes)
        )
        self.assertEqual(
            "container-build",
            validator.resolve_route("managed-container-build", routes),
        )
        for repository, runner in (
            ("f5-sales-demo/fixture", self.managed_arc_runner()),
            (
                "f5-sales-demo/administration",
                {
                    "arc_scale_sets": {
                        "socketless": {
                            "label": "managed-container-build",
                            "profile": "ubuntu-24.04",
                        },
                        "container-build": {
                            "label": "managed-socketless",
                            "profile": "container-build",
                        },
                    }
                },
            ),
        ):
            with (
                self.subTest(repository=repository),
                self.assertRaises(validator.PolicyError),
            ):
                validator.repository_runner_routes(
                    {"runner": runner},
                    self.policy["profiles"],
                    "ubuntu-24.04",
                    repository,
                )

    def test_arc_route_model_accepts_only_exact_scalar_labels(self):
        routes = validator.repository_runner_routes(
            {"runner": self.xcsh_arc_runner()},
            self.policy["profiles"],
            "ubuntu-24.04",
            "f5-sales-demo/xcsh",
        )
        self.assertEqual("arc", routes["kind"])
        self.assertEqual(
            "ubuntu-24.04", validator.resolve_route("xcsh-socketless", routes)
        )
        self.assertEqual(
            "container-build",
            validator.resolve_route("xcsh-container-build", routes),
        )
        self.assertIsNone(validator.resolve_route("xcsh-unknown", routes))
        self.assertIsNone(
            validator.resolve_route(
                ["self-hosted", "Linux", "X64", "xcsh", "ubuntu-24.04"],
                routes,
            )
        )

    def test_arc_route_model_rejects_malformed_and_duplicate_labels(self):
        base = self.xcsh_arc_runner()
        mutations = []

        combined = copy.deepcopy(base)
        combined["profiles"] = ["ubuntu-24.04", "container-build"]
        mutations.append(combined)

        duplicate = copy.deepcopy(base)
        duplicate["arc_scale_sets"]["container-build"]["label"] = "xcsh-socketless"
        mutations.append(duplicate)

        unknown = copy.deepcopy(base)
        unknown["arc_scale_sets"]["socketless"]["profile"] = "missing"
        mutations.append(unknown)

        malformed = copy.deepcopy(base)
        malformed["arc_scale_sets"]["socketless"]["extra"] = True
        mutations.append(malformed)

        for runner in mutations:
            with self.subTest(runner=runner), self.assertRaises(validator.PolicyError):
                validator.repository_runner_routes(
                    {"runner": runner},
                    self.policy["profiles"],
                    "ubuntu-24.04",
                    "f5-sales-demo/xcsh",
                )

    def test_arc_reusable_call_requires_exact_approved_label_pair(self):
        repository = "f5-sales-demo/xcsh"
        workflow = {
            "name": "Reusable",
            "on": {"workflow_dispatch": {}},
            "permissions": {},
            "jobs": {
                "lint": {
                    "uses": (
                        "f5-sales-demo/docs-control/.github/workflows/"
                        "super-linter.yml@" + "a" * 40
                    ),
                    "with": {
                        "socketless_runner_label": "xcsh-socketless",
                        "container_build_runner_label": "xcsh-container-build",
                    },
                }
            },
        }
        policy = copy.deepcopy(self.policy)
        policy["repositories"] = {repository: {"runner": self.xcsh_arc_runner()}}
        governance = {"repo_classes": {"repos": {"xcsh": "developer"}}}
        self.write_fixture(workflow, policy, governance)
        self.assertEqual(
            validator.validate(
                [], self.root, repository, self.policy_path, self.governance_path
            ),
            [],
        )

        mutations = (
            {"socketless_runner_label": "xcsh-socketless"},
            {
                "socketless_runner_label": "xcsh-container-build",
                "container_build_runner_label": "xcsh-socketless",
            },
            {
                "socketless_runner_label": "xcsh-unknown",
                "container_build_runner_label": "xcsh-container-build",
            },
            {
                "socketless_runner_label": "${{ matrix.runner }}",
                "container_build_runner_label": "xcsh-container-build",
            },
        )
        for inputs in mutations:
            workflow["jobs"]["lint"]["with"] = inputs
            self.write_fixture(workflow, policy, governance)
            with self.subTest(inputs=inputs), self.assertRaises(validator.PolicyError):
                validator.validate(
                    [], self.root, repository, self.policy_path, self.governance_path
                )

        workflow["jobs"]["lint"].pop("with")
        self.write_fixture(workflow, policy, governance)
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                [], self.root, repository, self.policy_path, self.governance_path
            )

    def test_canonical_conditional_arc_pair_resolves_by_repository(self):
        socketless = (
            "${{ github.repository == 'f5-sales-demo/xcsh' && "
            "'xcsh-socketless' || 'managed-socketless' }}"
        )
        container_build = (
            "${{ github.repository == 'f5-sales-demo/xcsh' && "
            "'xcsh-container-build' || 'managed-container-build' }}"
        )
        workflow = {
            "name": "Reusable",
            "on": {"workflow_dispatch": {}},
            "permissions": {},
            "jobs": {
                "lint": {
                    "uses": (
                        "f5-sales-demo/docs-control/.github/workflows/"
                        "super-linter.yml@" + "a" * 40
                    ),
                    "with": {
                        "socketless_runner_label": socketless,
                        "container_build_runner_label": container_build,
                    },
                }
            },
        }
        xcsh_routes = validator.repository_runner_routes(
            {"runner": self.xcsh_arc_runner()},
            self.policy["profiles"],
            "ubuntu-24.04",
            "f5-sales-demo/xcsh",
        )
        self.assertEqual(
            "ubuntu-24.04",
            validator.resolve_route(socketless, xcsh_routes, "f5-sales-demo/xcsh"),
        )
        cases = (
            ("f5-sales-demo/xcsh", self.xcsh_arc_runner()),
            ("f5-sales-demo/administration", self.managed_arc_runner()),
        )
        for repository, runner in cases:
            policy = copy.deepcopy(self.policy)
            policy["repositories"] = {repository: {"runner": runner}}
            governance = {
                "repo_classes": {"repos": {repository.split("/", 1)[1]: "developer"}}
            }
            self.write_fixture(workflow, policy, governance)
            with self.subTest(repository=repository):
                self.assertEqual(
                    validator.validate(
                        [],
                        self.root,
                        repository,
                        self.policy_path,
                        self.governance_path,
                    ),
                    [],
                )

        workflow["jobs"]["lint"]["with"]["socketless_runner_label"] = (
            socketless.replace("xcsh-socketless", "xcsh-compute")
        )
        policy = copy.deepcopy(self.policy)
        policy["repositories"] = {
            "f5-sales-demo/xcsh": {"runner": self.xcsh_arc_runner()}
        }
        self.write_fixture(
            workflow,
            policy,
            {"repo_classes": {"repos": {"xcsh": "developer"}}},
        )
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                [],
                self.root,
                "f5-sales-demo/xcsh",
                self.policy_path,
                self.governance_path,
            )

    def test_legacy_reusable_call_without_overrides_is_unchanged(self):
        workflow = {
            "name": "Reusable",
            "on": {"workflow_dispatch": {}},
            "permissions": {},
            "jobs": {
                "pages": {
                    "uses": (
                        "f5-sales-demo/docs-control/.github/workflows/"
                        "github-pages-deploy.yml@" + "a" * 40
                    ),
                    "with": {"content-ref": "a" * 40},
                }
            },
        }
        policy = copy.deepcopy(self.policy)
        policy["repositories"][self.repository] = {
            "runner": {"profiles": ["ubuntu-24.04", "container-build"]}
        }
        self.write_fixture(workflow, policy, self.governance)
        self.assertEqual(
            validator.validate(
                [],
                self.root,
                self.repository,
                self.policy_path,
                self.governance_path,
            ),
            [],
        )
        workflow["jobs"]["pages"]["with"].update(
            {
                "socketless_runner_label": "xcsh-socketless",
                "container_build_runner_label": "xcsh-container-build",
            }
        )
        self.write_fixture(workflow, policy, self.governance)
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                [],
                self.root,
                self.repository,
                self.policy_path,
                self.governance_path,
            )

    def test_arc_inventory_accepts_socketless_and_rejects_retired_routes(self):
        repository = "f5-sales-demo/xcsh"
        workflow = {
            "name": "ARC",
            "on": {"push": {"branches": ["main"]}},
            "permissions": {},
            "jobs": {
                self.job_id: {
                    "runs-on": "xcsh-socketless",
                    "steps": [{"run": "true"}],
                }
            },
        }
        path = self.root / self.workflow_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        routes = validator.repository_runner_routes(
            {"runner": self.xcsh_arc_runner()},
            self.policy["profiles"],
            "ubuntu-24.04",
            repository,
        )
        spec = {
            "runs_on": "xcsh-socketless",
            "environment": None,
            "permissions": {},
            "allowed_secrets": [],
            "triggers": {"push": {"branches": ["main"]}},
            "if": None,
        }
        policy = {(self.workflow_path, self.job_id): spec}
        self.assertEqual(
            {(self.workflow_path, self.job_id)},
            validator.inventory(self.root, repository, policy, "ubuntu-24.04", routes),
        )

        for label in ("xcsh-compute", "xcsh-container-build"):
            workflow["jobs"][self.job_id]["runs-on"] = label
            spec["runs_on"] = label
            path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
            with self.subTest(approved_label=label):
                self.assertEqual(
                    {(self.workflow_path, self.job_id)},
                    validator.inventory(
                        self.root, repository, policy, "ubuntu-24.04", routes
                    ),
                )

        for rejected in (
            "xcsh-unknown",
            ["self-hosted", "Linux", "X64", "xcsh", "ubuntu-24.04"],
            ["self-hosted", "Linux", "X64", "xcsh", "container-build"],
        ):
            workflow["jobs"][self.job_id]["runs-on"] = rejected
            path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
            with self.subTest(route=rejected), self.assertRaises(validator.PolicyError):
                validator.inventory(
                    self.root, repository, policy, "ubuntu-24.04", routes
                )

    def _assert_arc_route_contract_authorizes_ordinary_job_without_exception(self):
        repository = "f5-sales-demo/xcsh"
        workflow = {
            "name": "ARC",
            "on": {"push": {"branches": ["main"]}},
            "permissions": {},
            "jobs": {
                "ordinary": {
                    "runs-on": "xcsh-socketless",
                    "steps": [{"run": "true"}],
                }
            },
        }
        policy = copy.deepcopy(self.policy)
        policy["repositories"] = {repository: {"runner": self.xcsh_arc_runner()}}
        governance = {"repo_classes": {"repos": {"xcsh": "developer"}}}
        self.write_fixture(workflow, policy, governance)

        self.assertEqual(
            validator.validate(
                [],
                self.root,
                repository,
                self.policy_path,
                self.governance_path,
            ),
            [(self.workflow_path, "ordinary", ["jobs", "ordinary", "runs-on"])],
        )

    def validate(self, findings=None, repository=None, policy_path=None):
        self.write_fixture()
        return validator.validate(
            self.findings if findings is None else findings,
            self.root,
            repository or self.repository,
            policy_path or self.policy_path,
            self.governance_path,
        )

    def assert_rejected(
        self, workflow=None, policy=None, findings=None, repository=None
    ):
        self.write_fixture(workflow, policy)
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                self.findings if findings is None else findings,
                self.root,
                repository or self.repository,
                self.policy_path,
                self.governance_path,
            )

    def test_arc_routes_are_internally_validated_without_zizmor_findings(self):
        self._assert_arc_route_contract_authorizes_ordinary_job_without_exception()
        repository = "f5-sales-demo/xcsh"
        workflow = copy.deepcopy(self.workflow)
        workflow["jobs"][self.job_id]["runs-on"] = "xcsh-socketless"
        spec = copy.deepcopy(self.spec)
        spec["runs_on"] = "xcsh-socketless"
        policy = copy.deepcopy(self.policy)
        policy["repositories"] = {
            repository: {
                "runner": self.xcsh_arc_runner(),
                self.workflow_path: {self.job_id: spec},
            }
        }
        governance = {"repo_classes": {"repos": {"xcsh": "developer"}}}
        self.write_fixture(workflow, policy, governance)

        self.assertEqual(
            validator.validate(
                [],
                self.root,
                repository,
                self.policy_path,
                self.governance_path,
            ),
            [(self.workflow_path, self.job_id, ["jobs", self.job_id, "runs-on"])],
        )

        workflow["jobs"][self.job_id]["runs-on"] = "xcsh-unknown"
        self.write_fixture(workflow, policy, governance)
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                [],
                self.root,
                repository,
                self.policy_path,
                self.governance_path,
            )

        workflow["jobs"][self.job_id]["runs-on"] = "xcsh-socketless"
        self.write_fixture(workflow, policy, governance)
        with self.assertRaisesRegex(
            validator.PolicyError, "unexpected Zizmor finding"
        ) as rejection:
            validator.validate(
                [self.finding()],
                self.root,
                repository,
                self.policy_path,
                self.governance_path,
            )
        self.assertIn("self-hosted-runner", str(rejection.exception))
        self.assertIn(self.workflow_path, str(rejection.exception))

    def test_audit_diagnostics_include_only_escaped_rule_and_location(self):
        finding = self.finding(path="workflow\n::error::literal.yml")
        finding["locations"][0]["concrete"] = {
            "location": {"start_point": {"row": 9}},
            "feature": "DO_NOT_LOG_SOURCE",
        }
        details = validator.unexpected_finding_details([finding])
        self.assertNotIn("\n", details)
        self.assertNotIn("DO_NOT_LOG_SOURCE", details)
        self.assertEqual(
            json.loads(details),
            [
                {
                    "ident": "self-hosted-runner",
                    "locations": [
                        {"path": "workflow\n::error::literal.yml", "line": 10}
                    ],
                }
            ],
        )
        self.assertEqual(
            json.loads(validator.unexpected_finding_details([None])),
            [{"ident": "unknown", "locations": []}],
        )

    def test_real_zizmor_1_29_nested_route_is_normalized(self):
        routes = self.validate()
        self.assertEqual(
            routes,
            [(self.workflow_path, self.job_id, ["jobs", self.job_id, "runs-on"])],
        )

    def test_managed_template_self_hosted_route_is_accounted_for(self):
        template_path = "workflows/acc-tests.yml"
        self.write_fixture()
        path = self.root / template_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(self.workflow, sort_keys=False), encoding="utf-8"
        )
        findings = [self.finding(), self.finding(path=template_path)]
        routes = validator.validate(
            findings,
            self.root,
            self.repository,
            self.policy_path,
            self.governance_path,
        )
        self.assertEqual(
            routes,
            [
                (self.workflow_path, self.job_id, ["jobs", self.job_id, "runs-on"]),
                (template_path, self.job_id, ["jobs", self.job_id, "runs-on"]),
            ],
        )

    def test_malformed_missing_duplicate_and_ambiguous_routes_fail(self):
        bad_routes = [
            [],
            ["jobs", self.job_id, "runs-on"],
            [{"Key": "jobs"}, {"Key": self.job_id}],
            [{"Key": "jobs"}, {"Key": self.job_id}, {"Key": "steps"}],
            [{"Key": "jobs"}, {"Nope": self.job_id}, {"Key": "runs-on"}],
            [
                {"Key": "jobs"},
                {"Key": self.job_id},
                {"Key": "jobs"},
                {"Key": "x"},
                {"Key": "runs-on"},
            ],
        ]
        for route in bad_routes:
            with self.subTest(route=route):
                self.assert_rejected(findings=[self.finding(route=route)])
        duplicated_location = self.finding()["locations"] * 2
        self.assert_rejected(findings=[self.finding(locations=duplicated_location)])
        self.assert_rejected(findings=self.findings * 2)

    def test_one_to_one_accounting_rejects_missing_finding_and_unused_policy(self):
        self.assert_rejected(findings=[])
        policy = copy.deepcopy(self.policy)
        policy["repositories"][self.repository][self.workflow_path]["unused"] = (
            copy.deepcopy(self.spec)
        )
        self.assert_rejected(policy=policy)

    def test_repository_identity_and_runner_label_are_exact(self):
        self.assert_rejected(repository="f5-sales-demo/another-repo")
        for labels in (
            ["self-hosted"],
            ["self-hosted", "Linux", "X64", "another-repo"],
            ["self-hosted", "Linux", "X64", "terraform-provider-xcsh", "extra"],
            ["self-hosted", "Linux", "X64", "ubuntu-latest"],
            "${{ matrix.runner }}",
        ):
            workflow = copy.deepcopy(self.workflow)
            workflow["jobs"][self.job_id]["runs-on"] = labels
            with self.subTest(labels=labels):
                self.assert_rejected(workflow=workflow)

    def test_declared_nondefault_runner_profile_is_canonical(self):
        workflow = copy.deepcopy(self.workflow)
        workflow["jobs"][self.job_id]["runs-on"][-1] = "container-build"
        policy = copy.deepcopy(self.policy)
        policy["repositories"][self.repository] = {
            "runner": {"profiles": ["ubuntu-24.04", "container-build"]}
        }
        self.write_fixture(workflow=workflow, policy=policy)
        validator.validate(
            self.findings,
            self.root,
            self.repository,
            self.policy_path,
            self.governance_path,
        )
        policy["repositories"][self.repository]["runner"]["profiles"] = ["ubuntu-24.04"]
        self.assert_rejected(workflow=workflow, policy=policy)

    def test_known_repository_with_no_exceptions_accepts_empty_inventory(self):
        clean_repository = "f5-sales-demo/api-specs"
        policy = copy.deepcopy(self.policy)
        policy["repositories"][clean_repository] = {
            "runner": {"profiles": ["ubuntu-24.04", "container-build"]}
        }
        governance = copy.deepcopy(self.governance)
        governance["repo_classes"]["repos"]["api-specs"] = "developer"
        clean_root = self.root / "clean"
        (clean_root / ".github/workflows").mkdir(parents=True)
        (clean_root / ".github/workflows/ci.yml").write_text(
            yaml.safe_dump(
                {
                    "on": {"push": {"branches": ["main"]}},
                    "permissions": {},
                    "jobs": {
                        "test": {"runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}
                    },
                }
            ),
            encoding="utf-8",
        )
        self.policy_path.write_text(json.dumps(policy), encoding="utf-8")
        self.governance_path.write_text(json.dumps(governance), encoding="utf-8")
        self.assertEqual(
            validator.validate(
                [], clean_root, clean_repository, self.policy_path, self.governance_path
            ),
            [],
        )

    def test_environment_policy_and_schema_fail_closed(self):
        for environment in (None, "wrong"):
            workflow = copy.deepcopy(self.workflow)
            workflow["jobs"][self.job_id]["environment"] = environment
            self.assert_rejected(workflow=workflow)
        self.write_fixture()
        self.policy_path.unlink()
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                self.findings,
                self.root,
                self.repository,
                self.policy_path,
                self.governance_path,
            )
        for change in (
            {"schema_version": 2},
            {"unknown": True},
        ):
            policy = copy.deepcopy(self.policy)
            policy.update(change)
            self.assert_rejected(policy=policy)

    def test_guard_trigger_and_permission_mutations_fail(self):
        mutations = []
        for guard in (
            None,
            "github.event_name == 'pull_request'",
            "github.event_name != 'pull_request' || true",
        ):
            workflow = copy.deepcopy(self.workflow)
            workflow["jobs"][self.job_id]["if"] = guard
            mutations.append((workflow, None))
        for trigger in (
            "pull_request_target",
            "workflow_run",
            "repository_dispatch",
            "issue_comment",
        ):
            workflow = copy.deepcopy(self.workflow)
            policy = copy.deepcopy(self.policy)
            workflow["on"] = {trigger: {}}
            policy["repositories"][self.repository][self.workflow_path][self.job_id][
                "triggers"
            ] = {trigger: {}}
            mutations.append((workflow, policy))
        workflow = copy.deepcopy(self.workflow)
        policy = copy.deepcopy(self.policy)
        workflow["on"] = {"push": {}}
        policy["repositories"][self.repository][self.workflow_path][self.job_id][
            "triggers"
        ] = {"push": {}}
        mutations.append((workflow, policy))
        for permissions in (None, "write-all", {"contents": "write"}):
            workflow = copy.deepcopy(self.workflow)
            workflow["jobs"][self.job_id]["permissions"] = permissions
            mutations.append((workflow, None))
        workflow = copy.deepcopy(self.workflow)
        policy = copy.deepcopy(self.policy)
        workflow["jobs"][self.job_id]["permissions"] = {"issues": "write"}
        policy["repositories"][self.repository][self.workflow_path][self.job_id][
            "permissions"
        ] = {"issues": "write"}
        mutations.append((workflow, policy))
        for workflow, policy in mutations:
            self.assert_rejected(workflow=workflow, policy=policy)

    def test_checkout_secret_and_finding_mutations_fail(self):
        workflow = copy.deepcopy(self.workflow)
        del workflow["jobs"][self.job_id]["steps"][0]["with"]["persist-credentials"]
        self.assert_rejected(workflow=workflow)
        workflow = copy.deepcopy(self.workflow)
        workflow["jobs"][self.job_id]["steps"][0]["with"]["persist-credentials"] = True
        self.assert_rejected(workflow=workflow)
        workflow = copy.deepcopy(self.workflow)
        workflow["jobs"][self.job_id]["steps"][1]["run"] = (
            "echo ${{ secrets.XCSH_API_TOKEN }}"
        )
        self.assert_rejected(workflow=workflow)
        workflow = copy.deepcopy(self.workflow)
        workflow["jobs"][self.job_id]["steps"][1]["env"]["TOKEN"] = (
            "${{ secrets[matrix.secret_name] }}"  # noqa: S105 - expression fixture
        )
        self.assert_rejected(workflow=workflow)
        workflow = copy.deepcopy(self.workflow)
        workflow["jobs"][self.job_id]["steps"][1]["env"]["TOKEN"] = (
            "${{ secrets['XCSH_API_TOKEN'] }}"  # noqa: S105 - expression fixture
        )
        self.write_fixture(workflow=workflow)
        validator.validate(
            self.findings,
            self.root,
            self.repository,
            self.policy_path,
            self.governance_path,
        )
        self.assert_rejected(findings=[self.finding(ident="template-injection")])
        fallback = self.finding()
        fallback.pop("ident")
        fallback["rule"] = "self-hosted-runner"
        self.assert_rejected(findings=[fallback])
        structured = self.finding(ident={"slug": "self-hosted-runner"})
        self.assert_rejected(findings=[structured])

    def test_policy_inventory_must_exactly_match_governance(self):
        self.write_fixture()
        governance = copy.deepcopy(self.governance)
        governance["repo_classes"]["repos"]["api-specs"] = "developer"
        self.governance_path.write_text(json.dumps(governance), encoding="utf-8")
        with self.assertRaises(validator.PolicyError):
            validator.validate(
                self.findings,
                self.root,
                self.repository,
                self.policy_path,
                self.governance_path,
            )

    def test_policy_secret_names_are_literal_and_unique(self):
        for secrets in (["VALID", "VALID"], ["VALID", 7], ["not-valid"]):
            policy = copy.deepcopy(self.policy)
            policy["repositories"][self.repository][self.workflow_path][self.job_id][
                "allowed_secrets"
            ] = secrets
            with self.subTest(secrets=secrets):
                self.assert_rejected(policy=policy)

    def test_pull_request_guard_is_proved_independently_of_policy(self):
        workflow = copy.deepcopy(self.workflow)
        policy = copy.deepcopy(self.policy)
        unsafe = "always() && (github.event_name != 'pull_request' || true)"
        workflow["jobs"][self.job_id]["if"] = unsafe
        policy["repositories"][self.repository][self.workflow_path][self.job_id][
            "if"
        ] = unsafe
        self.assert_rejected(workflow=workflow, policy=policy)

    def test_zizmor_exit_and_json_contract(self):
        severities = {
            "Informational": 11,
            "Low": 12,
            "Medium": 13,
            "High": 14,
        }
        validator.validate_zizmor_result(0, [])
        for severity, code in severities.items():
            validator.validate_zizmor_result(code, [self.finding(severity=severity)])

        rejected = [
            (0, self.findings),
            (11, []),
            (12, [self.finding(severity="Informational")]),
            (13, [self.finding(severity="High")]),
            (14, [self.finding(severity="Low")]),
            (1, []),
            (15, [self.finding(severity="High")]),
        ]
        for code, findings in rejected:
            with (
                self.subTest(code=code, findings=findings),
                self.assertRaises(validator.PolicyError),
            ):
                validator.validate_zizmor_result(code, findings)

        malformed = self.finding()
        del malformed["determinations"]
        with self.assertRaises(validator.PolicyError):
            validator.validate_zizmor_result(13, [malformed])
        with self.assertRaises(validator.PolicyError):
            validator.validate_zizmor_result(13, {"findings": self.findings})
        with self.assertRaises(json.JSONDecodeError):
            json.loads('[{"ident":')


class DocsConditionalRouteTests(unittest.TestCase):
    def test_resolves_docs_socketless_route_by_repository(self):
        expression = validator.DOCS_SOCKETLESS_ROUTE_EXPRESSION
        self.assertEqual(
            validator.canonical_route_label(expression, "f5-sales-demo/docs-icons"),
            "docs-socketless",
        )
        self.assertEqual(
            validator.canonical_route_label(expression, "f5-sales-demo/nginx"),
            "managed-socketless",
        )


class PrototypeLatestDependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / ".github/workflows").mkdir(parents=True)
        (self.root / ".github/config").mkdir()
        self.policy = {"actions": {"actions/checkout": "main"}, "images": []}
        self.target = "actions/checkout@main"
        self.finding = {
            "ident": "unpinned-uses",
            "locations": [
                {
                    "symbolic": {
                        "key": {"Local": {"verbatim_path": ".github/workflows/ci.yml"}},
                        "route": {
                            "route": [
                                {"Key": "jobs"},
                                {"Key": "check"},
                                {"Key": "steps"},
                                {"Index": 0},
                                {"Key": "uses"},
                            ]
                        },
                    }
                }
            ],
        }

    def permitted(self, repository="f5-sales-demo/xcsh"):
        (self.root / ".github/config/latest-dependencies.json").write_text(
            json.dumps(self.policy)
        )
        workflow = {"jobs": {"check": {"steps": [{"uses": self.target}]}}}
        (self.root / ".github/workflows/ci.yml").write_text(yaml.safe_dump(workflow))
        return validator.project_latest_allowed(self.finding, self.root, repository)

    def test_current_source_is_scoped_to_xcsh(self):
        self.assertTrue(self.permitted())
        self.assertFalse(self.permitted("f5-sales-demo/other"))

    def test_current_zizmor_primary_location_requires_related_context(self):
        primary = self.finding["locations"][0]
        primary["symbolic"]["kind"] = "Primary"
        hidden = copy.deepcopy(primary)
        hidden["symbolic"]["kind"] = "Hidden"
        hidden["symbolic"]["route"]["route"].pop()
        self.finding["locations"] = [hidden, primary]
        self.assertTrue(self.permitted())
        hidden["symbolic"]["route"]["route"][1] = {"Key": "other-job"}
        self.assertFalse(self.permitted())
        hidden["symbolic"]["route"]["route"][1] = {"Key": "check"}
        hidden["symbolic"]["key"]["Local"]["verbatim_path"] = "other.yml"
        self.assertFalse(self.permitted())

    def test_manifest_cannot_authorize_unknown_sources_or_old_refs(self):
        self.target = "actions/checkout@v7"
        self.policy["actions"]["actions/checkout"] = "v7"
        self.assertFalse(self.permitted())
        self.target = "unapproved/checkout@main"
        self.policy["actions"]["unapproved/checkout"] = "main"
        self.assertFalse(self.permitted())

    def test_other_findings_and_ignored_records_are_never_permitted(self):
        self.finding["ident"] = "excessive-permissions"
        self.assertFalse(self.permitted())
        self.finding["ident"] = "unpinned-uses"
        self.finding["ignored"] = True
        self.assertFalse(self.permitted())

    def test_canonical_caller_still_requires_its_exact_guard(self):
        self.finding["locations"][0]["symbolic"]["key"]["Local"]["verbatim_path"] = (
            ".github/workflows/super-linter.yml"
        )
        self.assertFalse(self.permitted())


if __name__ == "__main__":
    unittest.main()


class LatestDependencyReferenceTests(unittest.TestCase):
    def test_only_scoped_xcsh_latest_references_are_authorized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "workflows/super-linter.yml"
            source.parent.mkdir(parents=True)
            guard = "always() && !startsWith(github.event.pull_request.head.ref, 'governance/reconcile-') && github.repository == 'f5-sales-demo/xcsh' && needs.linked-issue.result == 'success'"
            workflow = {
                "jobs": {
                    "lint-xcsh": {
                        "if": guard,
                        "uses": "f5-sales-demo/docs-control/.github/workflows/super-linter.yml@main",
                    }
                }
            }
            source.write_text(yaml.safe_dump(workflow))
            finding = {
                "ident": "unpinned-uses",
                "locations": [
                    {
                        "symbolic": {
                            "key": {
                                "Local": {"verbatim_path": "workflows/super-linter.yml"}
                            },
                            "route": {
                                "route": [
                                    {"Key": "jobs"},
                                    {"Key": "lint-xcsh"},
                                    {"Key": "uses"},
                                ]
                            },
                        }
                    }
                ],
            }
            self.assertTrue(
                validator.authorize_latest_dependency_finding(finding, root)
            )
            primary = finding["locations"][0]
            primary["symbolic"]["kind"] = "Primary"
            hidden = copy.deepcopy(primary)
            hidden["symbolic"]["kind"] = "Hidden"
            hidden["symbolic"]["route"]["route"].pop()
            finding["locations"] = [hidden, primary]
            self.assertTrue(
                validator.authorize_latest_dependency_finding(finding, root)
            )
            finding["locations"].append(copy.deepcopy(primary))
            self.assertFalse(
                validator.authorize_latest_dependency_finding(finding, root)
            )
            finding["locations"].pop()
            workflow["jobs"]["lint-xcsh"]["uses"] = (
                "f5-sales-demo/docs-control/.github/workflows/super-linter.yml@feature"
            )
            source.write_text(yaml.safe_dump(workflow))
            self.assertFalse(
                validator.authorize_latest_dependency_finding(finding, root)
            )
            workflow["jobs"]["lint-xcsh"]["uses"] = (
                "f5-sales-demo/docs-control/.github/workflows/super-linter.yml@main"
            )
            workflow["jobs"]["lint-xcsh"]["if"] = guard + " || true"
            source.write_text(yaml.safe_dump(workflow))
            self.assertFalse(
                validator.authorize_latest_dependency_finding(finding, root)
            )
            self.assertFalse(
                validator.authorize_latest_dependency_finding(
                    {**finding, "ident": "template-injection"}, root
                )
            )


class ActionlintAdapterTests(unittest.TestCase):
    def setUp(self):
        script = Path(__file__).parents[1] / "scripts/lint_workflow_actions.py"
        spec = importlib.util.spec_from_file_location("actionlint_adapter", script)
        self.adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.adapter)

    def test_only_action_fields_change_and_positions_are_preserved(self):
        source = """name: Fixture
on: workflow_dispatch
env:
  uses: $/literal-environment-data
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: $/.github/actions/setup
        with:
          uses: $/literal-input-data
      - run: |
          echo "uses: $/literal-shell-data"
  reusable:
    uses: '$/.github/workflows/build.yml'
"""
        expected = source.replace(
            "uses: $/.github/actions/setup", "uses: ./.github/actions/setup"
        ).replace(
            "uses: '$/.github/workflows/build.yml'",
            "uses: './.github/workflows/build.yml'",
        )
        adapted = self.adapter.actionlint_source(source)
        self.assertEqual(adapted, expected)
        self.assertEqual(len(adapted), len(source))
        self.assertEqual(adapted.count("\n"), source.count("\n"))

    def test_aliases_keep_their_original_structure(self):
        source = """jobs:
  build:
    steps:
      - uses: &action "$/.github/actions/setup"
      - uses: *action
"""
        self.assertEqual(
            self.adapter.actionlint_source(source),
            source.replace('"$/.github/actions/setup"', '"./.github/actions/setup"'),
        )

    def test_invalid_yaml_and_other_invalid_references_still_reach_actionlint(self):
        for source in ("jobs: [", "jobs: {build: {steps: [{uses: owner/action}]}}"):
            with self.subTest(source=source):
                self.assertEqual(self.adapter.actionlint_source(source), source)
