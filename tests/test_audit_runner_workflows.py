#!/usr/bin/env python3
# pylint: disable=consider-using-with,too-many-lines
"""Tests for workflow runner routing and immutable action pins."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "audit_runner_workflows", ROOT / "scripts/audit-runner-workflows.py"
)
assert SPEC is not None
assert SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


# pylint: disable-next=too-many-public-methods
class WorkflowAuditTests(unittest.TestCase):
    def test_self_repository_actions_preserve_remote_pin_enforcement(self):
        self.assertIsNone(MODULE.remote_dependency("$/.github/actions/setup"))
        with self.assertRaises(MODULE.AuditError):
            MODULE.remote_dependency("unapproved/action@main")

    def _certificate_docker_workflow(self):
        return yaml.safe_load(
            (ROOT / "workflows/certificate-current-artifacts-pr.yml").read_text(
                encoding="utf-8"
            )
        )

    def _certificate_docker_errors(
        self,
        workflow,
        repository="f5-sales-demo/certificate-management",
        relative=".github/workflows/certificate-current-artifacts-pr.yml",
        job_id="customization",
    ):
        routes = {
            "kind": "arc",
            "profiles_by_label": {
                "managed-socketless": "ubuntu-24.04",
                "managed-container-build": "container-build",
            },
        }
        return MODULE.audit_docker_route(
            workflow,
            relative,
            job_id,
            workflow["jobs"][job_id],
            self.data["profiles"],
            routes,
            repository,
            "container-build",
        )

    def test_certificate_canonical_owner_bound_docker_guard(self):
        workflow = self._certificate_docker_workflow()
        self.assertEqual(self._certificate_docker_errors(workflow), [])

    def test_certificate_docker_guard_rejects_changed_identity_and_predicates(self):
        original = self._certificate_docker_workflow()
        exact = original["jobs"]["customization"]["if"]
        guards = [
            MODULE.PULL_REQUEST_GUARD,
            exact.replace("certificate-management", "foreign"),
            exact.replace(" && ", " || ", 1),
            exact.replace("pull_request", "pull_request_target", 1),
            exact.replace(" == github.repository", " != github.repository"),
            exact.replace(" && " + MODULE.PULL_REQUEST_SOURCE, ""),
            exact + " || true",
        ]
        for guard in guards:
            with self.subTest(guard=guard):
                workflow = json.loads(json.dumps(original))
                workflow["jobs"]["customization"]["if"] = guard
                errors = self._certificate_docker_errors(workflow)
                self.assertTrue(any("same-repository guard" in e for e in errors))
        for repository, relative, job_id in [
            (
                "f5-sales-demo/foreign",
                ".github/workflows/certificate-current-artifacts-pr.yml",
                "customization",
            ),
            (
                "f5-sales-demo/certificate-management",
                ".github/workflows/ci.yml",
                "customization",
            ),
            (
                "f5-sales-demo/certificate-management",
                ".github/workflows/certificate-current-artifacts-pr.yml",
                "reader",
            ),
        ]:
            with self.subTest(repository=repository, relative=relative, job_id=job_id):
                workflow = json.loads(json.dumps(original))
                if job_id != "customization":
                    workflow["jobs"][job_id] = workflow["jobs"].pop("customization")
                errors = self._certificate_docker_errors(
                    workflow, repository, relative, job_id
                )
                self.assertTrue(any("same-repository guard" in e for e in errors))

    def test_certificate_docker_guard_preserves_socketless_dependency_checks(self):
        for mutation, expected in [
            ("missing", "socketless trust-gate"),
            ("docker", "socketless trust-gate job"),
            ("cycle", "acyclic"),
        ]:
            with self.subTest(mutation=mutation):
                workflow = self._certificate_docker_workflow()
                if mutation == "missing":
                    del workflow["jobs"]["customization"]["needs"]
                elif mutation == "docker":
                    workflow["jobs"]["trust-gate"]["runs-on"] = (
                        "managed-container-build"
                    )
                else:
                    workflow["jobs"]["trust-gate"]["needs"] = "customization"
                errors = self._certificate_docker_errors(workflow)
                self.assertTrue(any(expected in e for e in errors))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / ".github/workflows").mkdir(parents=True)
        self.policy = self.root / "policy.json"
        self.data: dict[str, Any] = {
            "schema_version": 5,
            "docker": {
                "socket": "/run/docker.sock",
                "minimum_version": "29.2.1",
                "target_version": "29.7.2",
            },
            "defaults": {"replicas": 1, "profile": "ubuntu-24.04"},
            "profiles": {
                "ubuntu-24.04": {
                    "image": "example@sha256:" + "a" * 64,
                    "labels": ["ubuntu-24.04"],
                    "memory": "4g",
                    "cpus": "2",
                    "pids_limit": 512,
                    "stop_timeout": 300,
                    "network": "bridge",
                    "docker_socket": False,
                },
                "container-build": {
                    "image": "example@sha256:" + "b" * 64,
                    "labels": ["container-build"],
                    "memory": "8g",
                    "cpus": "4",
                    "pids_limit": 1024,
                    "stop_timeout": 300,
                    "network": "bridge",
                    "docker_socket": True,
                },
            },
            "arc_attestations": {},
            "restricted_routes": {},
            "hosted_exceptions": {},
            "repositories": {"f5-sales-demo/fixture": {}},
        }
        self.write_policy()

    def tearDown(self):
        self.temp.cleanup()

    def write_policy(self):
        self.policy.write_text(json.dumps(self.data), encoding="utf-8")

    def write_workflow(self, text):
        (self.root / ".github/workflows/ci.yml").write_text(text, encoding="utf-8")

    def audit(self, repository="f5-sales-demo/fixture"):
        return MODULE.audit_repository(self.root, repository, self.policy)

    def use_xcsh_arc_routes(self):
        self.data["repositories"] = {
            "f5-sales-demo/xcsh": {
                "runner": {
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
            }
        }
        self.write_policy()

    def use_xcsh_candidate_routes(self):
        self.use_xcsh_arc_routes()
        repository = "f5-sales-demo/xcsh"
        digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + "a" * 64
        self.data["repositories"][repository]["runner"]["arc_scale_sets"].update(
            MODULE.XCSH_CANDIDATE_SCALE_SETS
        )
        self.data["arc_attestations"] = {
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
        self.data["restricted_routes"] = {
            label: [
                {
                    "repository": grant_repository,
                    "workflow": workflow,
                    "job": job,
                }
                for grant_repository, workflow, job in sorted(grants)
            ]
            for label, grants in MODULE.XCSH_CANDIDATE_RESTRICTED_GRANTS.items()
        }
        self.write_policy()

    def use_provider_attested_routes(self):
        repository = "f5-sales-demo/terraform-provider-xcsh"
        digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + "a" * 64
        self.data["arc_attestations"] = {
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
        self.data["restricted_routes"] = {
            "terraform-provider-xcsh-compute": [
                {
                    "repository": repository,
                    "workflow": ".github/workflows/workload-benchmark.yml",
                    "job": "benchmark-d16",
                }
            ]
        }
        self.data["repositories"] = {
            repository: {
                "runner": {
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
            }
        }
        self.write_policy()

    def test_attested_compute_route_requires_exact_job_and_trust_guard(self):
        self.use_provider_attested_routes()
        repository = "f5-sales-demo/terraform-provider-xcsh"
        workflow: dict[str, Any] = {
            "name": "Benchmark",
            "on": {"pull_request": {"types": ["labeled"]}},
            "jobs": {
                "benchmark-d16": {
                    "if": MODULE.BENCHMARK_TRUST_GUARD,
                    "runs-on": "terraform-provider-xcsh-compute",
                    "steps": [{"run": True}],
                }
            },
        }
        path = self.root / ".github/workflows/workload-benchmark.yml"
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertEqual(self.audit(repository), [])

        workflow["jobs"]["benchmark-d16"]["if"] = "github.event_name == 'push'"
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertTrue(
            any("benchmark guard" in item for item in self.audit(repository))
        )

        workflow["jobs"]["benchmark-d16"]["if"] = MODULE.BENCHMARK_TRUST_GUARD

        workflow["jobs"]["benchmark-d16"].pop("if")
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertTrue(
            any("benchmark guard" in item for item in self.audit(repository))
        )

        workflow["jobs"] = {
            "unauthorized": {
                "if": MODULE.BENCHMARK_TRUST_GUARD,
                "runs-on": "terraform-provider-xcsh-compute",
                "steps": [{"run": True}],
            }
        }
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertTrue(
            any("not allowlisted" in item for item in self.audit(repository))
        )

    def test_xcsh_candidate_contract_is_exact_and_temporary(self):
        self.use_xcsh_candidate_routes()
        MODULE.validate_arc_attestations(self.data)
        routes = MODULE.repository_routes(self.data, "f5-sales-demo/xcsh")
        self.assertEqual(
            "ubuntu-24.04",
            routes["profiles_by_label"]["xcsh-compute-16-vcpu-candidate"],
        )
        self.assertEqual(
            "ubuntu-24.04",
            routes["profiles_by_label"]["xcsh-compute-f32-candidate"],
        )
        self.data["repositories"]["f5-sales-demo/xcsh"]["runner"]["arc_scale_sets"][
            "extra-candidate"
        ] = {
            "label": "xcsh-extra-candidate",
            "profile": "ubuntu-24.04",
        }
        with self.assertRaisesRegex(MODULE.AuditError, "contract is invalid"):
            MODULE.repository_routes(self.data, "f5-sales-demo/xcsh")

    def test_xcsh_candidate_routes_accept_only_exact_manual_dispatch(self):
        self.use_xcsh_candidate_routes()
        repository = "f5-sales-demo/xcsh"
        workflow_path = ".github/workflows/compute-benchmark.yml"
        workflow: dict[str, Any] = {
            "name": "Manual compute qualification",
            "on": {"workflow_dispatch": {"inputs": {}}},
            "jobs": {
                job_id: {
                    "runs-on": MODULE.XCSH_MANUAL_COMPUTE_ROUTE_EXPRESSION,
                    "steps": [{"run": True}],
                }
                for job_id in MODULE.XCSH_MANUAL_COMPUTE_ROUTE_LABELS
            },
        }
        path = self.root / workflow_path
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertEqual(self.audit(repository), [])

        workflow["jobs"]["workload"]["runs-on"] = "${{ needs.route.outputs.label }}"
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertTrue(
            any("exact manual route" in item for item in self.audit(repository))
        )

        workflow["jobs"]["workload"]["runs-on"] = (
            MODULE.XCSH_MANUAL_COMPUTE_ROUTE_EXPRESSION
        )
        workflow["on"] = {"pull_request": {}}
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertTrue(
            any("workflow_dispatch" in item for item in self.audit(repository))
        )

        self.data["restricted_routes"]["xcsh-compute-f32-candidate"].append(
            {
                "repository": repository,
                "workflow": workflow_path,
                "job": "dag-control",
            }
        )
        self.write_policy()
        with self.assertRaisesRegex(MODULE.AuditError, "candidate grants"):
            MODULE.repository_routes(self.data, repository)

    def test_attested_compute_accepts_only_canonical_fork_safe_expression(self):
        self.use_provider_attested_routes()
        repository = "f5-sales-demo/terraform-provider-xcsh"
        path = self.root / ".github/workflows/workload-benchmark.yml"
        expression = MODULE.TRUSTED_COMPUTE_ROUTE_EXPRESSIONS[
            "terraform-provider-xcsh-compute"
        ]
        workflow: dict[str, Any] = {
            "name": "Benchmark",
            "on": {"pull_request": {}},
            "jobs": {
                "benchmark-d16": {
                    "runs-on": expression,
                    "steps": [{"run": True}],
                }
            },
        }
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertEqual(self.audit(repository), [])
        for dynamic in (
            "${{ matrix.runner }}",
            "${{ github.event.inputs.runner }}",
            expression.replace("ubuntu-latest", "managed-socketless"),
        ):
            workflow["jobs"]["benchmark-d16"]["runs-on"] = dynamic
            path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
            with self.subTest(dynamic=dynamic):
                self.assertTrue(self.audit(repository))

    def test_provider_shell_route_is_fork_isolated_and_context_exact(self):
        self.use_provider_attested_routes()
        repository = "f5-sales-demo/terraform-provider-xcsh"
        expression = "${{ github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name != github.repository && 'ubuntu-latest' || 'managed-socketless' }}"
        workflow = {
            "name": "Shell",
            "on": {"pull_request": {}},
            "jobs": {
                "validate-shell-scripts": {
                    "runs-on": expression,
                    "steps": [{"run": True}],
                }
            },
        }
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        self.assertEqual(self.audit(repository), [])
        for name, route in (
            ("other-job", expression),
            ("validate-shell-scripts", expression.replace("!=", "==")),
        ):
            workflow["jobs"] = {name: {"runs-on": route, "steps": [{"run": True}]}}
            self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
            self.assertTrue(self.audit(repository))

    def test_arc_routes_accept_only_scalar_contract_labels(self):
        self.use_xcsh_arc_routes()
        for label in ("xcsh-socketless", "xcsh-container-build", "xcsh-compute"):
            self.write_workflow(
                f"""name: ARC
