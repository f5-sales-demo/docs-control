#!/usr/bin/env bash
# Phase 2 TDD harness: assertions on every managed linter config.
# Every Phase 2 config change MUST land paired with one of these assertions
# (test-first: assertion written and confirmed red, then config fixed).
# Run from repo root: bash tests/test-linter-configs.sh
set -euo pipefail

# ── Test framework (shared pattern with test-protect-managed-files.sh) ──
PASS=0
FAIL=0
TESTS_RUN=0

pass() {
  PASS=$((PASS + 1))
  TESTS_RUN=$((TESTS_RUN + 1))
  echo "  PASS: $1"
}
fail() {
  FAIL=$((FAIL + 1))
  TESTS_RUN=$((TESTS_RUN + 1))
  echo "  FAIL: $1 — $2"
}

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO_SETTINGS="$REPO_ROOT/.github/config/repo-settings.json"
SUPER_LINTER_WORKFLOW="$REPO_ROOT/.github/workflows/super-linter.yml"
WORKFLOW_SECURITY_AUDIT="$REPO_ROOT/.github/workflows/workflow-security-audit.yml"

# ════════════════════════════════════════════════════════════════════
# SECTION 1: JSON Parse Validity (all managed JSON lint configs)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 1: JSON parse validity ==="

for f in .markdownlint.json .jscpd.json .editorconfig-checker.json; do
  if jq empty "$REPO_ROOT/$f" 2>/dev/null; then
    pass "1.x $f is valid JSON"
  else
    fail "1.x $f is valid JSON" "jq parse failed"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 2: YAML Parse Validity (all managed YAML lint configs)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 2: YAML parse validity ==="

for f in .yamllint.yaml zizmor.yaml .checkov.yaml .textlintrc .github/actionlint.yaml; do
  if python3 -c "import sys, yaml; yaml.safe_load(open('$REPO_ROOT/$f'))" 2>/dev/null; then
    pass "2.x $f is valid YAML"
  else
    fail "2.x $f is valid YAML" "yaml.safe_load failed"
  fi
done

if {
  python3 - "$REPO_ROOT/.github/actionlint.yaml" "$REPO_ROOT/.github/config/downstream-repos.json" <<'PY'
import json, sys, yaml
config = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
enrolled_repos = json.load(open(sys.argv[2], encoding="utf-8"))
# Classification-only repositories do not authorize new runner routes.
expected = sorted([
    *enrolled_repos,
    "docs-control",
    "container-build",
    "fixture",
    "gitops-terraform",
    "automation",
    "ubuntu-24.04-arm",
    "macos-15-intel",
    "xcode-27",
    "managed-container-build",
    "api-specs-enriched-compute",
    "managed-socketless",
    "terraform-provider-xcsh-compute",
    "terraform-provider-xcsh-32vcpu-candidate",
    "xcsh-container-build",
    "xcsh-container-build-arm64",
    "xcsh-compute",
    "xcsh-compute-16-vcpu-candidate",
    "xcsh-compute-f32-candidate",
    "xcsh-socketless",
    "xcsh-imac-arm64",
    "xcsh-imac-release-arm64",
    "xcsh-imac-x64",
    "docs-container-build",
    "docs-socketless",
])
assert config.get("self-hosted-runner", {}).get("labels") == expected
assert "self-hosted-runner" not in expected
workflow_ignores = config["paths"][".github/workflows/**/*.{yml,yaml}"]["ignore"]
assert workflow_ignores == [
    "shellcheck reported issue in this script: SC2002:.+",
    "shellcheck reported issue in this script: SC2015:.+",
    "shellcheck reported issue in this script: SC2016:.+",
]
PY
}; then
  pass "2.1 actionlint recognizes governed repository, builder, and ARM labels"
else
  fail "2.1 actionlint recognizes governed repository, builder, and ARM labels" \
    "labels and narrow embedded-shell compatibility ignores must be exact"
fi

if {
  python3 - \
    "$REPO_ROOT/.github/config/self-hosted-runner-policy.json" \
    "$REPO_ROOT/.github/config/repo-settings.json" \
    "$REPO_ROOT/.claude/governance.json" <<'PY'
import json
import sys

policy, settings, governance = (
    json.load(open(path, encoding="utf-8")) for path in sys.argv[1:]
)
cohort = {
    "f5-sales-demo.github.io", "docs-builder", "docs-icons", "docs-theme", "i18n-core",
    "starlight-llms-txt",
}
routes = {
    "socketless": {"label": "docs-socketless", "profile": "ubuntu-24.04"},
    "container-build": {
        "label": "docs-container-build", "profile": "container-build",
    },
}
managed = {
    ".github/workflows/auto-merge.yml",
    ".github/workflows/translation-audit.yml",
    ".github/workflows/workflow-security-audit.yml",
    ".github/workflows/require-linked-issue.yml",
    ".github/workflows/github-pages-deploy.yml",
    ".github/workflows/super-linter.yml",
}
legacy = set(policy["dispatcher"]["repositories"])
for repo in cohort:
    repository = f"f5-sales-demo/{repo}"
    assert policy["repositories"][repository]["runner"] == {"arc_scale_sets": routes}
    assert repository not in legacy
    expected = set(managed)
    if repo == "docs-icons":
        expected -= {
            ".github/workflows/auto-merge.yml",
            ".github/workflows/require-linked-issue.yml",
        }
    elif repo == "i18n-core":
        expected |= {
            ".ruff.toml", ".mypy.ini", ".isort.cfg", "README.md",
            ".github/workflows/semgrep.yml",
        }
    elif repo == "starlight-llms-txt":
        expected.add("README.md")
    for skips in (settings["managed_files"]["skip_files"], governance["skip_files"]):
        assert len(skips[repo]) == len(set(skips[repo]))
        assert set(skips[repo]) == expected
assert "f5-sales-demo/docs-template" not in policy["repositories"]
for skips in (settings["managed_files"]["skip_files"], governance["skip_files"]):
    assert ".github/workflows/github-pages-deploy.yml" in skips["xcsh"]
assert settings["managed_files"]["skip_files"] == governance["skip_files"]
assert settings["managed_files"]["skip_files"]["html-to-markdown"] == [
    "README.md",
    "LICENSE",
    ".ruff.toml",
    ".mypy.ini",
    ".gitignore",
    ".github/workflows/github-pages-deploy.yml",
]
PY
}; then
  pass "2.1a documentation cohort has exact ARC routes and managed opt-outs"
else
  fail "2.1a documentation cohort has exact ARC routes and managed opt-outs" \
    "routes, dispatcher exclusions, or paired managed opt-outs are not exact"
fi

if {
  python3 - "$REPO_ROOT/.github/config/self-hosted-runner-policy.json" <<'PY'
import json
import sys

policy = json.load(open(sys.argv[1], encoding="utf-8"))
assert policy["schema_version"] == 5
provider = "f5-sales-demo/terraform-provider-xcsh"
xcsh = "f5-sales-demo/xcsh"
digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:6b0b70dcb48235aea026041b73b031477eddee9bc3ffe1ddd511a34078fd6100"
candidate_digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:37844f6be57177fa574ce96e9241499663c5194453e2477f0ce0ea8225094e7c"
xcsh_digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:26b5415d6d62ce46d7f22c146954f3eabe0fcf228bc78791ce51fd77dc6a1bc3"
arm64_digest = "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:ea973bbd064fe2331664a6f8e3d4bb3edd8b28793b39d08fbe51db247d9f61fb"
assert policy["arc_attestations"] == {
    "xcsh-container-build-arm64": {
        "label": "xcsh-container-build-arm64",
        "runner_profile": "container-build-arm64",
        "image": arm64_digest,
        "vm_size": "m7g.4xlarge",
        "cpu_limit": 4,
        "memory_limit_bytes": 12 * 1024**3,
        "docker_socket": True,
        "repositories": [xcsh],
    },
    "gitops-terraform": {
        "label": "gitops-terraform", "runner_profile": "terraform", "image": digest,
        "vm_size": "m6a.2xlarge", "cpu_limit": 2, "memory_limit_bytes": 4 * 1024**3,
        "docker_socket": False, "repositories": ["f5-sales-demo/gitops"],
    },
    "terraform-provider-xcsh-d8": {
        "label": "managed-socketless",
        "runner_profile": "socketless",
        "image": digest,
        "vm_size": "Standard_D8ads_v5",
        "cpu_limit": 7,
        "memory_limit_bytes": 28 * 1024**3,
        "docker_socket": False,
        "repositories": [provider],
    },
    "terraform-provider-xcsh-d16": {
        "label": "terraform-provider-xcsh-compute",
        "runner_profile": "compute",
        "image": digest,
        "vm_size": "Standard_D16ads_v5",
        "cpu_limit": 15,
        "memory_limit_bytes": 56 * 1024**3,
        "docker_socket": False,
        "repositories": [provider],
    },
    "terraform-provider-xcsh-toolchain-canary": {
        "label": "terraform-provider-xcsh-toolchain-canary",
        "runner_profile": "compute",
        "image": "ghcr.io/f5-sales-demo/self-hosted-runner@sha256:fde65009b9224b7ee9bd6d38e53641c6c5ea3c75d32e094cfca7ff074c189786",
        "vm_size": "m6a.4xlarge",
        "cpu_limit": 15,
        "memory_limit_bytes": 56 * 1024**3,
        "docker_socket": False,
        "repositories": [provider],
    },
    "terraform-provider-xcsh-32vcpu-candidate": {
        "label": "terraform-provider-xcsh-32vcpu-candidate",
        "runner_profile": "compute-32-vcpu-density-candidate",
        "image": candidate_digest,
        "vm_size": "c6a.8xlarge",
        "cpu_limit": 30,
        "memory_limit_bytes": 56 * 1024**3,
        "docker_socket": False,
        "repositories": [provider],
    },
    "xcsh-compute-16-vcpu-candidate": {
        "label": "xcsh-compute-16-vcpu-candidate",
        "runner_profile": "compute-16-vcpu-candidate",
        "image": xcsh_digest,
        "vm_size": "Standard_D16ads_v5",
        "cpu_limit": 15,
        "memory_limit_bytes": 56 * 1024**3,
        "docker_socket": False,
        "repositories": [xcsh],
    },
    "xcsh-compute-f32-candidate": {
        "label": "xcsh-compute-f32-candidate",
        "runner_profile": "compute-f32-candidate",
        "image": xcsh_digest,
        "vm_size": "Standard_F32s_v2",
        "cpu_limit": 15,
        "memory_limit_bytes": 30 * 1024**3,
        "docker_socket": False,
        "repositories": [xcsh],
    },
}
assert policy["restricted_routes"] == {
    "xcsh-container-build-arm64": [
        {"repository": xcsh, "workflow": ".github/workflows/container.yml", "job": job}
        for job in ("container-build-arm64", "publish-ghcr-arm64")
    ],
    "gitops-terraform": [
        {"repository": "f5-sales-demo/gitops", "workflow": workflow, "job": job}
        for workflow, job in ((".github/workflows/terraform-deploy.yml", "deploy"),
                              (".github/workflows/terraform-cleanup.yml", "cleanup"))
    ],
    "terraform-provider-xcsh-compute": [
        {"repository": provider, "workflow": workflow, "job": job}
        for workflow, job in (
            (".github/workflows/_build-test.yml", "build"),
            (".github/workflows/_build-test.yml", "vet"),
            (".github/workflows/_build-test.yml", "race"),
            (".github/workflows/_build-test.yml", "lint"),
            (".github/workflows/_generate-docs.yml", "generate"),
            (".github/workflows/_generate-provider.yml", "generate"),
            (".github/workflows/workload-benchmark.yml", "eks-candidate"),
            (".github/workflows/_tag-release.yml", "preflight"),
            (".github/workflows/_tag-release.yml", "publish"),
            (".github/workflows/ci.yml", "validate-docs-generation"),
            (".github/workflows/ci.yml", "validate-mock-fixtures"),
            (".github/workflows/on-merge.yml", "publish-regeneration"),
        )
    ],
    "terraform-provider-xcsh-toolchain-canary": [
        {"repository": provider, "workflow": workflow, "job": job}
        for workflow, job in (
            (".github/workflows/_build-test.yml", "build"),
            (".github/workflows/_build-test.yml", "vet"),
            (".github/workflows/_build-test.yml", "race"),
            (".github/workflows/_build-test.yml", "lint"),
            (".github/workflows/_generate-docs.yml", "generate"),
            (".github/workflows/_generate-provider.yml", "generate"),
            (".github/workflows/_tag-release.yml", "preflight"),
            (".github/workflows/_tag-release.yml", "publish"),
            (".github/workflows/ci.yml", "validate-docs-generation"),
            (".github/workflows/ci.yml", "validate-mock-fixtures"),
            (".github/workflows/on-merge.yml", "publish-regeneration"),
        )
    ],
    "terraform-provider-xcsh-32vcpu-candidate": [{
        "repository": provider,
        "workflow": ".github/workflows/workload-benchmark.yml",
        "job": "eks-candidate",
    }],
    "xcsh-compute-16-vcpu-candidate": [
        {
            "repository": xcsh,
            "workflow": ".github/workflows/compute-benchmark.yml",
            "job": job,
        }
        for job in (
            "workload",
            "dag-control",
            "dag-candidate-native",
            "dag-candidate-rust",
            "dag-candidate-typescript",
        )
    ],
    "xcsh-compute-f32-candidate": [
        {
            "repository": xcsh,
            "workflow": ".github/workflows/compute-benchmark.yml",
            "job": job,
        }
        for job in ("workload",)
    ],
}
provider_routes = policy["repositories"][provider]["runner"]["arc_scale_sets"]
assert provider_routes["socketless"] == {
    "label": "managed-socketless",
    "attestation": "terraform-provider-xcsh-d8",
}
assert provider_routes["compute"] == {
    "label": "terraform-provider-xcsh-compute",
    "attestation": "terraform-provider-xcsh-d16",
}
assert provider_routes["compute-toolchain-canary"] == {
    "label": "terraform-provider-xcsh-toolchain-canary",
    "attestation": "terraform-provider-xcsh-toolchain-canary",
}
assert provider_routes["compute-32-vcpu-density-candidate"] == {
    "label": "terraform-provider-xcsh-32vcpu-candidate",
    "attestation": "terraform-provider-xcsh-32vcpu-candidate",
}
for repository, workflows in policy["repositories"].items():
    runner = workflows["runner"]
    scale_sets = runner.get("arc_scale_sets")
    if scale_sets is None:
        continue
    labels = {route["label"] for route in scale_sets.values()}
    for workflow, jobs in workflows.items():
        if workflow == "runner":
            continue
        for job, spec in jobs.items():
            route = spec["runs_on"]
            assert isinstance(route, str), (
                f"{repository}:{workflow}:{job} retained a legacy runner array"
            )
            assert route in labels, (
                f"{repository}:{workflow}:{job} uses unknown ARC route {route!r}"
            )
PY
}; then
  pass "2.1b ARC attestations and repository job routes are exact"