on: [workflow_dispatch]
jobs:
  test:
    runs-on: {label}
    steps:
      - run: true
"""
            )
            with self.subTest(label=label):
                self.assertEqual(self.audit("f5-sales-demo/xcsh"), [])

        for route in (
            "xcsh-unknown",
            ["self-hosted", "Linux", "X64", "xcsh", "ubuntu-24.04"],
            ["self-hosted", "Linux", "X64", "xcsh", "container-build"],
        ):
            workflow = {
                "name": "ARC",
                "on": ["workflow_dispatch"],
                "jobs": {"test": {"runs-on": route, "steps": [{"run": True}]}},
            }
            self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
            with self.subTest(route=route):
                errors = self.audit("f5-sales-demo/xcsh")
                self.assertTrue(
                    any("canonical repository route" in item for item in errors)
                )

    def test_arc_reusable_call_requires_exact_approved_label_pair(self):
        self.use_xcsh_arc_routes()
        workflow: dict[str, Any] = {
            "name": "Reusable",
            "on": ["workflow_dispatch"],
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
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        self.assertEqual(self.audit("f5-sales-demo/xcsh"), [])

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
            self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
            with self.subTest(inputs=inputs):
                self.assertTrue(self.audit("f5-sales-demo/xcsh"))

        workflow["jobs"]["lint"].pop("with")
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        self.assertTrue(self.audit("f5-sales-demo/xcsh"))

    def test_canonical_conditional_arc_pair_resolves_by_repository(self):
        socketless = (
            "${{ github.repository == 'f5-sales-demo/xcsh' && "
            "'xcsh-socketless' || 'managed-socketless' }}"
        )
        container_build = (
            "${{ github.repository == 'f5-sales-demo/xcsh' && "
            "'xcsh-container-build' || 'managed-container-build' }}"
        )
        workflow: dict[str, Any] = {
            "name": "Reusable",
            "on": ["workflow_dispatch"],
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
        managed = {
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
        self.use_xcsh_arc_routes()
        xcsh_routes = MODULE.repository_routes(self.data, "f5-sales-demo/xcsh")
        self.assertEqual(
            "ubuntu-24.04",
            MODULE.profile_for_route(
                socketless,
                self.data["profiles"],
                xcsh_routes,
                "f5-sales-demo/xcsh",
            ),
        )
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        self.assertEqual(self.audit("f5-sales-demo/xcsh"), [])

        self.data["repositories"] = {
            "f5-sales-demo/administration": {"runner": managed}
        }
        self.write_policy()
        self.assertEqual(self.audit("f5-sales-demo/administration"), [])

        self.use_xcsh_arc_routes()
        workflow["jobs"]["lint"]["with"]["container_build_runner_label"] = (
            container_build.replace("xcsh-container-build", "xcsh-compute")
        )
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        self.assertTrue(self.audit("f5-sales-demo/xcsh"))

    def test_legacy_reusable_call_keeps_canonical_fallback(self):
        self.write_workflow(
            """name: Reusable
on: [workflow_dispatch]
jobs:
  pages:
    uses: f5-sales-demo/docs-control/.github/workflows/github-pages-deploy.yml@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
    with:
      content-ref: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
"""
        )
        self.assertEqual(self.audit(), [])

        path = self.root / ".github/workflows/ci.yml"
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        workflow["jobs"]["pages"]["with"].update(
            {
                "socketless_runner_label": "xcsh-socketless",
                "container_build_runner_label": "xcsh-container-build",
            }
        )
        path.write_text(yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8")
        self.assertTrue(self.audit())

    def test_reusable_definitions_use_declared_routes(self):
        expectations = {
            ".github/workflows/github-pages-deploy.yml": (
                "",
                "",
                {
                    "trust-gate": MODULE.SOCKETLESS_ROUTE_EXPRESSION,
                    "build": MODULE.CONTAINER_ROUTE_EXPRESSION,
                    "deploy": MODULE.SOCKETLESS_ROUTE_EXPRESSION,
                },
            ),
            ".github/workflows/super-linter.yml": (
                "ubuntu-latest",
                "ubuntu-24.04",
                {
                    "trust-gate": MODULE.XCSH_HOSTED_SOCKET_EXPR,
                    "lint": MODULE.XCSH_HOSTED_BUILD_EXPR,
                    "shell-unit-tests": MODULE.XCSH_HOSTED_SOCKET_EXPR,
                },
            ),
        }
        for relative, (
            socketless_default,
            container_default,
            jobs,
        ) in expectations.items():
            workflow = yaml.safe_load((ROOT / relative).read_text(encoding="utf-8"))
            inputs = workflow.get("on", workflow.get(True))["workflow_call"]["inputs"]
            self.assertEqual(
                socketless_default, inputs["socketless_runner_label"]["default"]
            )
            self.assertEqual(
                container_default, inputs["container_build_runner_label"]["default"]
            )
            for job_id, expected in jobs.items():
                self.assertEqual(expected, workflow["jobs"][job_id]["runs-on"])
        pages = (ROOT / ".github/workflows/github-pages-deploy.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("docker run --rm --pull=never", pages)
        self.assertNotIn("docker run --rm --pull always", pages)

    def test_docs_control_pages_caller_uses_managed_arc_labels(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/docs-site-deploy.yml").read_text(
                encoding="utf-8"
            )
        )
        inputs = workflow["jobs"]["docs"]["with"]
        self.assertEqual("managed-socketless", inputs["socketless_runner_label"])
        self.assertEqual(
            "managed-container-build", inputs["container_build_runner_label"]
        )

    def test_reusable_definition_routes_are_exact(self):
        self.assertIsNone(
            MODULE.reusable_definition_profile(
                "f5-sales-demo/docs-control",
                ".github/workflows/super-linter.yml",
                "lint",
                MODULE.BUILD_EXPR,
            )
        )

    def test_arc_docker_route_requires_container_pool_and_socketless_trust_gate(self):
        self.use_xcsh_arc_routes()
        self.write_workflow(
            """name: ARC Docker
on:
  pull_request:
jobs:
  trust-gate:
    runs-on: xcsh-socketless
    steps:
      - run: true
  build:
    needs: trust-gate
    if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository
    runs-on: xcsh-container-build
    steps:
      - run: docker version
"""
        )
        self.assertEqual(self.audit("f5-sales-demo/xcsh"), [])

        workflow_path = self.root / ".github/workflows/ci.yml"
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        workflow["jobs"]["build"]["runs-on"] = "xcsh-socketless"
        workflow_path.write_text(
            yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8"
        )
        errors = self.audit("f5-sales-demo/xcsh")
        self.assertTrue(
            any("requires a Docker socket profile" in item for item in errors)
        )

        workflow["jobs"]["build"]["runs-on"] = "xcsh-container-build"
        workflow["jobs"]["trust-gate"]["runs-on"] = "xcsh-container-build"
        workflow_path.write_text(
            yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8"
        )
        errors = self.audit("f5-sales-demo/xcsh")
        self.assertTrue(any("socketless trust-gate job" in item for item in errors))

    def test_arc_tag_only_docker_route_accepts_transitive_trust_gate(self):
        self.use_xcsh_arc_routes()
        self.write_workflow(
            """name: ARC release
on: [push, pull_request, workflow_dispatch]
jobs:
  trust-gate:
    runs-on: xcsh-socketless
    steps:
      - run: true
  container-test:
    if: github.event_name == 'workflow_dispatch' || (github.event_name == 'push' && (github.ref == format('refs/heads/{0}', github.event.repository.default_branch) || startsWith(github.ref, 'refs/tags/v'))) || (github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository)
    needs: trust-gate
    runs-on: xcsh-container-build
    steps:
      - run: true
  publish:
    if: startsWith(github.ref, 'refs/tags/v')
    needs: [container-test]
    runs-on: xcsh-container-build
    steps:
      - run: docker version