else
  fail "2.1b ARC attestations and repository job routes are exact" \
    "an attestation, restricted grant, or ARC job route drifted"
fi

if jq -e '
  [.managed_files.files[] |
    select(.src == ".github/actionlint.yaml" and .dest == ".github/actionlint.yaml")] |
  length == 1
' "$REPO_SETTINGS" >/dev/null; then
  pass "2.2 canonical actionlint config has one managed path mapping"
else
  fail "2.2 canonical actionlint config has one managed path mapping" \
    "repo-settings must manage .github/actionlint.yaml at the same destination"
fi

if jq -e '
  (.protected_files | index(".github/actionlint.yaml") != null) and
  (.protected_files | index("actionlint.yml") == null)
' "$REPO_ROOT/.claude/governance.json" >/dev/null; then
  pass "2.3 governance protects only the canonical actionlint config"
else
  fail "2.3 governance protects only the canonical actionlint config" \
    "replace the retired root path with .github/actionlint.yaml"
fi

if jq -e '
  (.managed_files.absent_files | index("actionlint.yml") != null) and
  ([.managed_files.files[] | select(.src == "actionlint.yml" or .dest == "actionlint.yml")] | length == 0)
' "$REPO_SETTINGS" >/dev/null; then
  pass "2.4 root actionlint.yml is explicitly retired downstream"
else
  fail "2.4 root actionlint.yml is explicitly retired downstream" \
    "root actionlint.yml must be absent and have no managed-file mapping"
fi

# ════════════════════════════════════════════════════════════════════
# Trivy runtime config contract
if {
  python3 - "$REPO_ROOT/trivy.yaml" <<'PY'
import sys, yaml
config = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
assert "skip-dirs" not in config, "root-level skip-dirs is ignored by Trivy 0.71"
scan = config.get("scan")
assert isinstance(scan, dict), "Trivy scan configuration must be a mapping"
skip_dirs = scan.get("skip-dirs", [])
assert skip_dirs == [".mypy_cache", ".ruff_cache", ".pytest_cache", "**/target"]
PY
}; then
  pass "2.5 Trivy skips generated cache and Rust target trees"
else
  fail "2.5 Trivy skips generated cache and Rust target trees" \
    "scan.skip-dirs must contain the three cache roots and every nested Rust target tree in canonical order"
fi

# ═════════════════════════════════════════════════════════════════
# SECTION 3: TOML Parse Validity (Python lint configs)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 3: TOML parse validity ==="

if command -v ruff >/dev/null 2>&1; then
  TOML_VALIDATOR=(ruff check --config "$REPO_ROOT/.ruff.toml" --show-settings
    "$REPO_ROOT/scripts/check_pii.py")
else
  # Hosted shell-test runners do not install Ruff, but use Python 3.11+.
  TOML_VALIDATOR=(python3 -c
    "import tomllib; tomllib.load(open('$REPO_ROOT/.ruff.toml', 'rb'))")
fi

if "${TOML_VALIDATOR[@]}" >/dev/null 2>&1; then
  pass "3.x .ruff.toml is valid TOML"
else
  fail "3.x .ruff.toml is valid TOML" "no available validator could parse it"
fi

if {
  python3 - "$REPO_ROOT/.ruff.toml" "$REPO_ROOT" <<'PY'
import subprocess
import sys
import tomllib
from pathlib import Path

with open(sys.argv[1], "rb") as config_file:
    config = tomllib.load(config_file)

lint = config["lint"]
script_ignores = lint["per-file-ignores"]["scripts/**"]
repo_root = Path(sys.argv[2])
auditor = repo_root / "scripts/audit-runner-workflows.py"
n999_files = [
    repo_root / path
    for path in subprocess.check_output(
        ["git", "-C", repo_root, "ls-files", "*.py"], text=True
    ).splitlines()
    if "# ruff: noqa:" in (repo_root / path).read_text(encoding="utf-8")
    and "N999" in next(
        line
        for line in (repo_root / path).read_text(encoding="utf-8").splitlines()
        if line.startswith("# ruff: noqa:")
    )
]
raise SystemExit(
    0
    if "N999" not in script_ignores
    and "N999" not in lint["ignore"]
    and n999_files == [auditor]
    else 1
)
PY
}; then
  pass "3.1 only the canonical hyphenated auditor is exempt from N999"
else
  fail "3.1 only the canonical hyphenated auditor is exempt from N999" \
    "audit-runner-workflows.py must carry the file-level N999 exemption without broad suppression"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 4: .ruff.toml is self-contained (no dead extend references)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 4: .ruff.toml self-contained ==="

# Test 4.1: .ruff.toml must not reference a non-existent file via `extend`.
# It is synced downstream verbatim, so a missing target would break lint in
# every governed repo.
EXTEND_TARGET=$(sed -nE 's/^extend[[:space:]]*=[[:space:]]*"([^"]+)"/\1/p' "$REPO_ROOT/.ruff.toml")
if [ -z "$EXTEND_TARGET" ]; then
  pass "4.x .ruff.toml has no extend directive"
elif [ -f "$REPO_ROOT/$EXTEND_TARGET" ]; then
  pass "4.x .ruff.toml extend target '$EXTEND_TARGET' exists"
else
  fail "4.x .ruff.toml extend target '$EXTEND_TARGET' exists" "file not found in repo root"
fi

# Test 4.3: ruff can actually run against .ruff.toml end-to-end on an empty
# directory. Exercises config load, including all extend chains and lint rule
# tables. A missing extend target surfaces here as a runtime error (unlike
# --help which short-circuits before config resolution).
if command -v ruff >/dev/null 2>&1; then
  EMPTY=$(mktemp -d)
  # shellcheck disable=SC2064  # $EMPTY is set locally above and intentional
  trap "rm -rf '$EMPTY'" EXIT
  if (cd "$REPO_ROOT" && ruff check --config "$REPO_ROOT/.ruff.toml" "$EMPTY" >/dev/null 2>&1); then
    pass "4.3 ruff check --config .ruff.toml runs cleanly end-to-end"
  else
    fail "4.3 ruff check --config .ruff.toml runs cleanly end-to-end" "ruff exited non-zero on an empty dir"
  fi
else
  echo "  SKIP: ruff CLI not installed in this environment"
fi

# The managed validator is linted under downstream profiles that may not
# enable BLE001. Its CLI must catch expected input/I/O errors without an
# inline BLE suppression that becomes an RUF100 unused-noqa failure.
if {
  python3 - "$REPO_ROOT/scripts/workflow_security_validator.py" <<'PY'
import ast
import sys

source = open(sys.argv[1], encoding="utf-8").read()
module = ast.parse(source)
main = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "main")
handlers = [node for node in ast.walk(main) if isinstance(node, ast.ExceptHandler)]
expected = {"OSError", "ValueError"}
actual = {
    item.id
    for handler in handlers
    if isinstance(handler.type, ast.Tuple)
    for item in handler.type.elts
    if isinstance(item, ast.Name)
}
has_inline_portability_suppression = any(
    marker in source for marker in ("noqa: BLE001", "noqa: TRY301")
)
has_downstream_lint_contract = all(
    marker in source
    for marker in (
        "# ruff: noqa: ANN001, ANN201, D101, D103, EM101, EM102, RUF100, TRY003",
        "# pylint: disable=invalid-name,too-many-branches,broad-exception-caught,import-error",
        "# fmt: off",
    )
)
raise SystemExit(
    0
    if actual == expected
    and not has_inline_portability_suppression
    and has_downstream_lint_contract
    else 1
)
PY
}; then
  pass "4.4 validator carries portable downstream lint and exception contracts"
else
  fail "4.4 validator carries portable downstream lint and exception contracts" \
    "expected exact exceptions, no inline BLE001 suppression, and Ruff/Pylint/format guards"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 5: .codespellrc skip patterns cover expected noise sources
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5: .codespellrc skip coverage ==="

CODESPELL_SKIP=$(awk -F= '/^skip[[:space:]]*=/{sub(/^[^=]*=/,""); print}' "$REPO_ROOT/.codespellrc" | tr -d ' ')

# Each pattern below is a real noise source we observed when auditing xcsh:
# vendored/ holds forks like brush-core-vendored (bash parser fork)
# *-vendored* catches hyphenated vendored crates (brush-core-vendored, etc.)
# */gen/* catches protobuf/codegen output (packages/*/gen/*.ts)
# fixtures/ holds test snapshots with intentional misspellings
# *.min.js is minified vendor JS copied into the tree
# *.jsonl is session-fixture prose
# *.b64.js is base64-encoded vendored content
for pat in 'vendored' '*-vendored*' '*/gen/*' 'fixtures' '*.min.js' '*.jsonl' '*.b64.js'; do
  if echo "$CODESPELL_SKIP" | grep -qF "$pat"; then
    pass "5.x .codespellrc skip contains '$pat'"
  else
    fail "5.x .codespellrc skip contains '$pat'" "not in skip list"
  fi
done

# Domain-specific words that would otherwise noise-out the audit:
# Rust identifier fragments from xcsh (ForIn, ser, anc, Statics)
# Legitimate English (invokable) and common test-fixture strings (doesnt, takin)
# Upstream-misspelled F5 Distributed Cloud API identifiers that must reach the
# wire verbatim (checkin, blocked_sevice), plus the upstream FRR output typo
# Capabilty. These cannot be corrected without changing the API or falsifying
# captured evidence.
for word in doesnt forin invokable takin defaul ser anc checkin sevice capabilty cros doub; do
  if grep -qE "(^|[=,])${word}([,]|$)" "$REPO_ROOT/.codespellrc"; then
    pass "5.x .codespellrc ignore-words-list contains '$word'"
  else
    fail "5.x .codespellrc ignore-words-list contains '$word'" "not whitelisted"
  fi
done

if command -v codespell >/dev/null 2>&1; then
  if printf '%s\n' 'Graceful Restart Capabilty: advertised' |
    codespell --config "$REPO_ROOT/.codespellrc" - >/dev/null 2>&1; then
    pass "5.x verbatim FRR Capabilty output passes codespell"
  else
    fail "5.x verbatim FRR Capabilty output passes codespell" "upstream output rejected"
  fi
else
  echo "  SKIP: codespell CLI not installed in this environment"
fi

# pre-commit passes explicit paths, bypassing .codespellrc's skip list. Its
# hook-level regex must filter generated artifacts, translated docs, root
# translated READMEs, and translated source catalogs while leaving authored
# English docs and i18n implementation code checked.
CODESPELL_EXCLUDE=$(awk '
  /- id: codespell$/ { in_codespell = 1; next }
  in_codespell && /exclude:/ { sub(/^[^:]*:[[:space:]]*/, ""); print; exit }
' "$REPO_ROOT/.pre-commit-config.yaml")

for path in dist/index.js build/output.js release/bundle.js vendor/library.js plugins/example/dist/runtime.js packages/example/build/output.js modules/example/release/bundle.js plugins/example/vendor/library.js docs/fr/guide.md README.de.md README.zh-tw.md src/i18n/mega-menu-translations.ts research/benchmarks/uat-matrix/corpora/i18n.yaml; do
  if [[ "$path" =~ $CODESPELL_EXCLUDE ]]; then
    pass "5.x codespell pre-commit excludes '$path'"
  else
    fail "5.x codespell pre-commit excludes '$path'" "not matched by hook exclude regex"
  fi
done

for path in README.md docs/en/guide.md src/i18n/translator.ts plugins/example/src/runtime.ts plugins/distribution/src/index.ts packages/rebuild/output.js modules/released/source.js plugins/vendor-tools/source.js; do
  if [[ "$path" =~ $CODESPELL_EXCLUDE ]]; then
    fail "5.x codespell pre-commit checks '$path'" "unexpectedly matched by hook exclude regex"
  else
    pass "5.x codespell pre-commit checks '$path'"
  fi
done

# The selection fix must keep the actual checker effective for authored prose.
# Split the synthetic error so this regression source itself has clean spelling.
CODESPELL_SCOPE_TMP=$(mktemp -d)
printf 'This is correct prose.\n' >"$CODESPELL_SCOPE_TMP/source.md"
if codespell "$CODESPELL_SCOPE_TMP/source.md" >/dev/null 2>&1; then
  pass "5.x codespell accepts correct authored prose"
else
  fail "5.x codespell accepts correct authored prose" "actual checker failed"
fi
printf 'This is %s%s error.\n' t eh >"$CODESPELL_SCOPE_TMP/source.md"
if codespell "$CODESPELL_SCOPE_TMP/source.md" >/dev/null 2>&1; then
  fail "5.x codespell rejects incorrect authored prose" "actual checker accepted an error"
elif [ "$?" -eq 65 ]; then
  pass "5.x codespell rejects incorrect authored prose"
else
  fail "5.x codespell rejects incorrect authored prose" "actual checker failed for another reason"
fi
rm -rf "$CODESPELL_SCOPE_TMP"

# Real checker regressions need an explicitly provisioned isolated CLI in CI.
if {
  python3 - "$SUPER_LINTER_WORKFLOW" <<'PYTOOLS'
import sys
import yaml

workflow = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
steps = workflow["jobs"]["shell-unit-tests"]["steps"]
names = [step.get("name") for step in steps]
setup = steps[names.index("Install linter configuration test tools")]
assert setup["if"] == "hashFiles('tests/test-linter-configs.sh') != ''"
assert names.index(setup["name"]) < names.index("Run linter-configs test")
assert setup["env"] == {
    "LINTER_CONFIG_TOOLS": "${{ runner.temp }}/linter-config-tools"
}
assert setup["run"].splitlines() == [
    'python3 -m venv "$LINTER_CONFIG_TOOLS"',
    '"$LINTER_CONFIG_TOOLS/bin/python" -m pip install --only-binary=codespell codespell==2.4.3 PyYAML==6.0.3',
    "printf '%s\\n' \"$LINTER_CONFIG_TOOLS/bin\" >> \"$GITHUB_PATH\"",
]
PYTOOLS
}; then
  pass "5.x linter checker dependencies are isolated and installed before regressions"
else
  fail "5.x linter checker dependencies are isolated and installed before regressions" \
    "the guarded CI test environment must provide the pinned real checker"
fi

# Markdown parser fixtures intentionally exercise syntax that the published
# documentation style rejects. Linting or autofixing them destroys parser
# coverage, so the hook must exclude only that behavior-sensitive fixture tree.
MARKDOWNLINT_EXCLUDE=$(awk '
  /- id: markdownlint$/ { in_markdownlint = 1; next }
  in_markdownlint && /exclude:/ { sub(/^[^:]*:[[:space:]]*/, ""); print; exit }
' "$REPO_ROOT/.pre-commit-config.yaml")

for path in packages/chat-ui/test/markdown/fixtures/emphasis.md packages/chat-ui/test/markdown/fixtures/headings.md; do
  if [[ "$path" =~ $MARKDOWNLINT_EXCLUDE ]]; then
    pass "5.x markdownlint preserves '$path'"
  else
    fail "5.x markdownlint preserves '$path'" "not matched by hook exclude regex"
  fi
done

for path in README.md packages/chat-ui/src/markdown.ts; do
  if [[ "$path" =~ $MARKDOWNLINT_EXCLUDE ]]; then
    fail "5.x markdownlint checks '$path'" "unexpectedly matched by hook exclude regex"
  else
    pass "5.x markdownlint checks '$path'"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 7c: excluded_required_contexts entries must use the fully-
#             qualified "workflow / job" form that matches the actual
#             `contexts` list in branch protection
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 7c: excluded_required_contexts uses qualified names ==="

# GitHub reports required status checks as "<workflow>/<job>", e.g.
# "lint / Lint Code Base" (not "Lint Code Base"). Set subtraction in
# enforce-repo-settings.yml is exact-match, so bare job names never match
# the `contexts` array and the exclusion silently no-ops.
# Every entry in excluded_required_contexts MUST therefore appear in the
# base `required_status_checks.contexts` list verbatim, OR in
# `additional_contexts` (the only other source of contexts).
BASE_CTX=$(jq -c '.branch_protection[0].required_status_checks.contexts // []' "$REPO_SETTINGS")
MISSING=""
while IFS= read -r entry; do
  [ -z "$entry" ] && continue
  if ! echo "$BASE_CTX" | jq -e --arg e "$entry" 'index($e) != null' >/dev/null; then
    REPO=$(jq -r --arg e "$entry" '.repo_overrides | to_entries[] | select(.value.excluded_required_contexts // [] | index($e)) | .key' "$REPO_SETTINGS" | head -1)
    ADDITIONAL=$(jq -c --arg r "$REPO" '.repo_overrides[$r].additional_contexts // []' "$REPO_SETTINGS")
    if ! echo "$ADDITIONAL" | jq -e --arg e "$entry" 'index($e) != null' >/dev/null; then
      MISSING="${MISSING}  - ${entry} (in repo_overrides.${REPO})\n"
    fi
  fi
done < <(jq -r '.repo_overrides | to_entries[] | .value.excluded_required_contexts // [] | .[]' "$REPO_SETTINGS")

if [ -z "$MISSING" ]; then
  pass "7c.1 every excluded_required_contexts entry matches a real context"
else
  fail "7c.1 every excluded_required_contexts entry matches a real context" \
    "unmatched:\n$MISSING"
fi

XCSH_CONTEXTS=$(jq -c '.repo_overrides.xcsh.additional_contexts // []' "$REPO_SETTINGS")
if echo "$XCSH_CONTEXTS" | jq -e 'index("pii-guard") == null' >/dev/null; then
  pass "7c.2 xcsh does not retain the legacy pii-guard requirement"
else
  fail "7c.2 xcsh does not retain the legacy pii-guard requirement" \
    "pii-guard remains in xcsh additional_contexts"
fi

if echo "$XCSH_CONTEXTS" | jq -e 'index("container-test") == null' >/dev/null; then
  pass "7c.3 xcsh does not retain the legacy container-test requirement"
else
  fail "7c.3 xcsh does not retain the legacy container-test requirement" \
    "container-test remains in xcsh additional_contexts"
fi

API_SPECS_CONTEXTS=$(jq -c '.repo_overrides["api-specs"].additional_contexts // []' "$REPO_SETTINGS")
if echo "$API_SPECS_CONTEXTS" | jq -e 'index("Python test suite") != null' >/dev/null; then
  pass "7c.4 api-specs requires the Python test suite"
else
  fail "7c.4 api-specs requires the Python test suite" \
    "Python test suite is not in api-specs additional_contexts"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 7d: additional_contexts must name checks that ALWAYS run
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 7d: additional_contexts name unconditional checks ==="

# What actually deadlocks a required check is a *workflow* that never starts, not a
# *job* that skips. GitHub's documented behaviour, which decides this list:
#
#   "Successful check statuses are success, skipped, and neutral."
#   "If a job within a workflow is skipped due to a conditional, it will report its
#    status as 'Success'."
#   "If a workflow is skipped due to path filtering, branch filtering or a commit
#    message, then checks associated with that workflow will remain in a 'Pending'
#    state. A pull request that requires those checks to be successful will be
#    blocked from merging."
#   — docs.github.com, "Troubleshooting required status checks"
#
# So a job-level `if:` is safe to require: when it skips, it reports success and the
# pull request merges. Only a workflow-level filter leaves the context pending.
#
# What this section cannot do, stated plainly so a green result is not mistaken for
# coverage: it rejects names it was told about. The workflows live in independently
# changing repositories, so a rename, a typo, or a newly added workflow-level filter
# passes here and then enforce-repo-settings installs a context that never reports.
# `scripts/verify-required-contexts.sh` closes that gap by asking GitHub which checks
# real pull requests actually reported, and is the check docs-control#862 asks for:
# "verified by opening a throwaway PR per repo and confirming the check actually
# blocks, not by reading the config back." Run it when changing this config.
#
# This list is therefore workflow-filtered contexts only. Both live in
# terraform-provider-xcsh's acc-tests.yml:
#
#   on:
#     pull_request:
#       branches: [main]
#       paths:
#         - 'internal/provider/**'
#         - 'internal/client/**'
#         ...
#
#   Mock Tests (Parallel), Test Summary
#     Neither reports on a pull request touching nothing under those paths — a
#     docs-only or CI-only change, for instance. Test Summary even carries
#     `if: always()`, which looks maximally safe and is irrelevant: the workflow
#     never starts, so the job never exists. Requiring either blocks every PR
#     outside those paths, permanently.
#
# Constitution Check and Contract-diff gate were previously listed here and have
# been removed. Both are ordinary jobs with a job-level `if:` in workflows that
# trigger on every pull request to main (ci.yml and tests.yml respectively, neither
# paths-filtered — verified against those repositories). They report success when
# they skip, so requiring them is safe, and both are now required: each had already
# caught a real defect that merged anyway (#1400, #1153). Keeping them out of the
# required set was the very gap #862 exists to close.
SKIPPABLE="Mock Tests (Parallel)
Test Summary"
WRONGLY_REQUIRED=""
while IFS= read -r name; do
  [ -z "$name" ] && continue
  if jq -e --arg n "$name" \
    '[.repo_overrides[] | .additional_contexts // [] | .[]] | index($n) != null' \
    "$REPO_SETTINGS" >/dev/null; then
    WRONGLY_REQUIRED="${WRONGLY_REQUIRED}  - ${name}\n"
  fi
done < <(printf '%s\n' "$SKIPPABLE")

if [ -z "$WRONGLY_REQUIRED" ]; then
  pass "7d.1 no additional_contexts entry names a job that can skip"
else
  fail "7d.1 no additional_contexts entry names a job that can skip" \
    "these jobs carry a branch condition and would block forever:\n$WRONGLY_REQUIRED"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 7e: the uniform shell-test job gates every governed PR
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 7e: uniform shell-test required context ==="

if echo "$BASE_CTX" | jq -e 'index("lint / Shell Unit Tests") != null' >/dev/null; then
  pass "7e.1 downstream branch protection requires Shell Unit Tests"
else
  fail "7e.1 downstream branch protection requires Shell Unit Tests" \
    "lint / Shell Unit Tests is absent from the base contexts"
fi

SELF_CTX=$(jq -c \
  '.branch_protection[0].required_status_checks.self_contexts // []' \
  "$REPO_SETTINGS")
if echo "$SELF_CTX" | jq -e 'index("Shell Unit Tests") != null' >/dev/null; then
  pass "7e.2 docs-control branch protection requires Shell Unit Tests"
else
  fail "7e.2 docs-control branch protection requires Shell Unit Tests" \
    "Shell Unit Tests is absent from self_contexts"
fi

MULTI_CLOUD_NETWORKING_CONTEXTS=$(jq -c '.repo_overrides["multi-cloud-networking"].additional_contexts // []' "$REPO_SETTINGS")
if echo "$MULTI_CLOUD_NETWORKING_CONTEXTS" | jq -e 'index("lint / Shell Unit Tests") == null' >/dev/null; then
  pass "7e.3 multi-cloud-networking does not duplicate the uniform base context"
else
  fail "7e.3 multi-cloud-networking does not duplicate the uniform base context" \
    "remove the obsolete multi-cloud-networking-only Shell Unit Tests override"
fi

REQUIRED_CONTEXT_VERIFIER="$REPO_ROOT/scripts/verify-required-contexts.sh"
if grep -qF 'downstream-repos.json' "$REQUIRED_CONTEXT_VERIFIER"; then
  pass "7e.4 live verification covers the complete governed fleet"
else
  fail "7e.4 live verification covers the complete governed fleet" \
    "verify-required-contexts.sh still checks only repository overrides"
fi

if grep -qF 'required_status_checks.contexts' "$REQUIRED_CONTEXT_VERIFIER"; then
  pass "7e.5 live verification includes uniform base contexts"
else
  fail "7e.5 live verification includes uniform base contexts" \
    "verify-required-contexts.sh ignores the base required contexts"
fi

XCSH_EXCLUDED=$(jq -c '.repo_overrides.xcsh.excluded_required_contexts // []' \
  "$REPO_SETTINGS")
if echo "$XCSH_EXCLUDED" | jq -e \
  'index("lint / Lint Code Base") == null and
   index("lint / Shell Unit Tests") == null' >/dev/null; then
  pass "7e.6 xcsh requires both Super-Linter contexts"
else
  fail "7e.6 xcsh requires both Super-Linter contexts" \
    "remove the stale xcsh exclusions for Lint Code Base and Shell Unit Tests"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 5e: super-linter disables validators not applicable to the
#             ecosystem's language mix (TS/Rust/Python/Markdown/Astro)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5e: super-linter VALIDATE_* disables ==="

SL_YML="$REPO_ROOT/.github/workflows/super-linter.yml"
WORKFLOW_CALL_BLOCK=$(awk '/^[[:space:]]+workflow_call:/,/^permissions:/' "$SL_YML")

if printf '%s' "$WORKFLOW_CALL_BLOCK" | grep -qE '^[[:space:]]+rust_edition:' &&
  printf '%s' "$WORKFLOW_CALL_BLOCK" | grep -qE '^[[:space:]]+default:[[:space:]]+"2021"'; then
  pass "5e.1 reusable workflow declares a Rust edition input with the fleet default"
else
  fail "5e.1 reusable workflow declares a Rust edition input with the fleet default" \
    "workflow_call.rust_edition must default to edition 2021"
fi

if [ "$(grep -F "runs-on:" "$SL_YML" | grep -Fc "|| inputs.socketless_runner_label || 'ubuntu-latest' }}")" -eq 2 ] &&
  [ "$(grep -F "runs-on:" "$SL_YML" | grep -Fc "|| inputs.container_build_runner_label || 'ubuntu-24.04' }}")" -eq 1 ] &&
  ! grep -Fq 'fromJSON(format(' "$SL_YML"; then
  pass "5e.1a direct governance lint defaults to hosted runners"
else
  fail "5e.1a direct governance lint defaults to hosted runners" \
    "default the three credential-free jobs to exact hosted runner labels"
fi

RUST_EDITION_STEP=$(awk '/- name: Validate Rust edition input/,/- name: Run Super-Linter/' "$SL_YML")
if printf '%s' "$RUST_EDITION_STEP" | grep -q 'none|2018|2021|2024' &&
  printf '%s' "$RUST_EDITION_STEP" | grep -qE '^[[:space:]]*exit 1$'; then
  pass "5e.2 invalid Rust editions fail closed"