"""
        )
        self.assertEqual(self.audit("f5-sales-demo/xcsh"), [])
        workflow_path = self.root / ".github/workflows/ci.yml"
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))

        workflow["jobs"]["container-test"]["needs"] = []
        workflow_path.write_text(
            yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8"
        )
        errors = self.audit("f5-sales-demo/xcsh")
        self.assertTrue(any("socketless trust-gate" in item for item in errors))

        workflow["jobs"]["container-test"]["needs"] = "trust-gate"
        workflow["jobs"]["trust-gate"]["needs"] = "publish"
        workflow_path.write_text(
            yaml.safe_dump(workflow, sort_keys=False), encoding="utf-8"
        )
        errors = self.audit("f5-sales-demo/xcsh")
        self.assertTrue(
            any("dependency graph must be acyclic" in item for item in errors)
        )

    def test_arc_policy_rejects_malformed_and_duplicate_routes(self):
        self.use_xcsh_arc_routes()
        base = self.data["repositories"]["f5-sales-demo/xcsh"]["runner"]
        mutations = []

        combined = json.loads(json.dumps(base))
        combined["profiles"] = ["ubuntu-24.04", "container-build"]
        mutations.append(combined)

        duplicate = json.loads(json.dumps(base))
        duplicate["arc_scale_sets"]["container-build"]["label"] = "xcsh-socketless"
        mutations.append(duplicate)

        unknown = json.loads(json.dumps(base))
        unknown["arc_scale_sets"]["socketless"]["profile"] = "missing"
        mutations.append(unknown)

        malformed = json.loads(json.dumps(base))
        malformed["arc_scale_sets"]["socketless"]["extra"] = True
        mutations.append(malformed)

        for runner in mutations:
            policy = {
                "profiles": self.data["profiles"],
                "repositories": {"f5-sales-demo/xcsh": {"runner": runner}},
            }
            with self.subTest(runner=runner), self.assertRaises(MODULE.AuditError):
                MODULE.repository_routes(policy, "f5-sales-demo/xcsh")

    def test_managed_shared_labels_are_exact_and_cohort_bound(self):
        managed = {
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
        policy = {
            "profiles": self.data["profiles"],
            "repositories": {"f5-sales-demo/administration": {"runner": managed}},
        }
        routes = MODULE.repository_routes(policy, "f5-sales-demo/administration")
        self.assertEqual(
            "ubuntu-24.04", routes["profiles_by_label"]["managed-socketless"]
        )
        self.assertEqual(
            "container-build", routes["profiles_by_label"]["managed-container-build"]
        )
        for repository, runner in (
            ("f5-sales-demo/fixture", managed),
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
                self.assertRaises(MODULE.AuditError),
            ):
                MODULE.repository_routes(
                    {
                        "profiles": self.data["profiles"],
                        "repositories": {repository: {"runner": runner}},
                    },
                    repository,
                )

    def test_canonical_route_and_sha_pin_pass(self):
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: [self-hosted, Linux, X64, \"${{ github.event.repository.name }}\", ubuntu-24.04]
    steps:
      - uses: actions/checkout@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
      - uses: ./local-action
"""
        )
        self.assertEqual(self.audit(), [])

    def test_mutable_action_and_hosted_label_fail(self):
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
"""
        )
        errors = self.audit()
        self.assertTrue(any("canonical repository route" in item for item in errors))
        self.assertTrue(any("not commit-pinned" in item for item in errors))

    def test_exact_hosted_exception_passes(self):
        self.data["hosted_exceptions"] = {
            "f5-sales-demo/fixture": {
                ".github/workflows/ci.yml": {
                    "native": {
                        "runs_on": "macos-14",
                        "reason": "native Apple signing test",
                    }
                }
            }
        }
        self.write_policy()
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  native:
    runs-on: macos-14
    steps:
      - run: uname -a
"""
        )
        self.assertEqual(self.audit(), [])

    def _write_macos_alternative_fixture(self, runner, alternatives):
        self.data["hosted_exceptions"] = {
            "f5-sales-demo/fixture": {
                ".github/workflows/ci.yml": {
                    "native": {
                        "runs_on": "macos-15",
                        "runs_on_alternatives": alternatives,
                        "reason": "native Apple signing test",
                    }
                }
            }
        }
        self.write_policy()
        self.write_workflow(
            "name: CI\non: [push]\njobs:\n  native:\n"
            f"    runs-on: {runner}\n    steps:\n      - run: uname -a\n"
        )

    def test_macos_hosted_alternatives_are_exact(self):
        for runner in ("macos-15", "macos-26"):
            with self.subTest(runner=runner):
                self._write_macos_alternative_fixture(runner, ["macos-26"])
                self.assertEqual(self.audit(), [])
        for runner in ("macos-latest", "macos-26-intel", "ubuntu-latest"):
            with self.subTest(runner=runner):
                self._write_macos_alternative_fixture(runner, ["macos-26"])
                self.assertTrue(any("hosted runs-on" in item for item in self.audit()))

    def test_macos_hosted_alternatives_fail_closed(self):
        for alternatives in (
            None,
            [],
            "macos-26",
            ["macos-26", "macos-26"],
            ["macos-15"],
            ["self-hosted"],
            ["macos-" + "$" + "{{ matrix.os }}"],
            [26],
        ):
            with self.subTest(alternatives=alternatives):
                self._write_macos_alternative_fixture("macos-15", alternatives)
                self.assertTrue(
                    any("macOS runner alternatives" in item for item in self.audit())
                )

    def test_ga_xcode_alternative_is_explicit_and_not_a_larger_runner(self):
        self._write_macos_alternative_fixture("xcode-27", ["macos-26", "xcode-27"])
        self.assertEqual(self.audit(), [])
        for runner in ("xcode-26", "xcode-27-xlarge", "ubuntu-latest"):
            with self.subTest(runner=runner):
                self._write_macos_alternative_fixture(runner, ["macos-26", "xcode-27"])
                self.assertTrue(self.audit())

    def test_actionlint_catalog_has_the_verified_ga_apple_label(self):
        catalog = yaml.safe_load((ROOT / ".github/actionlint.yaml").read_text())
        self.assertIn("xcode-27", catalog["self-hosted-runner"]["labels"])

    def test_xcsh_mac_alternatives_are_bound_to_two_release_jobs(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text()
        )
        exceptions = policy["hosted_exceptions"]["f5-sales-demo/xcsh"]
        alternatives = [
            (workflow, job, value["runs_on"], value["runs_on_alternatives"])
            for workflow, jobs in exceptions.items()
            for job, value in jobs.items()
            if "runs_on_alternatives" in value
        ]
        self.assertEqual(
            alternatives,
            [
                (
                    ".github/workflows/ci.yml",
                    "create-release",
                    "macos-15",
                    ["macos-26", "xcode-27", "macos-26-intel"],
                ),
                (
                    ".github/workflows/ci.yml",
                    "update-homebrew",
                    "macos-15",
                    ["macos-26", "xcode-27", "macos-26-intel"],
                ),
            ],
        )

    def test_unused_exception_fails(self):
        self.data["hosted_exceptions"] = {
            "f5-sales-demo/fixture": {
                ".github/workflows/ci.yml": {
                    "missing": {
                        "runs_on": "macos-14",
                        "reason": "native Apple signing test",
                    }
                }
            }
        }
        self.write_policy()
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
"""
        )
        errors = self.audit()
        self.assertTrue(any("unused hosted exception" in item for item in errors))

    def test_provider_benchmark_exception_may_precede_candidate_workflow(self):
        self.use_provider_attested_routes()
        repository = "f5-sales-demo/terraform-provider-xcsh"
        digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:" + "c" * 64
        self.data["arc_attestations"][MODULE.PROVIDER_CANDIDATE_LABEL] = {
            "label": MODULE.PROVIDER_CANDIDATE_LABEL,
            "runner_profile": "compute-32-vcpu-density-candidate",
            "image": digest,
            "vm_size": "c6a.8xlarge",
            "cpu_limit": 30,
            "memory_limit_bytes": 56 * 1024**3,
            "docker_socket": False,
            "repositories": [repository],
        }
        scale_sets = self.data["repositories"][repository]["runner"]["arc_scale_sets"]
        scale_sets.update(MODULE.PROVIDER_CANDIDATE_SCALE_SETS)
        self.data["restricted_routes"][MODULE.PROVIDER_CANDIDATE_LABEL] = [
            {
                "repository": repository,
                "workflow": MODULE.PROVIDER_BENCHMARK_WORKFLOW,
                "job": "eks-candidate",
            }
        ]
        self.data["hosted_exceptions"] = {
            repository: {
                MODULE.PROVIDER_BENCHMARK_WORKFLOW: {
                    "hosted-serial": {
                        "runs_on": "ubuntu-latest",
                        "reason": "matched hosted serial performance baseline",
                    }
                }
            }
        }
        self.write_policy()

        self.assertEqual(self.audit(repository), [])
        scale_sets.pop("compute-32-vcpu-density-candidate")
        self.write_policy()
        self.assertTrue(
            any("unused hosted exception" in item for item in self.audit(repository))
        )

    def test_missing_profile_label_fails(self):
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: [self-hosted, Linux, X64, fixture]
    steps:
      - run: true
"""
        )
        errors = self.audit()
        self.assertTrue(any("canonical repository route" in item for item in errors))

    def test_profile_label_is_validated(self):
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
"""
        )
        self.assertEqual(self.audit(), [])

    def test_equivalent_profiles_can_share_a_scheduling_label(self):
        self.data["profiles"]["ubuntu-24.04-secondary"] = dict(
            self.data["profiles"]["ubuntu-24.04"]
        )
        self.write_policy()
        self.write_workflow(
            """name: Docker