else
  fail "5e.2 invalid Rust editions fail closed" \
    "the workflow must reject every value except none, 2018, 2021, or 2024"
fi

if printf '%s' "$RUST_EDITION_STEP" | grep -Fq 'for edition in 2015 2018 2021 2024; do' &&
  printf '%s' "$RUST_EDITION_STEP" | grep -Fq 'if [ "$RUST_EDITION" != "$edition" ]; then' &&
  printf '%s' "$RUST_EDITION_STEP" | grep -Fq \
    'echo "VALIDATE_RUST_${edition}=false" >> "$GITHUB_ENV"'; then
  pass "5e.3 non-selected Rust editions are exported as exclusions"
else
  fail "5e.3 non-selected Rust editions are exported as exclusions" \
    "the input step must disable every Rust validator except the selected edition"
fi

if grep -qE '^[[:space:]]*VALIDATE_RUST_[0-9]+:' "$SL_YML"; then
  fail "5e.4 the Super-Linter env does not mix include and exclude modes" \
    "Rust validator keys belong in GITHUB_ENV, not the static action env"
else
  pass "5e.4 the Super-Linter env does not mix include and exclude modes"
fi

if grep -qE \
  '^[[:space:]]*GITHUB_ACTIONS_CONFIG_FILE:[[:space:]]+\.github/actionlint\.yaml$' \
  "$SL_YML"; then
  pass "5e.4a Super-Linter actionlint loads the governed custom-runner labels"
else
  fail "5e.4a Super-Linter actionlint loads the governed custom-runner labels" \
    "GITHUB_ACTIONS_CONFIG_FILE must select .github/actionlint.yaml"
fi

if grep -qF 'install the same pinned version on hosted runners' "$SL_YML" &&
  grep -qF 'ACTIONLINT_VERSION: v1.7.12' "$SL_YML" &&
  grep -qF 'go install "github.com/rhysd/actionlint/cmd/actionlint@${ACTIONLINT_VERSION}"' "$SL_YML" &&
  grep -qF 'actionlint -config-file .github/actionlint.yaml' "$SL_YML" &&
  ! grep -qF 'rhysd/actionlint@' "$SL_YML" &&
  ! grep -qF -- '--volume "$GITHUB_WORKSPACE:/repo:ro"' "$SL_YML" &&
  grep -qE '^[[:space:]]*VALIDATE_GITHUB_ACTIONS:[[:space:]]+false$' "$SL_YML"; then
  pass "5e.4b actionlint runs natively outside Super-Linter"
else
  fail "5e.4b actionlint runs natively outside Super-Linter" \
    "the native runner actionlint must replace the retired Docker action"
fi

# Each entry below is an explicit "not relevant" decision captured with
# its rationale in the workflow comment. Removing a disable re-introduces
# a full audit surface for that validator on every governed repo.
for v in POWERSHELL HTML CPP DOCKERFILE_HADOLINT BASH_EXEC EDITORCONFIG PROTOBUF; do
  if grep -qE "^[[:space:]]*VALIDATE_${v}:[[:space:]]+false" "$SL_YML"; then
    pass "5e.x super-linter disables VALIDATE_${v}"
  else
    fail "5e.x super-linter disables VALIDATE_${v}" "not set to false"
  fi
done

if printf '%s' "$WORKFLOW_CALL_BLOCK" |
  grep -qE '^[[:space:]]+classify_xc_minimum_configs:' &&
  printf '%s' "$WORKFLOW_CALL_BLOCK" |
  grep -A4 'classify_xc_minimum_configs:' |
  grep -qE '^[[:space:]]+type:[[:space:]]+boolean$' &&
  printf '%s' "$WORKFLOW_CALL_BLOCK" |
  grep -A5 'classify_xc_minimum_configs:' |
  grep -qE '^[[:space:]]+default:[[:space:]]+false$'; then
  pass "5e.5 reusable workflow declares fail-closed XC YAML classification"
else
  fail "5e.5 reusable workflow declares fail-closed XC YAML classification" \
    "the boolean input must default to false"
fi

KUBECONFORM_OPTIONS=$(grep -E \
  '^[[:space:]]*KUBERNETES_KUBECONFORM_OPTIONS:' "$SL_YML" || true)
if printf '%s' "$KUBECONFORM_OPTIONS" |
  grep -Fq "inputs.classify_xc_minimum_configs && '-ignore-filename-pattern=tools/minimum-configs/' || ''"; then
  pass "5e.6 XC classification affects only Kubeconform's filename set"
else
  fail "5e.6 XC classification affects only Kubeconform's filename set" \
    "the fixed minimum-config path must be routed through KUBERNETES_KUBECONFORM_OPTIONS"
fi

KUBECONFORM_ARGUMENT=$(printf '%s\n' "$KUBECONFORM_OPTIONS" |
  sed -nE "s/.*&& '([^']+)' \\|\\| ''.*/\\1/p")
if [ -z "$KUBECONFORM_ARGUMENT" ]; then
  fail "5e.6a Kubeconform options survive Super-Linter's shell reparse" \
    "could not extract the enabled Kubeconform argument"
elif bash -c \
  'expected="$1"; shift; set -- kubeconform '"$KUBECONFORM_ARGUMENT"'; [ "$#" -eq 2 ] && [ "$2" = "$expected" ]' \
  bash "$KUBECONFORM_ARGUMENT" 2>/dev/null; then
  pass "5e.6a Kubeconform options survive Super-Linter's shell reparse"
else
  fail "5e.6a Kubeconform options survive Super-Linter's shell reparse" \
    "the argument is not one shell-safe word after bash -c reparsing"
fi

FILTER_REGEX=$(grep -E '^[[:space:]]*FILTER_REGEX_EXCLUDE:' "$SL_YML" | head -1)
if ! printf '%s' "$FILTER_REGEX" | grep -Fq 'tools/minimum-configs'; then
  pass "5e.7 XC minimum configs remain visible to non-Kubernetes validators"
else
  fail "5e.7 XC minimum configs remain visible to non-Kubernetes validators" \
    "the global filter must not exclude the F5 XC YAML sources"
fi

if ! grep -qE \
  '^[[:space:]]*VALIDATE_KUBERNETES_KUBECONFORM:[[:space:]]+false' "$SL_YML" &&
  ! printf '%s' "$KUBECONFORM_OPTIONS" | grep -Fq 'ignore-missing-schemas'; then
  pass "5e.8 Kubeconform remains fail-closed for Kubernetes manifests"
else
  fail "5e.8 Kubeconform remains fail-closed for Kubernetes manifests" \
    "do not disable Kubeconform or allow missing Kubernetes schemas"
fi

MANAGED_LINT_CALLER="$REPO_ROOT/workflows/super-linter.yml"
if python3 - "$MANAGED_LINT_CALLER" <<'PYTHON'
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as source:
    jobs = yaml.safe_load(source)["jobs"]
expected = "$" + "{{ github.repository == 'f5-sales-demo/terraform-provider-xcsh' }}"
assert all(jobs[name]["with"]["classify_xc_minimum_configs"] == expected for name in ("lint", "lint-xcsh"))
PYTHON
then
  pass "5e.9 managed caller enables classification only for the provider"
else
  fail "5e.9 managed caller enables classification only for the provider" \
    "the exact repository predicate must supply the reusable-workflow input"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 5f: run the canonical repo-hygiene gate so a PR cannot bypass the
#             gate by changing or deleting the repository copy.
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5f: repo-hygiene gate trust boundary ==="

HYG_STEP=$(awk '/- name: Check repository hygiene/,/- name: Check for hardcoded locale lists/' "$SL_YML")
LOCALE_STEP=$(awk '/- name: Check for hardcoded locale lists/,/^      - name: Setup Biome/' "$SL_YML")

if [ -n "$HYG_STEP" ]; then
  pass "5f.1 repo-hygiene step is present in the lint job"
else
  fail "5f.1 repo-hygiene step is present in the lint job" "step not found"
fi

if printf '%s' "$HYG_STEP" | grep -qE 'git -C "\$gov_dir" show "\$\{canonical_sha\}:\$\{script\}"' &&
  ! printf '%s' "$HYG_STEP" | grep -qE 'git show "origin/\$\{branch\}:\$\{script\}"'; then
  pass "5f.2 repo-hygiene runs the canonical copy, not this repo's"
else
  fail "5f.2 repo-hygiene runs the canonical copy, not this repo's" \
    "a sync target's copy can lag docs-control and deadlock the PR that would fix it (#815)"
fi

if printf '%s' "$HYG_STEP" | grep -qE '^[[:space:]]*run: bash scripts/check-repo-hygiene\.sh[[:space:]]*$'; then
  fail "5f.3 does not execute the PR head's copy" "step runs the head working-copy script directly"
else
  pass "5f.3 does not execute the PR head's copy"
fi

if printf '%s' "$HYG_STEP" | grep -q "hashFiles('scripts/check-repo-hygiene.sh')"; then
  fail "5f.4 enforcement cannot be skipped by deleting the file" "step is gated on the head's copy"
else
  pass "5f.4 enforcement cannot be skipped by deleting the file"
fi

# Every governed script the lint job executes must come from CANONICAL governance,
# never from the pull request head and never from this repo's possibly-stale copy,
# and must not be skippable by deleting the file. Whether a script applies here is
# still decided by the default branch carrying it, so skip_files keeps working.
if [ -n "$LOCALE_STEP" ]; then
  pass "5f.5 locale-lint step is present in the lint job"
else
  fail "5f.5 locale-lint step is present in the lint job" "step not found"
fi

if printf '%s' "$LOCALE_STEP" | grep -qE 'git -C "\$gov_dir" show "\$\{canonical_sha\}:\$\{script\}"' &&
  ! printf '%s' "$LOCALE_STEP" | grep -qE 'git show "origin/\$\{branch\}:\$\{script\}"'; then
  pass "5f.6 locale-lint runs the canonical copy, not this repo's"
else
  fail "5f.6 locale-lint runs the canonical copy, not this repo's" \
    "a sync target's copy can lag docs-control and deadlock the PR that would fix it (#815)"
fi

if printf '%s' "$LOCALE_STEP" | grep -qE '^[[:space:]]*run: bash scripts/locale-lint\.sh[[:space:]]*$'; then
  fail "5f.7 locale-lint does not execute the head's copy" "step runs the head working-copy script"
else
  pass "5f.7 locale-lint does not execute the head's copy"
fi

if printf '%s' "$LOCALE_STEP" | grep -q "hashFiles('scripts/locale-lint.sh')"; then
  fail "5f.8 locale-lint enforcement cannot be skipped by deleting the file" "gated on the head's copy"
else
  pass "5f.8 locale-lint enforcement cannot be skipped by deleting the file"
fi

# The skip_files opt-out is expressed by the repo not carrying the script at all, so
# the presence check against the default branch must remain. Sourcing canonical
# unconditionally would start enforcing locale-lint in terraform-provider-xcsh, which
# deliberately opted out.
for pair in "5f.9:HYG:check-repo-hygiene.sh" "5f.10:LOC:locale-lint.sh"; do
  num=${pair%%:*}
  rest=${pair#*:}
  which=${rest%%:*}
  name=${rest##*:}
  if [ "$which" = "HYG" ]; then step="$HYG_STEP"; else step="$LOCALE_STEP"; fi
  if printf '%s' "$step" | grep -Fq 'git cat-file -e "${baseline}:${script}"'; then
    pass "${num} ${name} keeps the default-branch presence gate (skip_files opt-out)"
  else
    fail "${num} ${name} keeps the default-branch presence gate (skip_files opt-out)" \
      "without it, repos that opted out would start being enforced"
  fi
done

# A shallow governance fetch belongs in runner scratch, and the trust job
# supplies the same expected SHA to both consumers.
if python3 - "$SL_YML" <<'PYGOV'
import pathlib
import sys

import yaml

jobs = yaml.safe_load(pathlib.Path(sys.argv[1]).read_text())["jobs"]
gate = jobs["trust-gate"]
assert gate["outputs"]["governance_sha"] == "${{ steps.governance.outputs.sha }}"
resolve = next(step for step in gate["steps"] if step.get("id") == "governance")
assert resolve["continue-on-error"] is True  # Missing SHA must fail the required checks.
for job in (jobs["lint"], jobs["shell-unit-tests"]):
    assert job["needs"] == "trust-gate"
    fetch = next(step for step in job["steps"] if step.get("name") == "Fetch exact governance revision")
    assert fetch["env"]["EXPECTED_GOVERNANCE_SHA"] == "${{ needs.trust-gate.outputs.governance_sha }}"
    assert 'mktemp -d "$RUNNER_TEMP/governance.' in fetch["run"]
    assert 'git -C "$gov_dir" fetch' in fetch["run"]
    assert '"$GOVERNANCE_REMOTE" "$EXPECTED_GOVERNANCE_SHA"' in fetch["run"]
    assert 'Cannot fetch resolved governance' in fetch["run"]
    assert fetch["run"].endswith("exit 1\n")
    assert fetch["id"] == "governance_fetch"
    assert '"$GITHUB_OUTPUT"' in fetch["run"] and "GITHUB_ENV" not in fetch["run"]
    cleanup = next(step for step in job["steps"] if step.get("name") == "Remove governance scratch")
    assert cleanup["env"]["GOVERNANCE_DIR"] == "${{ steps.governance_fetch.outputs.directory }}"
    assert '"$RUNNER_TEMP"/governance.????????' in cleanup["run"]
PYGOV
then
  pass "5f.11 governance fetch is isolated, exact and fail-closed in both jobs"
else
  fail "5f.11 governance fetch is isolated, exact and fail-closed in both jobs" \
    "both consumers must use the resolved SHA without touching the checkout"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 6: zizmor audits are unsuppressed and fail on every finding
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 6: unsuppressed zizmor coverage ==="

if python3 -c "
import sys, yaml
with open('$REPO_ROOT/zizmor.yaml') as f:
  cfg = yaml.safe_load(f)
sys.exit(0 if cfg.get('rules') == {} else 1)
" 2>/dev/null; then
  pass "6.1 zizmor.yaml disables and ignores no audits"
else
  fail "6.1 zizmor.yaml disables and ignores no audits" "rules must be an empty map"
fi

if grep -R -Fq 'zizmor: ignore' \
  "$REPO_ROOT/.github/workflows" "$REPO_ROOT/workflows"; then
  fail "6.2 workflows contain no inline zizmor ignores" "remove the ignore and fix its finding"
else
  pass "6.2 workflows contain no inline zizmor ignores"
fi

ZIZMOR_GATE="$REPO_ROOT/workflows/workflow-security-audit.yml"
for required in \
  '--no-config' \
  '--no-ignores' \
  '--persona=auditor' \
  '.github/workflows/' \
  'workflows/*.yml'; do
  if grep -Fq -- "$required" "$ZIZMOR_GATE"; then
    pass "6.3 audit gate contains '$required'"
  else
    fail "6.3 audit gate contains '$required'" "full unsuppressed coverage is required"
  fi
done

if grep -Eq '\|\|[[:space:]]*true|--min-severity' "$ZIZMOR_GATE"; then
  fail "6.4 audit gate fails on every finding" "found a swallowed or severity-filtered audit"
else
  pass "6.4 audit gate fails on every finding"
fi

ZIZMOR_RUN=$(
  python3 - "$ZIZMOR_GATE" <<'PY'
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as handle:
    workflow = yaml.safe_load(handle)
for step in workflow["jobs"]["audit"]["steps"]:
    if step.get("name") == "Reject every workflow security finding":
        print(step["run"])
        break
else:
    raise SystemExit("zizmor audit step not found")
PY
)
ZIZMOR_PYTHON=$(cat "$REPO_ROOT/.github/config/python-version")
ZIZMOR_TMP=$(mktemp -d /tmp/test-linter-configs-zizmor-XXXXXX)
mkdir -p "$ZIZMOR_TMP/bin" "$ZIZMOR_TMP/without/.github/workflows" \
  "$ZIZMOR_TMP/with/.github/workflows" "$ZIZMOR_TMP/with/workflows"
printf '%s\n' '#!/bin/sh' \
  'if [ "$1" = --version ]; then printf "zizmor 1.29.0\n"; exit 0; fi' \
  'printf "%s\\n" "$@" > "${ZIZMOR_ARGS:?}"' \
  'printf "[]\\n"' >"$ZIZMOR_TMP/bin/zizmor"
python_cache="$ZIZMOR_TMP/tool-cache/Python/$ZIZMOR_PYTHON"
mkdir -p "$python_cache/x64/bin"
touch "$python_cache/x64.complete"
cat >"$python_cache/x64/bin/python" <<'MOCK'
#!/bin/sh
case "$1" in
  -c) printf '%s 6.0.5\n' "${PYTHON_VERSION:?}" ;;
  scripts/workflow_security_validator.py | scripts/audit-runner-workflows.py)
    printf '%s\n' "$1" >>"${ZIZMOR_PYTHON_CALLS:?}"
    ;;
  *) exit 2 ;;
esac
MOCK
chmod +x "$ZIZMOR_TMP/bin/zizmor" "$python_cache/x64/bin/python"
touch "$ZIZMOR_TMP/with/workflows/source.yml"

(
  cd "$ZIZMOR_TMP/without"
  PATH="$ZIZMOR_TMP/bin:$PATH" ZIZMOR_ARGS="$ZIZMOR_TMP/without.args" AUDITED_REPOSITORY=f5-sales-demo/test \
    RUNNER_TOOL_CACHE="$ZIZMOR_TMP/tool-cache" RUNNER_ARCH=X64 PYTHON_VERSION="$ZIZMOR_PYTHON" \
    ZIZMOR_PYTHON_CALLS="$ZIZMOR_TMP/python.calls" \
    env -u BASH_ENV bash -euo pipefail -c "$ZIZMOR_RUN"
)
if grep -Fxq '.github/workflows/' "$ZIZMOR_TMP/without.args" &&
  ! grep -Fq 'workflows/*.yml' "$ZIZMOR_TMP/without.args"; then
  pass "6.5 audit omits an unmatched optional workflow-source glob"
else
  fail "6.5 audit omits an unmatched optional workflow-source glob" \
    "an absent workflows directory must not become a remote zizmor target"
fi

(
  cd "$ZIZMOR_TMP/with"
  PATH="$ZIZMOR_TMP/bin:$PATH" ZIZMOR_ARGS="$ZIZMOR_TMP/with.args" AUDITED_REPOSITORY=f5-sales-demo/test \
    RUNNER_TOOL_CACHE="$ZIZMOR_TMP/tool-cache" RUNNER_ARCH=X64 PYTHON_VERSION="$ZIZMOR_PYTHON" \
    ZIZMOR_PYTHON_CALLS="$ZIZMOR_TMP/python.calls" \
    env -u BASH_ENV bash -euo pipefail -c "$ZIZMOR_RUN"
)
if grep -Fxq '.github/workflows/' "$ZIZMOR_TMP/with.args" &&
  grep -Fxq 'workflows/source.yml' "$ZIZMOR_TMP/with.args"; then
  pass "6.6 audit includes optional workflow sources when present"
else
  fail "6.6 audit includes optional workflow sources when present" \
    "present canonical workflow sources must remain covered"
fi
if [ "$(grep -Fxc 'scripts/workflow_security_validator.py' "$ZIZMOR_TMP/python.calls")" = 2 ] &&
  [ "$(grep -Fxc 'scripts/audit-runner-workflows.py' "$ZIZMOR_TMP/python.calls")" = 2 ]; then
  pass "6.7 scheduled audit runs both validators with cached Python"
else
  fail "6.7 scheduled audit runs both validators with cached Python" \
    "both audit runs must invoke both validators from the pinned cache"
fi
rm -rf "$ZIZMOR_TMP"

# ════════════════════════════════════════════════════════════════════
# SECTION 5a: .jscpd.json guardrails — threshold + ignore patterns
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5a: .jscpd.json guardrails ==="

# Threshold is the duplication-percentage above which jscpd exits non-zero.
# 10% is the negotiated ecosystem default — fork repos (xcsh at 5.25%) and
# greenfield repos both fit under. Dropping below 5% would fail xcsh; going
# above 20% makes the rule toothless.
THRESHOLD=$(jq -r '.threshold // 0' "$REPO_ROOT/.jscpd.json")
if [ "$THRESHOLD" = "10" ]; then
  pass "5a.1 .jscpd.json threshold is 10%"
else
  fail "5a.1 .jscpd.json threshold is 10%" "got $THRESHOLD"
fi

# The ignore list must exclude generated / vendored / built output so
# clones in those directories do not inflate the rate.
for pat in '**/node_modules/**' '**/dist/**' '**/build/**' '**/vendor/**' '**/.github/workflows/**'; do
  if jq -e --arg p "$pat" '.ignore | index($p) != null' "$REPO_ROOT/.jscpd.json" >/dev/null; then
    pass "5a.x .jscpd.json ignore contains '$pat'"
  else
    fail "5a.x .jscpd.json ignore contains '$pat'" "not in ignore list"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 5b: .markdownlint.json rule disables match opinionated-rule
#             audit decisions (tech-docs convention)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5b: .markdownlint.json opinionated-rule disables ==="

# MD033 no-inline-html is the ONLY rule this configuration disables, and it is a
# genuine engineering requirement rather than a preference: MDX *is* JSX, so every
# component in every .mdx page is inline HTML to markdownlint. Measured across the
# fleet's English documentation: 67,167 violations, none of them fixable without
# abandoning MDX.
#
# The six rules that used to sit beside it here were re-enabled. Each had been
# disabled to avoid "hundreds of noise violations on fork/reference-style docs",
# which is a cost argument, not a requirement — and the measurements did not
# support it either. MD041 was justified as "Starlight frontmatter supplies the H1
# implicitly"; markdownlint already honours a frontmatter title, and the whole
# fleet had six violations.
if jq -e '.MD033 == false' "$REPO_ROOT/.markdownlint.json" >/dev/null; then
  pass "5b.x .markdownlint.json disables MD033"
else
  fail "5b.x .markdownlint.json disables MD033" "not set to false"
fi

# And nothing else. A new disable should have to argue for itself here rather than
# arrive quietly in a configuration diff.
disabled_count=$(jq '[to_entries[] | select(.value == false)] | length' "$REPO_ROOT/.markdownlint.json")
if [ "$disabled_count" -eq 1 ]; then
  pass "5b.x .markdownlint.json disables exactly one rule"
else
  fail "5b.x .markdownlint.json disables exactly one rule" \
    "$disabled_count rules disabled: $(jq -r '[to_entries[] | select(.value == false) | .key] | join(", ")' "$REPO_ROOT/.markdownlint.json")"
fi

# MD060 is disabled by default in the markdownlint version used by CI. Unlike the
# other rules in this group, omitting it does not enable it, so require an explicit
# true value. This catches the regression where removing `"MD060": false` made the
# configuration look enabled while markdownlint continued to skip the rule.
if jq -e '.MD060 == true' "$REPO_ROOT/.markdownlint.json" >/dev/null; then
  pass "5b.x .markdownlint.json explicitly enables MD060"
else
  fail "5b.x .markdownlint.json explicitly enables MD060" "MD060 must be set to true"
fi

# Every rule below is ENFORCED. Each was previously disabled; the assertions exist
# so a bypass cannot quietly return the way MD040's did — it was not only switched
# off in the configuration, it was pinned there by this test.
for rule in MD029 MD041 MD025 MD024 MD007; do
  if jq -e --arg r "$rule" 'has($r) | not' "$REPO_ROOT/.markdownlint.json" >/dev/null ||
    jq -e --arg r "$rule" '.[$r] != false' "$REPO_ROOT/.markdownlint.json" >/dev/null; then
    pass "5b.x .markdownlint.json enforces $rule"
  else
    fail "5b.x .markdownlint.json enforces $rule" "$rule is disabled — fix the documents instead"
  fi
done

# GitHub issue templates are forms whose platform-supplied title lives in the
# `name` frontmatter field. Keep MD041 enforced for documents while teaching it
# that precise form convention; unrelated metadata must not satisfy the rule.
MD041_TITLE_RE=$(jq -r '.MD041.front_matter_title // ""' "$REPO_ROOT/.markdownlint.json")
for heading in "title: Documentation" "name: Bug Report"; do
  if [[ -n "$MD041_TITLE_RE" && "$heading" =~ $MD041_TITLE_RE ]]; then
    pass "5b.x MD041 accepts form heading '$heading'"
  else
    fail "5b.x MD041 accepts form heading '$heading'" "front_matter_title does not match"
  fi
done
if [[ "description: Review a pull request" =~ $MD041_TITLE_RE ]]; then
  fail "5b.x MD041 rejects unrelated frontmatter" "description unexpectedly supplies a title"
else
  pass "5b.x MD041 rejects unrelated frontmatter"
fi

# Pull-request templates have no frontmatter because GitHub would copy it into
# every PR body. A single next-line directive scopes the structural exception to
# the form's opening H2 without exempting any later Markdown rule or file.
if [ "$(sed -n '1p' "$REPO_ROOT/.github/PULL_REQUEST_TEMPLATE.md")" = \
  '<!-- markdownlint-disable-next-line MD041 -->' ] &&
  [ "$(sed -n '2p' "$REPO_ROOT/.github/PULL_REQUEST_TEMPLATE.md")" = "## Summary" ]; then
  pass "5b.x pull-request form scopes only its opening MD041 exception"
else
  fail "5b.x pull-request form scopes only its opening MD041 exception" \
    "expected an adjacent disable-next-line directive before Summary"
fi

# MD040 (code-fence-language) is ENFORCED, and this asserts it stays that way.
# It was previously disabled with the rationale "plain fenced code for pseudo-output
# is valid", which contradicts STYLE_GUIDE.md §"Code and commands": "Tag every fence
# with a language: bash, json, yaml, hcl, text." Pseudo-output has a tag — `text`.
# The disable was a bypass, and this assertion exists so it cannot quietly return.
if jq -e 'has("MD040") | not' "$REPO_ROOT/.markdownlint.json" >/dev/null ||
  jq -e '.MD040 != false' "$REPO_ROOT/.markdownlint.json" >/dev/null; then
  pass "5b.x .markdownlint.json enforces MD040 (every fence is tagged)"
else
  fail "5b.x .markdownlint.json enforces MD040" "MD040 is disabled — tag the fence instead"
fi

# MD013 (line-length) is ENFORCED with a generous 400-char cap, not disabled
# (#682: "enforce MD013 (400) to match CI"). Long code examples and tables fit
# under 400 while genuinely runaway lines are still flagged — so assert the cap
# rather than a blanket disable.
if jq -e '.MD013.line_length == 400' "$REPO_ROOT/.markdownlint.json" >/dev/null; then
  pass "5b.x .markdownlint.json enforces MD013 line_length 400"
else
  fail "5b.x .markdownlint.json enforces MD013 line_length 400" "MD013.line_length != 400"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 6b: .textlintrc terminology excludes cover terms flagged
#             during the xcsh audit (defaultTerms is too opinionated
#             for tech prose; without these, xcsh reports 150 errors)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 6b: .textlintrc terminology excludes ==="