on:
  pull_request:
jobs:
  trust-gate:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
  build:
    needs: trust-gate
    if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: docker version
"""
        )
        self.assertEqual(self.audit(), [])

    def test_same_label_profiles_must_be_equivalent(self):
        secondary = dict(self.data["profiles"]["ubuntu-24.04"])
        secondary["memory"] = "8g"
        self.data["profiles"]["ubuntu-24.04-secondary"] = secondary
        self.write_policy()
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
"""
        )
        errors = self.audit()
        self.assertTrue(any("canonical repository route" in item for item in errors))

    def test_super_linter_requires_container_build_profile(self):
        self.write_workflow(
            """name: Lint
on: [push]
jobs:
  lint:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - uses: super-linter/super-linter@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
"""
        )
        errors = self.audit()
        self.assertTrue(
            any("requires a Docker socket profile" in item for item in errors)
        )

        self.write_workflow(
            """name: Lint
on:
  pull_request:
jobs:
  trust-gate:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
  lint:
    needs: trust-gate
    if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - uses: super-linter/super-linter@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
"""
        )
        self.assertEqual(self.audit(), [])

    def test_docker_profile_pull_request_requires_complete_same_repository_guard(self):
        guards = (
            None,
            "github.event_name == 'pull_request'",
            "github.event.pull_request.head.repo.full_name == github.repository",
            "github.event_name == 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository",
        )
        for guard in guards:
            rendered_guard = "" if guard is None else f"    if: {guard}\n"
            self.write_workflow(
                """name: Docker
on:
  pull_request:
jobs:
  trust-gate:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
  build:
    needs: trust-gate
"""
                + rendered_guard
                + """    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: true
"""
            )
            with self.subTest(guard=guard):
                errors = self.audit()
                self.assertTrue(any("same-repository guard" in item for item in errors))

    def test_docker_profile_rejects_pull_request_without_socketless_trust_gate(self):
        self.write_workflow(
            """name: Docker
on:
  pull_request:
jobs:
  build:
    if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: docker version
"""
        )
        errors = self.audit()
        self.assertTrue(any("socketless trust-gate" in item for item in errors))

    def test_docker_profile_allows_trusted_manual_workflow_only(self):
        self.write_workflow(
            """name: Docker
on:
  workflow_dispatch:
jobs:
  build:
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: docker version
"""
        )
        self.assertEqual(self.audit(), [])

        self.write_workflow(
            """name: Docker
on: [push]
jobs:
  build:
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: docker version
"""
        )
        errors = self.audit()
        self.assertTrue(any("same-repository guard" in item for item in errors))

    def test_callable_docker_profile_allows_protected_branch_and_tag_guard(self):
        self.write_workflow(
            """name: Docs
on:
  workflow_call:
jobs:
  prepare:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
  trust-gate:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
  build:
    needs: [prepare, trust-gate]
    if: github.event_name == 'workflow_dispatch' || (github.event_name == 'push' && (github.ref == format('refs/heads/{0}', github.event.repository.default_branch) || startsWith(github.ref, 'refs/tags/v'))) || (github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository)
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: docker version
"""
        )
        self.assertEqual(self.audit(), [])

    def test_default_branch_docker_guard_requires_protected_tag_clause(self):
        self.write_workflow(
            """name: Docker
on:
  push:
jobs:
  trust-gate:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
  build:
    needs: trust-gate
    if: github.event_name == 'workflow_dispatch' || (github.event_name == 'push' && github.ref == format('refs/heads/{0}', github.event.repository.default_branch)) || (github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository)
    runs-on: [self-hosted, Linux, X64, fixture, container-build]
    steps:
      - run: docker version
"""
        )
        errors = self.audit()
        self.assertTrue(any("same-repository guard" in item for item in errors))

    def test_scheduled_docker_profile_requires_exact_protected_default_guard(self):
        exact_guard = (
            "github.event_name == 'workflow_dispatch' || "
            "github.event_name == 'schedule' || "
            "(github.event_name == 'push' && "
            "github.ref == format('refs/heads/{0}', "
            "github.event.repository.default_branch) && "
            "github.ref_protected == true)"
        )
        workflow: dict[str, Any] = {
            "name": "Scheduled Docker",
            "on": {
                "push": {"branches": ["main"]},
                "schedule": [{"cron": "0 5 * * *"}],
                "workflow_dispatch": None,
            },
            "jobs": {
                "trust-gate": {
                    "runs-on": [
                        "self-hosted",
                        "Linux",
                        "X64",
                        "fixture",
                        "ubuntu-24.04",
                    ],
                    "steps": [{"run": True}],
                },
                "build": {
                    "needs": "trust-gate",
                    "if": exact_guard,
                    "runs-on": [
                        "self-hosted",
                        "Linux",
                        "X64",
                        "fixture",
                        "container-build",
                    ],
                    "steps": [{"run": "docker version"}],
                },
            },
        }
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        self.assertEqual(self.audit(), [])

        workflow["jobs"]["build"]["if"] = exact_guard.replace(
            " && github.ref_protected == true", ""
        )
        self.write_workflow(yaml.safe_dump(workflow, sort_keys=False))
        errors = self.audit()
        self.assertTrue(any("same-repository guard" in item for item in errors))

    def test_docker_steps_and_privileged_package_installs_are_detected(self):
        self.write_workflow(
            """name: CI
on: [push]
jobs:
  test:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - uses: docker/login-action@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
      - run: |
          # docker is only a comment
          apt-get install thing
"""
        )
        errors = self.audit()
        self.assertTrue(any("Docker workload" in item for item in errors))
        self.assertTrue(any("sudo or apt" in item for item in errors))

    def test_unlisted_self_hosted_repository_fails_then_schema_v3_policy_passes(self):
        self.write_workflow(
            """name: CI
on: [pull_request]
jobs:
  audit:
    runs-on: [self-hosted, Linux, X64, fixture, ubuntu-24.04]
    steps:
      - run: true
"""
        )
        del self.data["repositories"]["f5-sales-demo/fixture"]
        self.write_policy()
        with self.assertRaisesRegex(
            MODULE.AuditError, "repository is not governed: f5-sales-demo/fixture"
        ):
            self.audit()

        self.data["repositories"]["f5-sales-demo/fixture"] = {
            "runner": {"profiles": ["ubuntu-24.04"]}
        }
        self.write_policy()
        self.assertEqual(self.audit(), [])

    def test_github_hosted_audit_requires_an_exact_policy_exception(self):
        self.write_workflow(
            """name: Workflow Security Audit
on: [pull_request]
jobs:
  workflow-security-audit:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - run: true
"""
        )
        errors = self.audit()
        self.assertTrue(any("canonical repository route" in item for item in errors))

        self.data["hosted_exceptions"] = {
            "f5-sales-demo/fixture": {
                ".github/workflows/ci.yml": {
                    "workflow-security-audit": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request workflow security audit",
                    }
                }
            }
        }
        self.write_policy()
        self.assertEqual(self.audit(), [])

    def test_canonical_repository_runner_routes_are_complete(self):
        errors = MODULE.audit_repository(
            ROOT,
            "f5-sales-demo/docs-control",
            ROOT / ".github/config/self-hosted-runner-policy.json",
        )
        self.assertEqual(errors, [])

    def test_canada_managed_security_audit_route(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text()
        )
        route = policy["hosted_exceptions"]["f5-sales-demo/canada"][
            ".github/workflows/workflow-security-audit.yml"
        ]["workflow-security-audit"]
        self.assertEqual(route["runs_on"], "ubuntu-latest")

    def test_linked_issue_hosted_exceptions_are_exact_for_release_chain(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(set(policy["hosted_exceptions"]), set(policy["repositories"]))
        release_chain = {
            "f5-sales-demo/api-specs-enriched",
            "f5-sales-demo/marketplace",
            "f5-sales-demo/multi-cloud-networking",
            "f5-sales-demo/terraform-provider-xcsh",
        }
        for repository in policy["repositories"]:
            exception = policy["hosted_exceptions"][repository]
            if repository in release_chain:
                self.assertEqual(
                    exception[".github/workflows/require-linked-issue.yml"],
                    {
                        "check-linked-issues": {
                            "runs_on": "ubuntu-latest",
                            "reason": "read-only AWS and KVM release-chain pull request policy",
                        }
                    },
                    repository,
                )
            elif repository != "f5-sales-demo/docs-control":
                self.assertNotIn(
                    ".github/workflows/require-linked-issue.yml",
                    exception,
                    repository,
                )
        exception = policy["hosted_exceptions"]["f5-sales-demo/docs-control"]
        self.assertEqual(
            exception,
            {
                ".github/workflows/reconcile-scanners.yml": {
                    "reconcile": {
                        "runs_on": "ubuntu-latest",
                        "reason": "canonical scanner reconciliation requires available hosted governance automation",
                    }
                },
                ".github/workflows/validate-scanners.yml": {
                    "test": {
                        "runs_on": "ubuntu-latest",
                        "reason": "credential-free canonical scanner validation uses hosted tooling",
                    }
                },
                ".github/workflows/attest-manifest-linked-issue.yml": {
                    "attest": {
                        "runs_on": "ubuntu-latest",
                        "reason": "manifest receipt attestation requires available hosted release automation",
                    }
                },
                ".github/workflows/build-managed-files-manifest.yml": {
                    "build": {
                        "runs_on": "ubuntu-latest",
                        "reason": "manifest publication requires available hosted release automation",
                    }
                },
                ".github/workflows/require-linked-issue.yml": {
                    "validate-pull-request": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request policy for runner governance changes",
                    }
                },
                ".github/workflows/reconcile-fleet-content.yml": {
                    "reconcile": {
                        "runs_on": "ubuntu-latest",
                        "reason": "managed content reconciliation requires available hosted release automation",
                    }
                },
                ".github/workflows/super-linter.yml": {
                    "trust-gate": {
                        "runs_on": "ubuntu-latest",
                        "reason": "credential-free trust validation for governance pull requests",
                    },
                    "lint": {
                        "runs_on": "ubuntu-24.04",
                        "reason": "credential-free governance lint with hosted Docker",
                    },
                    "shell-unit-tests": {
                        "runs_on": "ubuntu-latest",
                        "reason": "credential-free governance shell and unit tests",
                    },
                },
                ".github/workflows/update-governed-workflow-pins.yml": {
                    "update": {
                        "runs_on": "ubuntu-latest",
                        "reason": "governed pin publication requires available hosted release automation",
                    }
                },
                ".github/workflows/workflow-security-audit.yml": {
                    "workflow-security-audit": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request workflow security audit",
                    }
                },
            },
        )

        for workflow_name, job_name in {
            "attest-manifest-linked-issue.yml": "attest",
            "build-managed-files-manifest.yml": "build",
            "reconcile-fleet-content.yml": "reconcile",
            "update-governed-workflow-pins.yml": "update",
        }.items():
            workflow = yaml.safe_load(
                (ROOT / ".github/workflows" / workflow_name).read_text(encoding="utf-8")
            )
            self.assertEqual(workflow["jobs"][job_name]["runs-on"], "ubuntu-latest")
        self.assertNotIn(
            ".github/workflows/require-linked-issue.yml",
            policy["hosted_exceptions"]["f5-sales-demo/xcsh"],
        )

    def test_marketplace_herdr_installer_is_an_exact_hosted_exception(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/marketplace"]
        self.assertEqual(
            exception[".github/workflows/herdr-installer.yml"],
            {
                "unix": {
                    "runs_on": "matrix",
                    "reason": "native Herdr installation requires Linux and macOS hosted environments",
                },
                "windows": {
                    "runs_on": "windows-latest",
                    "reason": "native Herdr installation requires a Windows hosted environment",
                },
            },
        )

    def test_xcsh_npm_oidc_publish_is_an_exact_hosted_exception(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/xcsh"][
            ".github/workflows/ci.yml"
        ]["publish-npm"]
        self.assertEqual(
            exception,
            {
                "runs_on": "ubuntu-22.04",
                "reason": "npm OIDC publishing requires a GitHub-hosted environment",
            },
        )

    def test_docs_theme_provenance_release_is_an_exact_hosted_exception(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/docs-theme"]
        self.assertEqual(
            exception,
            {
                ".github/workflows/release.yml": {
                    "release": {
                        "runs_on": "ubuntu-latest",
                        "reason": "npm provenance requires a GitHub-hosted publishing environment",
                    }
                },
                ".github/workflows/workflow-security-audit.yml": {
                    "workflow-security-audit": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request workflow security audit",
                    }
                },
            },
        )

    def test_api_specs_enriched_hosted_audit_exception_is_exact(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/api-specs-enriched"]
        self.assertEqual(
            exception,
            {
                ".github/workflows/require-linked-issue.yml": {
                    "check-linked-issues": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only AWS and KVM release-chain pull request policy",
                    }
                },
                ".github/workflows/workflow-security-audit.yml": {
                    "workflow-security-audit": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request workflow security audit",
                    }
                },
            },
        )

    def test_multi_cloud_networking_terraform_jobs_are_exact_hosted_exceptions(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/multi-cloud-networking"]
        self.assertEqual(
            exception[".github/workflows/terraform.yml"],
            {
                "validate": {
                    "runs_on": "ubuntu-latest",
                    "reason": "credential-free Terraform validation for the AWS and KVM showcase",
                },
                "coverage-smsv2": {
                    "runs_on": "ubuntu-latest",
                    "reason": "credential-free provider contract validation for the AWS and KVM showcase",
                },
            },
        )
        self.assertEqual(
            set(exception),
            {
                ".github/workflows/require-linked-issue.yml",
                ".github/workflows/terraform.yml",
                ".github/workflows/workflow-security-audit.yml",
            },
        )

    def test_vscode_xcsh_hosted_exceptions_are_only_native_and_release_boundaries(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/vscode-xcsh"]
        self.assertEqual(
            exception,
            {
                ".github/workflows/ci.yml": {
                    "test-native": {
                        "runs_on": "matrix",
                        "reason": "extension integration tests require native hosted macOS and Windows platforms",
                    },
                    "release": {
                        "runs_on": "ubuntu-latest",
                        "reason": "extension publication uses GitHub-hosted release credentials",
                    },
                    "stage-spec-delivery": {
                        "runs_on": "ubuntu-latest",
                        "reason": "spec staging uses GitHub-hosted delivery credentials",
                    },
                    "record-spec-delivery": {
                        "runs_on": "ubuntu-latest",
                        "reason": "delivery recording uses GitHub-hosted publication credentials",
                    },
                },
                ".github/workflows/workflow-security-audit.yml": {
                    "workflow-security-audit": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request workflow security audit",
                    }
                },
            },
        )

    def test_xcsh_npm_backfill_hosted_exception_is_exact(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/xcsh"][
            ".github/workflows/release-npm-backfill.yml"
        ]
        self.assertEqual(
            exception,
            {
                "backfill": {
                    "runs_on": "ubuntu-22.04",
                    "reason": "npm backfill publication uses the hosted release environment",
                }
            },
        )

    def test_xcsh_release_and_cache_routes_match_current_workflows(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exceptions = policy["hosted_exceptions"]["f5-sales-demo/xcsh"]
        for workflow, job, route in (
            ("ci.yml", "create-release", "macos-15"),
            ("ci.yml", "update-homebrew", "macos-15"),
            ("ci.yml", "verify-macos-pkg", "matrix"),
            ("ci.yml", "verify-standalone-install", "matrix"),
            ("container.yml", "container-build-arm64", "ubuntu-24.04-arm"),
            ("container.yml", "publish-ghcr-arm64", "ubuntu-24.04-arm"),
            ("dependency-cache-prime.yml", "prime-hosted-bun", "ubuntu-24.04"),
            ("release-github-backfill.yml", "backfill", "macos-latest"),
            ("spoofed-version-drift.yml", "check", "ubuntu-22.04"),
        ):
            with self.subTest(workflow=workflow, job=job):
                self.assertEqual(
                    exceptions[f".github/workflows/{workflow}"][job]["runs_on"],
                    route,
                )
        self.assertNotIn(".github/workflows/test-codesign.yml", exceptions)

    def test_xcsh_zig_prime_is_an_exact_hosted_exception(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/xcsh"][
            ".github/workflows/zig-cache-prime.yml"
        ]
        self.assertEqual(
            exception,
            {
                "prime": {
                    "runs_on": "matrix",
                    "reason": "native-platform Zig verification and main-branch archive cache priming require macOS and Windows runners",
                }
            },
        )

    def test_xcsh_ci_has_exact_image_runtime_hosted_exception(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exceptions = policy["hosted_exceptions"]["f5-sales-demo/xcsh"][
            ".github/workflows/ci.yml"
        ]
        self.assertNotIn("setup-zig", exceptions)
        self.assertEqual(
            exceptions["image-runtime"],
            {
                "runs_on": "matrix",
                "reason": "image runtime qualification requires hosted platform-specific environments",
            },
        )

    def test_xcsh_imac_is_limited_to_guarded_ci_matrices(self):
        repository = "f5-sales-demo/xcsh"
        for (workflow, job_id), (guard, fallback) in MODULE.XCSH_IMAC_JOBS.items():
            route = f"${{{{ {MODULE.XCSH_IMAC_MATRIX_ROUTE}({guard}) && 'xcsh-imac-arm64' || {fallback} }}}}"
            with self.subTest(workflow=workflow, job=job_id):
                self.assertIsNone(
                    MODULE.audit_xcsh_imac_route(
                        repository, workflow, job_id, {"runs-on": route}
                    )
                )
                for changed_route in (
                    route.replace("== 'f5-sales-demo/xcsh'", "== 'fork/xcsh'"),
                    route.replace(
                        "matrix.os == 'xcode-27'", "matrix.os == 'macos-26-intel'"
                    ),
                    route.replace(
                        f"({guard})", "github.event_name == 'pull_request_target'"
                    ),
                    "xcsh-imac-arm64",
                ):
                    self.assertIsNotNone(
                        MODULE.audit_xcsh_imac_route(
                            repository, workflow, job_id, {"runs-on": changed_route}
                        )
                    )
                self.assertIsNotNone(
                    MODULE.audit_xcsh_imac_route(
                        repository, workflow, "build-sign-macos", {"runs-on": route}
                    )
                )
                self.assertIsNotNone(
                    MODULE.audit_xcsh_imac_route(
                        "fork/xcsh", workflow, job_id, {"runs-on": route}
                    )
                )
                self.assertIsNotNone(
                    MODULE.audit_xcsh_imac_route(
                        repository,
                        workflow,
                        job_id,
                        {
                            "runs-on": route,
                            "strategy": {"matrix": {"runner": ["xcsh-imac-arm64"]}},
                        },
                    )
                )

    def test_xcsh_arm64_signing_group_requires_trusted_reusable_job(self):
        workflow = {
            "on": {"workflow_call": {}},
            "permissions": {"actions": "read", "contents": "read"},
        }
        job = {
            "runs-on": MODULE.XCSH_ARM64_SIGNING_ROUTE,
            "environment": "release",
            "if": MODULE.XCSH_ARM64_SIGNING_GUARD,
        }
        path = MODULE.XCSH_ARM64_SIGNING_WORKFLOW
        check = MODULE.allows_xcsh_arm64_signing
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
        approve = MODULE.allows_xcsh_read_only_mac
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
                MODULE.XCSH_ARM64_VERIFY_WORKFLOW,
                "verify",
                MODULE.XCSH_ARM64_SIGNING_ROUTE,
                "workflow_call",
                MODULE.XCSH_ARM64_VERIFY_GUARD,
                {"actions": "read", "contents": "read"},
            ),
            (
                MODULE.XCSH_X64_CI_WORKFLOW,
                "run",
                MODULE.XCSH_X64_ROUTE,
                "workflow_call",
                MODULE.XCSH_X64_CI_GUARD,
                {"contents": "read"},
            ),
        ):
            with self.subTest(workflow=path):
                workflow = {"on": {trigger: {}}, "permissions": permissions}
                job = {"runs-on": route, "if": guard}
                check = MODULE.allows_xcsh_read_only_mac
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

    def test_xcsh_compute_benchmark_hosted_summary_exceptions_are_exact(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/xcsh"][
            ".github/workflows/compute-benchmark.yml"
        ]
        self.assertEqual(
            exception,
            {
                "dag-control-summary": {
                    "runs_on": "ubuntu-24.04",
                    "reason": "DAG control summary uses the hosted GitHub API environment",
                },
                "dag-candidate-summary": {
                    "runs_on": "ubuntu-24.04",
                    "reason": "DAG candidate summary uses the hosted GitHub API environment",
                },
            },
        )

    def test_xcsh_windows_containment_uat_hosted_exception_is_exact(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/xcsh"][
            ".github/workflows/windows-containment-uat.yml"
        ]
        self.assertEqual(
            exception,
            {
                "native-two-volume": {
                    "runs_on": "windows-latest",
                    "reason": "multi-volume containment UAT requires native Windows drive discovery",
                }
            },
        )

    def test_terraform_hosted_reusable_workflow_exceptions_are_exact(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text(
                encoding="utf-8"
            )
        )
        exception = policy["hosted_exceptions"]["f5-sales-demo/terraform-provider-xcsh"]
        self.assertEqual(
            exception,
            {
                ".github/workflows/acc-tests.yml": {
                    "mock-tests": {
                        "runs_on": "ubuntu-latest",
                        "reason": "credential-free provider mock acceptance tests",
                    },
                    "compare-results": {
                        "runs_on": "ubuntu-latest",
                        "reason": "credential-free provider mock result comparison",
                    },
                    "summary": {
                        "runs_on": "ubuntu-latest",
                        "reason": "credential-free provider acceptance result summary",
                    },
                },
                ".github/workflows/require-linked-issue.yml": {
                    "check-linked-issues": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only AWS and KVM release-chain pull request policy",
                    }
                },
                ".github/workflows/workload-benchmark.yml": {
                    "hosted-serial": {
                        "runs_on": "ubuntu-latest",
                        "reason": "matched hosted serial performance baseline",
                    }
                },
                ".github/workflows/workflow-security-audit.yml": {
                    "workflow-security-audit": {
                        "runs_on": "ubuntu-latest",
                        "reason": "read-only pull request workflow security audit",
                    }
                },
            },
        )