# textlint-rule-terminology v5 matches the exclude list string against
# term[0] from terms.jsonc (exact, not regex). The strings below are the
# canonical term-source patterns; changing them here without coordinating
# with the rule's dictionary would silently break exclusion.
for term in 'regexp?(s)?' 'Bash' 'Markdown' 'Git' 'API' 'HTML' 'JSON' 'SQLite' \
  'Unicode' 'ID' 'check[- ]box(es)?' 'key[/ ]?value' 'CLI tool(s)?' \
  'Visual ?Studio ?Code' 'built ?in(s)?' 'trade ?off(s)?' \
  'anti[- ]pattern(s)?' 're[- ]export(s|ing|ed)?'; do
  if jq -e --arg t "$term" '.rules.terminology.exclude | index($t) != null' "$REPO_ROOT/.textlintrc" >/dev/null; then
    pass "6b.x .textlintrc exclude contains '$term'"
  else
    fail "6b.x .textlintrc exclude contains '$term'" "not in exclude list"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 7: per-repo Python config opt-outs (xcsh fork fidelity)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 7: Python config opt-outs for xcsh ==="

# Rationale: docs-control's .ruff.toml / .python-lint / .mypy.ini are
# deliberately strict (pydocstyle D, pytest PT, tryceratops TRY, errmsg EM,
# type-checking TC, full select list). Applied to xcsh — an active fork of
# badlogic/pi-mono — they surface 743+ ruff errors and 73 mypy errors that
# are not bugs, just stylistic drift from upstream. xcsh therefore ships
# its own permissive Python configs and must be opted out of sync.
for cfg in .ruff.toml .python-lint .mypy.ini; do
  xcsh_skip=$(jq -r --arg c "$cfg" '.managed_files.skip_files.xcsh // [] | .[] | select(. == $c)' "$REPO_SETTINGS")
  if [ -n "$xcsh_skip" ]; then
    pass "7.x $cfg is in xcsh skip_files (fork Python linter fidelity)"
  else
    fail "7.x $cfg is in xcsh skip_files" "not in skip list"
  fi
done

for repo in console i18n-core; do
  if jq -e --arg repo "$repo" \
    '(.managed_files.skip_files[$repo] // []) | index(".python-lint") == null' \
    "$REPO_SETTINGS" >/dev/null; then
    pass "7.x $repo receives .python-lint for the managed PII scanner"
  else
    fail "7.x $repo receives .python-lint for the managed PII scanner" \
      ".python-lint is skipped, so Pylint defaults reject scripts/check_pii.py"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 5c: .checkov.yaml skips the install-test harness dockerfiles
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5c: .checkov.yaml skip-path covers install-test dockerfiles ==="

CHECKOV_SKIP=$(python3 -c "import yaml; print(' '.join(yaml.safe_load(open('$REPO_ROOT/.checkov.yaml')).get('skip-path',[])))")
for p in 'scripts/install-tests' 'node_modules' 'vendor'; do
  if echo "$CHECKOV_SKIP" | grep -qFw "$p"; then
    pass "5c.x .checkov.yaml skip-path contains '$p'"
  else
    fail "5c.x .checkov.yaml skip-path contains '$p'" "not in skip-path"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 5d: super-linter.yml FILTER_REGEX_EXCLUDE covers tree-sitter
#             generated / companion C sources (machine-generated or
#             upstream-style; reformatting creates fork drift)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5d: super-linter FILTER_REGEX_EXCLUDE tree-sitter coverage ==="

FILTER_REGEX=$(grep -E '^[[:space:]]*FILTER_REGEX_EXCLUDE:' "$REPO_ROOT/.github/workflows/super-linter.yml" | head -1)
for pattern in 'tree-sitter-' 'parser|scanner' 'dist/' 'vendor/'; do
  if echo "$FILTER_REGEX" | grep -qF "$pattern"; then
    pass "5d.x super-linter FILTER_REGEX_EXCLUDE contains '$pattern'"
  else
    fail "5d.x super-linter FILTER_REGEX_EXCLUDE contains '$pattern'" "not in regex"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 7b: Onboarding doc regression net — the key Phase 1+2
#             concepts must stay documented for future onboarders
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 7b: onboarding.mdx regression net ==="

ONBOARDING="$REPO_ROOT/docs/en/onboarding.mdx"
for phrase in 'skip_files' 'Fork-fidelity' 'repo_classes'; do
  if grep -qF "$phrase" "$ONBOARDING"; then
    pass "7b.x onboarding.mdx references '$phrase'"
  else
    fail "7b.x onboarding.mdx references '$phrase'" "phrase missing"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 9: .pre-commit-config.yaml — editorconfig-checker must honor
#            --files so pre-existing unrelated violations do not block
#            developer commits
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 9: pre-commit editorconfig-checker scope ==="

# When editorconfig-checker was ported out of super-linter into
# .pre-commit-config.yaml it was written with pass_filenames: false,
# causing the hook to receive no file args and scan the entire repo.
# Any governed repo carrying even one pre-existing violation then
# blocks every developer commit regardless of what the commit actually
# touches. pass_filenames must be true (or absent, since pre-commit's
# default is true) so the hook scrubs only the changed files.
ECC_PASS=$(python3 -c "
import sys, yaml
cfg = yaml.safe_load(open('$REPO_ROOT/.pre-commit-config.yaml'))
for repo in cfg.get('repos', []):
    for hook in repo.get('hooks', []):
        if hook.get('id') == 'editorconfig-checker':
            print(hook.get('pass_filenames', True))
            sys.exit(0)
print('HOOK_MISSING')
")

if [ "$ECC_PASS" = "True" ]; then
  pass "9.1 editorconfig-checker hook honors --files (pass_filenames: true)"
else
  fail "9.1 editorconfig-checker hook honors --files (pass_filenames: true)" \
    "expected pass_filenames=True (or absent), got '$ECC_PASS'"
fi

# Shell formatting must fail locally before Super-Linter's SHELL_SHFMT gate.
# Install the prebuilt mirror as a local Python hook so contributors and
# pre-commit.ci get the same formatter version without a local prerequisite,
# while pre-commit.ci's weekly autoupdater cannot rewrite its pinned revision.
SHFMT_CONFIG=$(python3 -c "
import json, yaml
cfg = yaml.safe_load(open('$REPO_ROOT/.pre-commit-config.yaml'))
result = {
    'repo': None,
    'rev': None,
    'hook_found': False,
    'entry': None,
    'language': None,
    'additional_dependencies': None,
    'args': None,
    'types': None,
    'exclude_types': None,
    'ci_skipped': 'shfmt' in cfg.get('ci', {}).get('skip', []),
}
for repo in cfg.get('repos', []):
    for hook in repo.get('hooks', []):
        if hook.get('id') == 'shfmt':
            result['repo'] = repo.get('repo')
            result['rev'] = repo.get('rev')
            result['hook_found'] = True
            result['entry'] = hook.get('entry')
            result['language'] = hook.get('language')
            result['additional_dependencies'] = hook.get('additional_dependencies')
            result['args'] = hook.get('args')
            result['types'] = hook.get('types')
            result['exclude_types'] = hook.get('exclude_types')
print(json.dumps(result))
")

if echo "$SHFMT_CONFIG" | jq -e \
  '.hook_found and .repo == "local" and .rev == null and
   .entry == "shfmt" and .language == "python" and
   .additional_dependencies == ["git+https://github.com/scop/pre-commit-shfmt@f610ff2b04f2e83e576ee003a985cff981e338fe"]' >/dev/null; then
  pass "9.2 shfmt uses an immutable auto-installed dependency outside autoupdate"
else
  fail "9.2 shfmt uses an immutable auto-installed dependency outside autoupdate" \
    "expected a local Python hook pinned to scop/pre-commit-shfmt@f610ff2b04f2e83e576ee003a985cff981e338fe, got $SHFMT_CONFIG"
fi

if echo "$SHFMT_CONFIG" | jq -e \
  '.args == ["--write", "--indent", "2"]' >/dev/null; then
  pass "9.3 shfmt auto-formats with the CI-equivalent two-space style"
else
  fail "9.3 shfmt auto-formats with the CI-equivalent two-space style" \
    "expected --write --indent 2, got $SHFMT_CONFIG"
fi

if echo "$SHFMT_CONFIG" | jq -e \
  '.types == ["shell"] and .exclude_types == ["csh", "tcsh"] and
   (.ci_skipped | not)' >/dev/null; then
  pass "9.4 shfmt covers Bourne shell files locally and in pre-commit.ci"
else
  fail "9.4 shfmt covers Bourne shell files locally and in pre-commit.ci" \
    "expected types=[shell], exclude_types=[csh,tcsh], and no ci.skip entry, got $SHFMT_CONFIG"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 10: secrets_manifest schema validity
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 10: secrets_manifest schema validity ==="

MANIFEST=$(jq -c '.secrets_manifest // empty' "$REPO_SETTINGS")

if [ -z "$MANIFEST" ] || [ "$MANIFEST" = "null" ]; then
  fail "10.1 secrets_manifest exists in repo-settings.json" "key not found"
else
  pass "10.1 secrets_manifest exists in repo-settings.json"

  # 10.2: every role referenced in repo_roles must exist in roles
  ROLE_CHECK=$(echo "$MANIFEST" | jq -r '
    . as $m |
    [.repo_roles | to_entries[] | .value[]] | unique | .[] |
    select(. as $r | $m.roles | has($r) | not)
  ')
  if [ -z "$ROLE_CHECK" ]; then
    pass "10.2 all repo_roles reference valid roles"
  else
    fail "10.2 all repo_roles reference valid roles" "undefined roles: $ROLE_CHECK"
  fi

fi

# ════════════════════════════════════════════════════════════════════
# SECTION 11: fork-PR workflow approval policy
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 11: actions_fork_pr_approval schema validity ==="

FORK_POLICY=$(jq -r '.actions_fork_pr_approval.approval_policy // empty' "$REPO_SETTINGS")

if [ -z "$FORK_POLICY" ]; then
  fail "11.1 actions_fork_pr_approval.approval_policy exists" "key not found"
else
  pass "11.1 actions_fork_pr_approval.approval_policy exists"

  # 11.2: must be one of GitHub's accepted enum values for the
  # fork-pr-contributor-approval endpoint. Anything else is silently
  # rejected by the API and would leave the fleet on GitHub's default.
  case "$FORK_POLICY" in
  first_time_contributors_new_to_github | first_time_contributors | all_external_contributors)
    pass "11.2 approval_policy is a valid enum ($FORK_POLICY)"
    ;;
  *)
    fail "11.2 approval_policy is a valid enum" "got '$FORK_POLICY'"
    ;;
  esac
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 8: Idempotence (running this script twice yields identical output)
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 8: Idempotence ==="
# We assert this by making sure no test mutates repo state.
# ════════════════════════════════════════════════════════════════════
# SECTION 8: .gitignore's Go vendor rule is root-anchored (#794)
# ════════════════════════════════════════════════════════════════════
# The rule exists for Go module vendoring, which always sits at the module
# root. Unanchored, `vendor/` matches at ANY depth, so it silently swallowed
# deliberately-committed vendored trees — xcsh-chrome-extension's
# src/vendor/chat-ui (45 files) and xcsh's
# packages/coding-agent/src/export/html/vendor. Every re-vendor needed
# `git add -f`, and a forgotten force flag failed CI somewhere unrelated.
# Asserted behaviourally via `git check-ignore` rather than by grepping the
# file, because the pattern's semantics are the thing under test.
echo ""
echo "SECTION 8: .gitignore Go vendor rule is root-anchored"

GI_TMP=$(mktemp -d /tmp/test-linter-configs-gitignore-XXXXXX)
git -C "$GI_TMP" init -q
cp "$REPO_ROOT/.gitignore" "$GI_TMP/.gitignore"
mkdir -p \
  "$GI_TMP/vendor" \
  "$GI_TMP/src/vendor/chat-ui" \
  "$GI_TMP/plugins/example" \
  "$GI_TMP/packages/example" \
  "$GI_TMP/superpowers" \
  "$GI_TMP/internal" \
  "$GI_TMP/coverage/report" \
  "$GI_TMP/coverage/smsv2/reject-tests" \
  "$GI_TMP/coverage/unrelated" \
  "$GI_TMP/docs/superpowers" \
  "$GI_TMP/terraform/aws" \
  "$GI_TMP/terraform/example"
: >"$GI_TMP/vendor/modules.txt"
: >"$GI_TMP/src/vendor/chat-ui/index.ts"
: >"$GI_TMP/bun.lock"
: >"$GI_TMP/plugins/example/bun.lock"
: >"$GI_TMP/packages/example/bun.lock"
: >"$GI_TMP/superpowers/session.txt"
: >"$GI_TMP/docs/superpowers/session.txt"
: >"$GI_TMP/package-lock.json"
: >"$GI_TMP/plugins/example/package-lock.json"
: >"$GI_TMP/terraform-provider-xcsh"
: >"$GI_TMP/internal/terraform-provider-xcsh"
: >"$GI_TMP/superpowers.txt"
: >"$GI_TMP/coverage/report/index.html"
: >"$GI_TMP/coverage/smsv2/main.tf"
: >"$GI_TMP/coverage/smsv2/reject-tests/invalid.tftest.hcl"
: >"$GI_TMP/coverage/smsv2/terraform.tfstate"
: >"$GI_TMP/coverage/unrelated/output.json"
: >"$GI_TMP/terraform/aws/.terraform.lock.hcl"
: >"$GI_TMP/terraform/.terraform.lock.hcl"
: >"$GI_TMP/terraform/example/.terraform.lock.hcl"
ln -s /tmp/example-venv "$GI_TMP/.venv"

# A top-level vendor/ tree must still be ignored — that is the rule's purpose.
if git -C "$GI_TMP" check-ignore -q vendor/modules.txt; then
  pass "8.1 top-level vendor/ is still ignored (Go module vendoring)"
else
  fail "8.1 top-level vendor/ is still ignored (Go module vendoring)" "vendor/modules.txt is no longer ignored"
fi

# A nested vendored tree must NOT be ignored — it is committed deliberately.
if git -C "$GI_TMP" check-ignore -q src/vendor/chat-ui/index.ts; then
  fail "8.2 nested src/vendor/ is NOT ignored" "src/vendor/chat-ui/index.ts is ignored; the vendor rule needs a leading slash"
else
  pass "8.2 nested src/vendor/ is NOT ignored"
fi

# A directory-only `.venv/` pattern does not match a symlink. Worktrees commonly
# link their environment to a sibling checkout, so the link itself must be ignored.
if git -C "$GI_TMP" check-ignore -q .venv; then
  pass "8.3 a .venv symlink is ignored as well as a .venv directory"
else
  fail "8.3 a .venv symlink is ignored as well as a .venv directory" \
    ".venv can be staged accidentally because only the directory form is ignored"
fi

# The fleet policy ignores a repository-root Bun lock, but nested packages and
# plugins own independent dependency graphs whose frozen locks must be committed.
if git -C "$GI_TMP" check-ignore -q bun.lock; then
  pass "8.4 repository-root bun.lock remains ignored"
else
  fail "8.4 repository-root bun.lock remains ignored" "the root lock policy changed"
fi

for nested_lock in plugins/example/bun.lock packages/example/bun.lock; do
  if git -C "$GI_TMP" check-ignore -q "$nested_lock"; then
    fail "8.5 nested bun.lock files are NOT ignored" "$nested_lock is ignored"
  else
    pass "8.5 nested bun.lock is trackable ($nested_lock)"
  fi
done

if git -C "$GI_TMP" check-ignore -q superpowers/session.txt; then
  pass "8.6 repository-root superpowers/ workspace is ignored"
else
  fail "8.6 repository-root superpowers/ workspace is ignored" \
    "superpowers/session.txt is trackable because the managed rule is scoped under docs/"
fi

# The replacement remains intentionally unanchored, retaining the old nested behavior.
if git -C "$GI_TMP" check-ignore -q docs/superpowers/session.txt; then
  pass "8.7 nested docs/superpowers/ workspace remains ignored"
else
  fail "8.7 nested docs/superpowers/ workspace remains ignored" \
    "docs/superpowers/session.txt is unexpectedly trackable"
fi

# A directory-only rule must not swallow similarly named ordinary files.
if git -C "$GI_TMP" check-ignore -q superpowers.txt; then
  fail "8.8 superpowers.txt remains trackable" \
    "the directory rule unexpectedly ignores a similarly named file"

else
  pass "8.8 superpowers.txt remains trackable"
fi

# npm lockfiles are reproducibility inputs and must be stageable without force.
for package_lock in package-lock.json plugins/example/package-lock.json; do
  if git -C "$GI_TMP" check-ignore -q "$package_lock"; then
    fail "8.9 package-lock.json remains trackable ($package_lock)" \
      "$package_lock is ignored by the managed template"
  else
    pass "8.9 package-lock.json remains trackable ($package_lock)"
  fi
done

# The provider's release binary is emitted only at the repository root.
if git -C "$GI_TMP" check-ignore -q terraform-provider-xcsh; then
  pass "8.10 root terraform-provider-xcsh binary is ignored"
else
  fail "8.10 root terraform-provider-xcsh binary is ignored" \
    "the 115 MB root build artifact is trackable"
fi

if git -C "$GI_TMP" check-ignore -q internal/terraform-provider-xcsh; then
  fail "8.11 nested terraform-provider-xcsh remains trackable" \
    "the provider-binary rule must be root-anchored"
else
  pass "8.11 nested terraform-provider-xcsh remains trackable"
fi

for report_path in coverage/report/index.html coverage/unrelated/output.json; do
  if git -C "$GI_TMP" check-ignore -q "$report_path"; then
    pass "8.12 generated coverage output remains ignored ($report_path)"
  else
    fail "8.12 generated coverage output remains ignored ($report_path)" \
      "$report_path is unexpectedly trackable"
  fi
done

for harness_path in coverage/smsv2/main.tf coverage/smsv2/reject-tests/invalid.tftest.hcl; do
  if git -C "$GI_TMP" check-ignore -q "$harness_path"; then
    fail "8.13 MCN SMSv2 harness source is trackable ($harness_path)" \
      "$harness_path still requires git add -f"
  else
    pass "8.13 MCN SMSv2 harness source is trackable ($harness_path)"
  fi
done

if git -C "$GI_TMP" check-ignore -q coverage/smsv2/terraform.tfstate; then
  pass "8.14 Terraform state remains ignored inside the SMSv2 harness"
else
  fail "8.14 Terraform state remains ignored inside the SMSv2 harness" \
    "the harness exception bypasses the fleet Terraform-state rule"
fi

if git -C "$GI_TMP" check-ignore -q terraform/aws/.terraform.lock.hcl; then
  fail "8.15 AWS SMSv2 provider lockfile remains trackable" \
    "terraform/aws/.terraform.lock.hcl still requires git add -f"
else
  pass "8.15 AWS SMSv2 provider lockfile remains trackable"
fi

if git -C "$GI_TMP" check-ignore -q terraform/.terraform.lock.hcl; then
  fail "8.16 unified-root Terraform lockfile remains trackable" \
    "terraform/.terraform.lock.hcl still requires git add -f"
else
  pass "8.16 unified-root Terraform lockfile remains trackable"
fi

if git -C "$GI_TMP" check-ignore -q terraform/example/.terraform.lock.hcl; then
  pass "8.17 unrelated Terraform lockfiles remain ignored"
else
  fail "8.17 unrelated Terraform lockfiles remain ignored" \
    "the lockfile exceptions are broader than the intended repository-relative paths"
fi

rm -rf "$GI_TMP"

# ════════════════════════════════════════════════════════════════════
# SECTION 12: managed PII scanner is Ruff-portable
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 12: managed PII scanner Ruff portability ==="

# The scanner is synced verbatim, so its lint and formatter portability are
# enforced where it is authored. Rechecking a caller's stale managed copy
# deadlocks unrelated downstream PRs: they are forbidden to fix it, while the
# sync PR cannot land. Linting at each width matters because SIM rules can become
# applicable only when their replacement fits the configured line length.
for width in 88 100 120; do
  if {
    python3 - "$SUPER_LINTER_WORKFLOW" "$width" <<'PY'
import sys

import yaml

workflow_path, width = sys.argv[1:]
with open(workflow_path, encoding="utf-8") as workflow_file:
    workflow = yaml.safe_load(workflow_file)

steps = workflow["jobs"]["lint"]["steps"]
expected = {
    "uses": "astral-sh/ruff-action@278981a28ce3188b1e39527901f38254bf3aac89",
    "if": (
        "github.repository == 'f5-sales-demo/docs-control' && "
        "hashFiles('scripts/check_pii.py') != ''"
    ),
}
for mode, args in (
    ("lint", f"check --config=line-length={width}"),
    ("format", f"format --check --config=line-length={width}"),
):
    expected_name = f"Check managed PII scanner {mode} at {width} columns"
    matching = [step for step in steps if step.get("name") == expected_name]
    if len(matching) != 1:
        raise SystemExit(1)

    step = matching[0]
    if any(step.get(key) != value for key, value in expected.items()):
        raise SystemExit(1)

    inputs = step.get("with", {})
    if inputs.get("version") != "0.17.6":
        raise SystemExit(1)
    if inputs.get("src") != "scripts/check_pii.py":
        raise SystemExit(1)
    if inputs.get("args") != args:
        raise SystemExit(1)
PY
  }; then
    pass "12.x docs-control lints and formats canonical PII scanner at ${width} columns"
  else
    fail "12.x docs-control lints and formats canonical PII scanner at ${width} columns" \
      "missing, incorrectly pinned, or not source-repository scoped"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 13: managed security fixtures satisfy repository hygiene
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 13: managed security fixture hygiene ==="

if (cd "$REPO_ROOT" && bash scripts/check-repo-hygiene.sh --include-paths >/dev/null); then
  pass "13.1 managed security fixtures contain no literal machine-specific paths"
else
  fail "13.1 managed security fixtures contain no literal machine-specific paths" \
    "the opt-in repository hygiene scan rejected governed source"
fi

# If a future assertion generates a temp file, it must clean up.
TMPS_BEFORE=$(find /tmp -maxdepth 1 -name 'test-linter-configs-*' 2>/dev/null | wc -l | tr -d ' ')
if [ "$TMPS_BEFORE" = "0" ]; then
  pass "6.1 no stray /tmp/test-linter-configs-* files (idempotent)"
else
  fail "6.1 no stray /tmp/test-linter-configs-* files (idempotent)" "$TMPS_BEFORE stray files"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 14: reusable workflow tool and image inputs are immutable
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 14: reusable workflow immutable inputs ==="

PAGES_WORKFLOW="$REPO_ROOT/.github/workflows/github-pages-deploy.yml"
EXPECTED_BUILDER='ghcr.io/f5-sales-demo/docs-builder:latest'

if python3 - "$SUPER_LINTER_WORKFLOW" <<'PY'
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as stream:
    workflow = yaml.safe_load(stream)
job = workflow["jobs"]["lint"]
steps = job["steps"]
setup = [step for step in steps if str(step.get("uses", "")).startswith("biomejs/setup-biome@")]
guards = [step for step in steps if step.get("name") == "Verify selected Biome"]
lint = next(step for step in steps if step.get("name") == "Run Biome")
assert job.get("env", {}).get("QUALIFIED_BIOME_VERSION") == "2.6.9"
assert len(setup) == len(guards) == 1
assert setup[0]["with"]["version"] == "${{ env.QUALIFIED_BIOME_VERSION }}"
assert steps.index(setup[0]) < steps.index(guards[0]) < steps.index(lint)
PY
then
  pass "14.1 Super-Linter verifies one selected Biome 2.6.9 before lint"
else
  fail "14.1 Super-Linter verifies one selected Biome 2.6.9 before lint" \
    "the selected version, setup binding or preceding verification is absent"
fi

if {
  python3 - "$SUPER_LINTER_WORKFLOW" <<'PY'
import sys
import yaml

workflow = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
steps = workflow["jobs"]["lint"]["steps"]
biome = next(step for step in steps if step.get("name") == "Run Biome")

assert biome["env"] == {
    "BASE_REF": "${{ github.event.merge_group.base_sha || format('origin/{0}', github.base_ref || 'main') }}"
}
run = biome["run"]
assert "biome ci ." not in run
assert 'git diff --name-only -z --diff-filter=ACMR "${BASE_REF}...HEAD" -- > "$changed_files"' in run
assert "mapfile -d '' -t biome_files" in run
assert 'biome ci --colors=off --reporter=json --no-errors-on-unmatched -- "${biome_files[@]}"' in run
assert 'biome ci -- "${biome_files[@]}"' not in run
assert "No changed biome-eligible files found — skipping" in run
for extension in ("*.js", "*.jsx", "*.ts", "*.tsx", "*.json", "*.jsonc", "*.css", "*.vue"):
    assert extension in run
for excluded in ("node_modules/*", ".terraform/*", "dist/*", "build/*", "vendor/*"):
    assert excluded in run
PY
}; then
  pass "14.1a Super-Linter scopes Biome to changed supported files"
else
  fail "14.1a Super-Linter scopes Biome to changed supported files" \
    "Biome must receive only NUL-safe, changed, supported files from the PR diff"
fi

if grep -Fq 'group: reusable-super-linter-${{ github.workflow }}-' "$SUPER_LINTER_WORKFLOW"; then
  pass "14.2 reusable lint concurrency cannot collide with its caller"
else
  fail "14.2 reusable lint concurrency cannot collide with its caller" \
    "the group needs a reusable-workflow-specific prefix"
fi

if {
  python3 - "$SUPER_LINTER_WORKFLOW" "$WORKFLOW_SECURITY_AUDIT" <<'PY'
import re
import sys

import yaml

super_linter = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
security_audit = yaml.safe_load(open(sys.argv[2], encoding="utf-8"))
shell_job = super_linter["jobs"]["shell-unit-tests"]
steps = shell_job["steps"]
setup_index = next(
    i for i, step in enumerate(steps)
    if step.get("name") == "Setup uv for workflow-security integration"
)
integration_index = next(
    i for i, step in enumerate(steps)
    if step.get("name") == "Run workflow-security validator integration test"
)
setup = steps[setup_index]
audit_job = security_audit["jobs"]["workflow-security-audit"]
audit_steps = audit_job["steps"]
audit_python_index = next(
    i for i, step in enumerate(audit_steps)
    if re.fullmatch(r"actions/setup-python@[0-9a-f]{40}", step.get("uses", ""))
)
audit_uv_index = next(
    i for i, step in enumerate(audit_steps)
    if step.get("name") == "Set up pinned uv"
)
audit_setup = audit_steps[audit_uv_index]
assert audit_python_index < audit_uv_index
assert audit_steps[audit_python_index]["with"]["python-version"] == "${{ env.UV_PYTHON }}"
assert audit_job["env"]["UV_PYTHON_DOWNLOADS"] == "never"
from pathlib import Path
baseline = Path(sys.argv[2]).parents[1] / "config/python-version"
assert audit_job["env"]["UV_PYTHON"] == baseline.read_text().strip()
assert setup_index < integration_index
assert re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", setup["uses"])
assert setup["uses"] == audit_setup["uses"]
assert setup["with"] == {"version": audit_setup["with"]["version"]}
assert setup["with"]["version"] == "0.8.24"
assert setup["if"] == "hashFiles('tests/test-workflow-security-validator-integration.sh') != ''"

terraform_setup_index = next(
    i for i, step in enumerate(steps)
    if step.get("name") == "Setup Terraform for consumer shell tests"
)
terraform_setup = steps[terraform_setup_index]
assert terraform_setup_index < integration_index
assert terraform_setup["uses"] == "hashicorp/setup-terraform@dfe3c3f87815947d99a8997f908cb6525fc44e9e"
assert terraform_setup["with"] == {"terraform_version": "${{ env.CONSUMER_TERRAFORM_VERSION }}", "terraform_wrapper": False}
verify_index = next(
    i for i, step in enumerate(steps)
    if step.get("name") == "Verify current consumer Terraform CLI"
)
verification = steps[verify_index]
assert terraform_setup_index < verify_index < integration_index
assert verification["shell"] == "bash"

import os
import subprocess
import tempfile

# Exercise the actual workflow command and its producer/document boundary.
with tempfile.TemporaryDirectory(prefix="consumer-terraform-version-") as directory:
    script = Path(directory) / "verify.sh"
    script.write_text(verification["run"])
    positive = subprocess.run(["bash", str(script)], capture_output=True, text=True, check=False)
    assert positive.returncode == 0, positive.stderr
    fake_bin = Path(directory) / "bin"
    fake_bin.mkdir()
    fake = fake_bin / "terraform"
    fake.write_text('#!/bin/sh\nprintf \'{"terraform_version":"1.16.3"}\'\n')
    fake.chmod(0o700)
    override = subprocess.run(
        ["bash", str(script)],
        env={**os.environ, "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"],
             "CONSUMER_TERRAFORM_VERSION": "1.16.3"},
        capture_output=True, text=True, check=False,
    )
    assert override.returncode == 0, override.stderr
    failures = [
        '{"terraform_version":"1.16.3"}',
        '{"terraform_version":"1.17.2"}\n{"terraform_version":"1.17.2"}',
        '{"terraform_version":"1.16.3","terraform_version":"1.17.2"}',
        'not JSON',
    ]
    for output in failures:
        fake.write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.write(" + repr(output) + ")\n")
        fake.chmod(0o700)
        result = subprocess.run(
            ["bash", str(script)],
            env={**os.environ, "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"]},
            capture_output=True, text=True, check=False,
        )
        assert result.returncode != 0, output
    fake.write_text('#!/bin/sh\nprintf \'{"terraform_version":"1.17.2"}\'\nexit 9\n')
    failed_producer = subprocess.run(
        ["bash", str(script)],
        env={**os.environ, "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"]},
        capture_output=True, text=True, check=False,
    )
    assert failed_producer.returncode != 0