class DocsConditionalRouteTests(unittest.TestCase):
    def test_resolves_docs_socketless_route_by_repository(self):
        expression = MODULE.DOCS_SOCKETLESS_ROUTE_EXPRESSION
        self.assertEqual(
            MODULE.canonical_route_label(expression, "f5-sales-demo/docs-icons"),
            "docs-socketless",
        )
        self.assertEqual(
            MODULE.canonical_route_label(expression, "f5-sales-demo/nginx"),
            "managed-socketless",
        )

    def test_auto_merge_routes_match_the_actual_repository_pools(self):
        policy = json.loads(
            (ROOT / ".github/config/self-hosted-runner-policy.json").read_text()
        )
        for filename, job in (
            (".github/workflows/auto-merge.yml", "auto-merge"),
            ("workflows/auto-merge.yml", "require-token"),
        ):
            expression = yaml.safe_load((ROOT / filename).read_text())["jobs"][job][
                "runs-on"
            ]
            repository_pools = {
                repository: settings["runner"]["arc_scale_sets"]["socketless"]["label"]
                for repository, settings in policy["repositories"].items()
                if "socketless" in settings.get("runner", {}).get("arc_scale_sets", {})
            }
            self.assertTrue(repository_pools)
            for repository, expected in sorted(repository_pools.items()):
                with self.subTest(workflow=filename, repository=repository):
                    self.assertEqual(
                        MODULE.canonical_route_label(expression, repository), expected
                    )

    def test_auto_merge_route_does_not_normalize_foreign_expressions(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/auto-merge.yml").read_text()
        )
        expression = workflow["jobs"]["auto-merge"]["runs-on"]
        for changed in (
            expression.replace("starlight-llms-txt", "foreign"),
            expression.replace("docs-socketless", "ubuntu-latest"),
            expression.replace(" || ", " && ", 1),
        ):
            if changed == expression:
                continue
            with self.subTest(expression=changed):
                self.assertEqual(
                    MODULE.canonical_route_label(
                        changed, "f5-sales-demo/starlight-llms-txt"
                    ),
                    changed,
                )

    def test_existing_docs_expression_keeps_its_actual_meaning(self):
        self.assertEqual(
            MODULE.canonical_route_label(
                MODULE.DOCS_SOCKETLESS_ROUTE_EXPRESSION,
                "f5-sales-demo/starlight-llms-txt",
            ),
            "managed-socketless",
        )

    def test_resolves_release_chain_linked_issue_route_by_repository(self):
        expression = MODULE.RELEASE_CHAIN_LINKED_ISSUE_ROUTE_EXPRESSION
        for repository in MODULE.RELEASE_CHAIN_REPOSITORIES:
            self.assertEqual(
                MODULE.canonical_route_label(expression, repository),
                "ubuntu-latest",
                repository,
            )
        self.assertEqual(
            MODULE.canonical_route_label(expression, "f5-sales-demo/docs-icons"),
            "docs-socketless",
        )
        self.assertEqual(
            MODULE.canonical_route_label(expression, "f5-sales-demo/nginx"),
            "managed-socketless",
        )


class SecretProvisioningTests(unittest.TestCase):
    def test_dispatch_is_exact_and_does_not_persist_values(self):
        for repository in ("canada", "statistics"):
            with self.subTest(repository=repository):
                source = (
                    ROOT / f".github/workflows/provision-{repository}-secrets.yml"
                ).read_text()
                self.assertIn("workflow_dispatch:", source)
                self.assertNotIn("pull_request", source)
                self.assertIn(f"f5-sales-demo/{repository}", source)
                self.assertIn("input=value", source)
                self.assertIn('["REPO_SETTINGS_TOKEN", "REPO_SYNC_TOKEN"]', source)
                self.assertNotIn("print(value)", source)


if __name__ == "__main__":
    unittest.main()