PY
}; then
  pass "14.3 shell tests install immutable uv and Terraform toolchains first"
else
  fail "14.3 shell tests install immutable uv and Terraform toolchains first" \
    "setup-uv and setup-terraform must be pinned, versioned, and ordered before consumer tests"
fi

# The default latest selector is resolved to an immutable digest after registry
# authentication. Release-controlled callers may instead provide one approved
# immutable docs-builder digest, which must be preserved exactly; there is no
# runtime fallback or historical digest pin.
if [ "$(grep -cF "default: '$EXPECTED_BUILDER'" "$PAGES_WORKFLOW")" = "1" ] &&
  grep -qF '^ghcr\.io/f5-sales-demo/docs-builder(:latest|@sha256:[0-9a-f]{64})$' "$PAGES_WORKFLOW" &&
  grep -qF '^ghcr\.io/f5-sales-demo/docs-builder@sha256:[0-9a-f]{64}$' "$PAGES_WORKFLOW" &&
  grep -qF 'if [[ "$REQUESTED_IMAGE" == *@sha256:* && "$RESOLVED_BUILDER_IMAGE" != "$REQUESTED_IMAGE" ]]; then' "$PAGES_WORKFLOW" &&
  grep -qF '${{ steps.builder.outputs.builder_image }}' "$PAGES_WORKFLOW" &&
  ! grep -Eq '905d2398|inputs\.builder-image \|\|' "$PAGES_WORKFLOW"; then
  pass "14.4 approved documentation builder selectors resolve to immutable identities"
else
  fail "14.4 approved documentation builder selectors resolve to immutable identities" \
    "expected latest-or-immutable selection, exact digest validation, and no historical fallback"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 15: every docs-control shell test is a guarded CI step
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 15: complete shell-test CI inventory ==="

if {
  python3 - "$REPO_ROOT" "$SUPER_LINTER_WORKFLOW" <<'PY'
import pathlib
import re
import sys

import yaml

repo_root = pathlib.Path(sys.argv[1])
workflow_path = pathlib.Path(sys.argv[2])
with workflow_path.open(encoding="utf-8") as workflow_file:
    workflow = yaml.safe_load(workflow_file)

expected = {
    path.relative_to(repo_root).as_posix()
    for path in (repo_root / "tests").glob("test-*.sh")
    if path.is_file()
}
steps = workflow["jobs"]["shell-unit-tests"]["steps"]
consumer_owned = {
    "tests/test-translation-release-policy.sh",
    "tests/test-validate-translations.sh",
    "tests/test-github-api-resilience.sh",
    "tests/test-check-repo-hygiene.sh",
    "tests/test-check-pii.sh",
    "tests/test-lint-mdx-prose.sh",
}
observed: list[str] = []
for step in steps:
    command = step.get("run", "")
    match = re.fullmatch(r"bash (tests/test-[A-Za-z0-9._-]+[.]sh)", command)
    if not match:
        continue
    path = match.group(1)
    guard = f"hashFiles('{path}') != ''"
    if path in consumer_owned:
        guard = f"github.repository == 'f5-sales-demo/docs-control' && {guard}"
    if step.get("if") != guard:
        raise SystemExit(1)
    observed.append(path)

if len(observed) != len(set(observed)) or set(observed) != expected:
    raise SystemExit(1)
PY
}; then
  pass "15.1 every shell test has exactly one guarded CI step"
else
  fail "15.1 every shell test has exactly one guarded CI step" \
    "shell-unit-tests does not exactly cover tests/test-*.sh"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 16: managed Gitleaks configuration and Azure identifier guard
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 16: Gitleaks configuration and Azure identifiers ==="

if grep -Fq 'useDefault = true' "$REPO_ROOT/.gitleaks.toml" &&
  ! grep -Eq '^[[:space:]]*path[[:space:]]*=|^[[:space:]]*paths[[:space:]]*=' "$REPO_ROOT/.gitleaks.toml"; then
  pass "16.1 managed Gitleaks config extends defaults without path suppression"
else
  fail "16.1 managed Gitleaks config extends defaults without path suppression" \
    "the config disables default rules or suppresses repository paths"
fi

if ! command -v gitleaks >/dev/null 2>&1; then
  echo "  SKIP: 16.2 Azure subscription assignment rejection (gitleaks CLI not installed)"
  echo "  SKIP: 16.3 documented synthetic subscription placeholders (gitleaks CLI not installed)"
else
  GITLEAKS_TMP=$(mktemp -d)
  mkdir -p "$GITLEAKS_TMP/live" "$GITLEAKS_TMP/placeholder"
  LIVE_GUID="12345678-1234-1234-1234-123456789""abc"
  PLACEHOLDER_GUID="00000000-0000-0000-0000-000000000""000"
  SYNTHETIC_GUID="00000000-0000-4000-8000-123456789""abc"
  cat >"$GITLEAKS_TMP/live/identifiers.txt" <<EOF
subscription_id = "$LIVE_GUID"
az account set --subscription $LIVE_GUID
AZURE_SUBSCRIPTION_ID=$LIVE_GUID
scope=/subscriptions/$LIVE_GUID/resourceGroups/example
EOF
  cat >"$GITLEAKS_TMP/placeholder/identifiers.txt" <<EOF
subscription_id = "$PLACEHOLDER_GUID"
az account set --subscription $PLACEHOLDER_GUID
AZURE_SUBSCRIPTION_ID=$PLACEHOLDER_GUID
scope=/subscriptions/$PLACEHOLDER_GUID/resourceGroups/example
scope=/subscriptions/$SYNTHETIC_GUID/resourceGroups/example
EOF

  if gitleaks detect --no-git --source "$GITLEAKS_TMP/live" \
    --config "$REPO_ROOT/.gitleaks.toml" --exit-code 42 --report-format json \
    --report-path "$GITLEAKS_TMP/report.json" >/dev/null 2>&1 && false; then
    fail "16.2 Azure subscription assignment is rejected" "gitleaks unexpectedly passed"
  elif [ "$?" -eq 42 ] && jq -e \
    '[.[] | select(.RuleID == "azure-subscription-id")] | length == 4' \
    "$GITLEAKS_TMP/report.json" >/dev/null; then
    pass "16.2 Azure subscription assignment is rejected"
  else
    fail "16.2 Azure subscription assignment is rejected" \
      "the managed rule did not report the synthetic identifier"
  fi

  if gitleaks detect --no-git --source "$GITLEAKS_TMP/placeholder" \
    --config "$REPO_ROOT/.gitleaks.toml" >/dev/null 2>&1; then
    pass "16.3 documented synthetic subscription placeholders are accepted"
  else
    fail "16.3 documented synthetic subscription placeholders are accepted" \
      "the managed rule rejected a documented placeholder"
  fi
  rm -rf "$GITLEAKS_TMP"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 17: one-job ephemeral jobs never require privileged repair
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 17: immutable one-job runner contract ==="

if {
  python3 - "$SUPER_LINTER_WORKFLOW" <<'PY'
import sys

import yaml

with open(sys.argv[1], encoding="utf-8") as workflow_file:
    workflow = yaml.safe_load(workflow_file)

for job_name in ("lint", "shell-unit-tests"):
    steps = workflow["jobs"][job_name]["steps"]
    if sum(step.get("name") == "Checkout" for step in steps) != 1:
        raise SystemExit(1)
    for step in steps:
        name = step.get("name", "").lower()
        if "repair" in name or "ownership" in name:
            raise SystemExit(1)
        command = step.get("run", "")
        if "sudo" in command or "apt-get" in command:
            raise SystemExit(1)
PY
}; then
  pass "17.1 one-job jobs contain no privileged workspace repair"
else
  fail "17.1 one-job jobs contain no privileged workspace repair" \
    "schema-v3 ephemeral jobs must not assume sudo or shared workspace ownership"
fi

if python3 "$REPO_ROOT/tests/test_certificate_latest_builder.py"; then
  pass "Certificate Management selects latest builder"
else
  fail "Certificate Management selects latest builder" "prerelease caller must use latest"
fi

# ════════════════════════════════════════════════════════════════════

if {
  python3 - "$REPO_ROOT/workflows/super-linter.yml" <<'PY'
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as source:
    jobs = yaml.safe_load(source)["jobs"]
for name, repository_matches in (("lint", False), ("lint-xcsh", True)):
    expression = jobs[name]["if"].strip()
    for branch in ("feature/example", "governance/reconcile-qualified-xcsh"):
        condition = expression.replace("always()", "True")
        condition = condition.replace("github.repository", repr("f5-sales-demo/xcsh"))
        condition = condition.replace("github.event_name", repr("pull_request"))
        condition = condition.replace("needs.linked-issue.result", repr("success"))
        condition = condition.replace("github.event.pull_request.head.ref", repr(branch))
        condition = condition.replace("&&", " and ")
        # A branch-dependent exemption must not bypass the required jobs.
        assert "startsWith" not in condition, expression
        assert bool(eval(condition, {"__builtins__": {}})) == repository_matches
    assert len(jobs[name]["uses"].rsplit("@", 1)[1]) == 40
PY
}; then
  pass "18.1 governed reconciliation schedules normal required lint jobs"
else
  fail "18.1 governed reconciliation schedules normal required lint jobs" \
    "canonical rollout PRs must run effective checks"
fi

if {
  python3 - "$SUPER_LINTER_WORKFLOW" <<'PY'
import os
import pathlib
import subprocess
import sys
import tempfile
import yaml

with open(sys.argv[1], encoding="utf-8") as source:
    workflow = yaml.safe_load(source)
inputs = workflow[True]["workflow_call"]["inputs"]
assert inputs["consumer_terraform_version"]["default"] == ""
job = workflow["jobs"]["shell-unit-tests"]
expression = job["env"]["CONSUMER_TERRAFORM_VERSION"].strip()[3:-2].strip()
for repository, explicit, expected in [
    ("f5-sales-demo/xcsh", "", "1.17.2"),
    ("f5-sales-demo/multi-cloud-networking", "", "1.16.3"),
    ("f5-sales-demo/multi-cloud-networking", "1.17.2", "1.17.2"),
]:
    condition = expression.replace("inputs.consumer_terraform_version", repr(explicit))
    condition = condition.replace("github.repository", repr(repository))
    condition = condition.replace("&&", " and ").replace("||", " or ")
    assert eval(condition, {"__builtins__": {}}) == expected
steps = job["steps"]
guard = next(i for i, step in enumerate(steps) if step.get("name") == "Validate consumer Terraform version")
setup = next(i for i, step in enumerate(steps) if step.get("name") == "Setup Terraform for consumer shell tests")
assert guard < setup
assert steps[setup]["with"]["terraform_version"] == "${{ env.CONSUMER_TERRAFORM_VERSION }}"
with tempfile.TemporaryDirectory(prefix="consumer-terraform-selector-") as directory:
    script = pathlib.Path(directory) / "validate.sh"
    script.write_text(steps[guard]["run"])
    for value in ("1.16.3", "1.17.2", "latest", "1.16", "01.16.3", "1.16.3;exit 0"):
        result = subprocess.run(["bash", str(script)],
            env={**os.environ, "CONSUMER_TERRAFORM_VERSION": value}, capture_output=True, text=True)
        assert (result.returncode == 0) == (value in ("1.16.3", "1.17.2")), value
PY
}; then
  pass "18.2 consumer Terraform selection honors exact repository constraints"
else
  fail "18.2 consumer Terraform selection honors exact repository constraints" \
    "stable selector guard and qualified defaults must precede setup"
fi

# Summary
# ════════════════════════════════════════════════════════════════════
echo ""
echo "════════════════════════════════════════════"
echo "  Results: $PASS passed, $FAIL failed ($TESTS_RUN total)"
echo "════════════════════════════════════════════"

if [ "$FAIL" -gt 0 ]; then
  exit 1
fi
exit 0
