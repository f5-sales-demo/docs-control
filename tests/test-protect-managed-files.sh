#!/usr/bin/env bash
# Automated test suite for .claude/hooks/protect-managed-files.sh
# Run from repo root: bash tests/test-protect-managed-files.sh
set -euo pipefail

# ── Test framework ──────────────────────────────────────────────────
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

assert_exit_code() {
  local expected="$1" actual="$2" label="$3"
  if [ "$actual" -eq "$expected" ]; then
    pass "$label"
  else
    fail "$label" "expected exit $expected, got $actual"
  fi
}

assert_contains() {
  local haystack="$1" needle="$2" label="$3"
  if echo "$haystack" | grep -qF "$needle"; then
    pass "$label"
  else
    fail "$label" "output does not contain: $needle"
  fi
}

assert_not_contains() {
  local haystack="$1" needle="$2" label="$3"
  if echo "$haystack" | grep -qF "$needle"; then
    fail "$label" "output unexpectedly contains: $needle"
  else
    pass "$label"
  fi
}

# ── Setup: create isolated downstream repo ──────────────────────────
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOOK_SCRIPT="$REPO_ROOT/.claude/hooks/protect-managed-files.sh"
GOVERNANCE_JSON="$REPO_ROOT/.claude/governance.json"
REPO_SETTINGS="$REPO_ROOT/.github/config/repo-settings.json"

# Resolve to the physical path: on macOS mktemp returns /var/... which is a
# symlink to /private/var/..., while `git rev-parse --show-toplevel` (used by the
# hook to strip the repo-root prefix from absolute paths) reports the resolved
# path. Without this, the absolute-path normalization test (7.2) can't match.
TMPDIR_BASE=$(cd "$(mktemp -d)" && pwd -P)
DOWNSTREAM="$TMPDIR_BASE/downstream-repo"
trap 'rm -rf "$TMPDIR_BASE"' EXIT

setup_downstream() {
  rm -rf "$DOWNSTREAM"
  mkdir -p "$DOWNSTREAM/.claude/hooks"
  cp "$HOOK_SCRIPT" "$DOWNSTREAM/.claude/hooks/"
  cp "$GOVERNANCE_JSON" "$DOWNSTREAM/.claude/"
  cd "$DOWNSTREAM"
  git init -q
  git remote add origin https://github.com/f5-sales-demo/was.git
}

# Helper: run the hook in a given directory with a given file_path input
run_hook() {
  local dir="$1" file_path="$2"
  local exit_code=0
  local output
  output=$(cd "$dir" && echo "{\"tool_input\":{\"file_path\":\"$file_path\"}}" |
    bash .claude/hooks/protect-managed-files.sh 2>&1) || exit_code=$?
  echo "$output"
  return $exit_code
}

# ════════════════════════════════════════════════════════════════════
# SECTION 1: JSON Validity
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 1: JSON Validity ==="

# Test 1.1: governance.json is valid JSON
if jq empty "$GOVERNANCE_JSON" 2>/dev/null; then
  pass "1.1 governance.json is valid JSON"
else
  fail "1.1 governance.json is valid JSON" "jq parse failed"
fi

# Test 1.2: settings.json is valid JSON
SETTINGS_JSON="$REPO_ROOT/.claude/settings.json"
if jq empty "$SETTINGS_JSON" 2>/dev/null; then
  pass "1.2 settings.json is valid JSON"
else
  fail "1.2 settings.json is valid JSON" "jq parse failed"
fi

# Test 1.3: repo-settings.json is valid JSON
if jq empty "$REPO_SETTINGS" 2>/dev/null; then
  pass "1.3 repo-settings.json is valid JSON"
else
  fail "1.3 repo-settings.json is valid JSON" "jq parse failed"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 2: File Integrity
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 2: File Integrity ==="

# Test 2.1: hook script is executable
if [ -x "$HOOK_SCRIPT" ]; then
  pass "2.1 hook script is executable"
else
  fail "2.1 hook script is executable" "missing execute permission"
fi

# Test 2.2: hook script has bash shebang
SHEBANG=$(head -1 "$HOOK_SCRIPT")
if echo "$SHEBANG" | grep -q "bash"; then
  pass "2.2 hook script has bash shebang"
else
  fail "2.2 hook script has bash shebang" "got: $SHEBANG"
fi

# Test 2.3: settings.json registers Edit|Write matcher
MATCHER=$(jq -r '.hooks.PreToolUse[0].matcher' "$SETTINGS_JSON" 2>/dev/null)
if [ "$MATCHER" = "Edit|Write" ]; then
  pass "2.3 settings.json has Edit|Write matcher"
else
  fail "2.3 settings.json has Edit|Write matcher" "got: $MATCHER"
fi

# Test 2.4: settings.json hook command references correct script path
HOOK_CMD=$(jq -r '.hooks.PreToolUse[0].hooks[0].command' "$SETTINGS_JSON" 2>/dev/null)
if echo "$HOOK_CMD" | grep -q "protect-managed-files.sh"; then
  pass "2.4 settings.json hook command references correct script"
else
  fail "2.4 settings.json hook command references correct script" "got: $HOOK_CMD"
fi

# Test 2.5: governance.json has source_repo field
SOURCE_REPO=$(jq -r '.source_repo' "$GOVERNANCE_JSON" 2>/dev/null)
if [ "$SOURCE_REPO" = "f5-sales-demo/docs-control" ]; then
  pass "2.5 governance.json source_repo is correct"
else
  fail "2.5 governance.json source_repo is correct" "got: $SOURCE_REPO"
fi

# ════════════════════════════════════════════════════════════════════
# SECTION 3: Governance Manifest Consistency
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 3: Governance Manifest Consistency ==="

# Test 3.1: every dest path in repo-settings.json managed_files
#           appears in governance.json protected_files
MANAGED_DESTS=$(jq -r '.managed_files.files[].dest' "$REPO_SETTINGS" | sort)
PROTECTED_FILES=$(jq -r '.protected_files[]' "$GOVERNANCE_JSON" | sort)

MISSING_FROM_GOVERNANCE=""
while IFS= read -r dest; do
  if ! grep -qxF "$dest" <<<"$PROTECTED_FILES"; then
    MISSING_FROM_GOVERNANCE="${MISSING_FROM_GOVERNANCE}  - ${dest}\n"
  fi
done <<<"$MANAGED_DESTS"

if [ -z "$MISSING_FROM_GOVERNANCE" ]; then
  pass "3.1 all repo-settings.json dest paths are in governance.json"
else
  fail "3.1 all repo-settings.json dest paths are in governance.json" \
    "missing:\n$MISSING_FROM_GOVERNANCE"
fi

# Test 3.2: governance.json includes the hook infrastructure files
for infra_file in ".claude/governance.json" ".claude/settings.json" ".claude/hooks/protect-managed-files.sh"; do
  if grep -qxF "$infra_file" <<<"$PROTECTED_FILES"; then
    pass "3.2 governance.json protects $infra_file (self-protection)"
  else
    fail "3.2 governance.json protects $infra_file (self-protection)" "not found"
  fi
done

# Test 3.3: governance.json includes dynamically managed files
dynamic_file="README.md"
if grep -qxF "$dynamic_file" <<<"$PROTECTED_FILES"; then
  pass "3.3 governance.json protects dynamic file $dynamic_file"
else
  fail "3.3 governance.json protects dynamic file $dynamic_file" "not found"
fi
for retired_file in ".github/dependabot.yml" ".github/workflows/dependabot-auto-merge.yml"; do
  if ! grep -qxF "$retired_file" <<<"$PROTECTED_FILES" &&
    jq -e --arg path "$retired_file" '.managed_files.absent_files | index($path) != null' "$REPO_SETTINGS" >/dev/null; then
    pass "3.3 governance retires and requires absence for $retired_file"
  else
    fail "3.3 governance retires $retired_file" "still protected or not absent"
  fi
done

# Test 3.4: repo-settings.json includes the 3 new managed file entries
for new_entry in ".claude/governance.json" ".claude/settings.json" ".claude/hooks/protect-managed-files.sh" \
  ".github/config/self-hosted-runner-policy.json" "scripts/workflow_security_validator.py"; do
  if grep -qxF "$new_entry" <<<"$MANAGED_DESTS"; then
    pass "3.4 repo-settings.json distributes $new_entry"
  else
    fail "3.4 repo-settings.json distributes $new_entry" "not in managed_files"
  fi
done

for new_entry in ".github/config/self-hosted-runner-policy.json" "scripts/workflow_security_validator.py"; do
  count=$(jq --arg path "$new_entry" '[.managed_files.files[] | select(.dest == $path and .src == $path)] | length' "$REPO_SETTINGS")
  protected_count=$(jq --arg path "$new_entry" '[.protected_files[] | select(. == $path)] | length' "$GOVERNANCE_JSON")
  skipped_count=$(jq --arg path "$new_entry" '[(.managed_files.skip_files["terraform-provider-xcsh"] // [])[] | select(. == $path)] | length' "$REPO_SETTINGS")
  if [ "$count" -eq 1 ] && [ "$protected_count" -eq 1 ] && [ "$skipped_count" -eq 0 ]; then
    pass "3.4a $new_entry has one source/destination mapping, one protection, and no provider opt-out"
  else
    fail "3.4a exact managed security mapping for $new_entry" \
      "mapping=$count protection=$protected_count provider_skips=$skipped_count"
  fi
done

if grep -Fq 'scripts/workflow_security_validator.py' "$REPO_ROOT/workflows/workflow-security-audit.yml" &&
  grep -Fq '.github/config/self-hosted-runner-policy.json' "$REPO_ROOT/workflows/workflow-security-audit.yml"; then
  pass "3.4b audit invokes both atomically managed security assets"
else
  fail "3.4b audit invokes both atomically managed security assets" "validator or policy path missing"
fi

# Test 3.5: skip_files in repo-settings.json matches skip_files in governance.json
SETTINGS_SKIP=$(jq -c '.managed_files.skip_files // {}' "$REPO_SETTINGS")
GOV_SKIP=$(jq -c '.skip_files // {}' "$GOVERNANCE_JSON")
if [ "$SETTINGS_SKIP" = "$GOV_SKIP" ]; then
  pass "3.5 skip_files matches between repo-settings.json and governance.json"
else
  fail "3.5 skip_files matches between repo-settings.json and governance.json" \
    "settings=$SETTINGS_SKIP governance=$GOV_SKIP"
fi

# api-specs-enriched publishes a release-bound, English-only Pages artifact.
# Its workflow cannot be the generic governed caller without losing that contract.
for config in "$REPO_SETTINGS" "$GOVERNANCE_JSON"; do
  if jq -e '
    ((.managed_files.skip_files // .skip_files)["api-specs-enriched"] // [])
    | index(".github/workflows/github-pages-deploy.yml") != null
  ' "$config" >/dev/null; then
    pass "3.5a api-specs-enriched owns its specialized Pages workflow in $(basename "$config")"
  else
    fail "3.5a api-specs-enriched owns its specialized Pages workflow in $(basename "$config")" \
      "missing .github/workflows/github-pages-deploy.yml from skip_files"
  fi
done

# Test 3.6: every skip_files[repo] entry references a real managed file. A repo
# may opt out of a STATIC managed file (managed_files.files[].dest) OR a
# DYNAMICALLY managed file (README.md — generated per
# repo by the sync, so they are not listed in managed_files.files).
SKIP_ENTRIES=$(jq -r '.managed_files.skip_files // {} | to_entries[] | .value[]' "$REPO_SETTINGS" | sort -u)
VALID_SKIP_TARGETS=$(printf '%s\nREADME.md\n' "$MANAGED_DESTS" | sort -u)
MISSING_FROM_MANAGED=""
while IFS= read -r entry; do
  [ -z "$entry" ] && continue
  if ! grep -qxF "$entry" <<<"$VALID_SKIP_TARGETS"; then
    MISSING_FROM_MANAGED="${MISSING_FROM_MANAGED}  - ${entry}\n"
  fi
done <<<"$SKIP_ENTRIES"

if [ -z "$MISSING_FROM_MANAGED" ]; then
  pass "3.6 all skip_files entries reference real managed_files"
else
  fail "3.6 all skip_files entries reference real managed_files" \
    "missing from managed_files:\n$MISSING_FROM_MANAGED"
fi

# ── repo_classes referential integrity ──────────────────────────────
# governance.json is the manifest that ships into every downstream repo, so it
# is where consumers read the repository classification from. These assertions
# keep that classification honest: every assignment must name a defined class,
# and every governed repo must have an assignment — otherwise the manifest
# silently falls behind as the fleet grows and consumers fall back to guessing.
DOWNSTREAM_REPOS="$REPO_ROOT/.github/config/downstream-repos.json"

# Test 3.7: repo_classes block exists and is well-formed
if jq -e '.repo_classes | (.classes | type == "object") and (.repos | type == "object") and has("_default")' \
  "$GOVERNANCE_JSON" >/dev/null 2>&1; then
  pass "3.7 governance.json defines repo_classes with classes, repos and _default"
else
  fail "3.7 governance.json defines repo_classes with classes, repos and _default" \
    "missing or malformed .repo_classes"
fi

# Test 3.8: every class referenced in repos[] is defined in classes{}
UNDEFINED_CLASSES=$(jq -r '
  .repo_classes as $rc |
  [$rc.repos | to_entries[] | select((.value as $c | $rc.classes | has($c)) | not) | "\(.key) -> \(.value)"] | .[]
' "$GOVERNANCE_JSON" 2>/dev/null || echo "PARSE_ERROR")
if [ -z "$UNDEFINED_CLASSES" ]; then
  pass "3.8 every repo_classes.repos value names a defined class"
else
  fail "3.8 every repo_classes.repos value names a defined class" \
    "undefined class references: $UNDEFINED_CLASSES"
fi

# Test 3.9: _default names a defined class (the fail-safe must be real)
if jq -e '.repo_classes as $rc | $rc.classes | has($rc._default)' "$GOVERNANCE_JSON" >/dev/null 2>&1; then
  pass "3.9 repo_classes._default names a defined class"
else
  fail "3.9 repo_classes._default names a defined class" \
    "_default=$(jq -r '.repo_classes._default // "<absent>"' "$GOVERNANCE_JSON")"
fi

# Test 3.9b: the default must stay fail-closed. 3.9 only proves _default names
# a real class, so flipping it to "content" would keep CI green while silently
# granting direct authoring authority over every unlisted repository — and this
# manifest ships fleet-wide, so that drift would be broad and invisible. Pin
# both the name and the authority it resolves to.
DEFAULT_CLASS=$(jq -r '.repo_classes._default // ""' "$GOVERNANCE_JSON")
DEFAULT_AUTHORITY=$(jq -r --arg c "$DEFAULT_CLASS" '.repo_classes.classes[$c].authority // ""' "$GOVERNANCE_JSON")
if [ "$DEFAULT_CLASS" = "developer" ] && [ "$DEFAULT_AUTHORITY" = "delegate" ]; then
  pass "3.9b repo_classes._default is fail-closed (developer/delegate)"
else
  fail "3.9b repo_classes._default is fail-closed (developer/delegate)" \
    "got class='$DEFAULT_CLASS' authority='$DEFAULT_AUTHORITY'; an unlisted repo must never inherit authoring authority"
fi

# Test 3.9c: every class declares a recognized authority. An unrecognized or
# missing value would leave a consumer to guess, which defeats the point of
# declaring the classification at all.
BAD_AUTHORITIES=$(jq -r '
  .repo_classes.classes | to_entries[]
  | select((.value.authority // "") | IN("author", "delegate", "governed") | not)
  | "\(.key)=\(.value.authority // "<absent>")"
' "$GOVERNANCE_JSON" 2>/dev/null || echo "PARSE_ERROR")
if [ -z "$BAD_AUTHORITIES" ]; then
  pass "3.9c every repo_classes class declares a recognized authority"
else
  fail "3.9c every repo_classes class declares a recognized authority" \
    "unrecognized: $BAD_AUTHORITIES"
fi

# Test 3.10: every explicitly classified repo has an assignment. Classification
# is separate from downstream enrollment: docs-control is the source, and the
# exact self-hosted-runner exception grants delegation only, and Order of
# Operations is preregistered ahead of a separately reviewed enrollment.
CLASSIFICATION_ONLY_REPOS=(self-hosted-runner order-of-operations)
UNCLASSIFIED_REPOS=""
GOVERNED_REPOS=$(
  {
    jq -r '.[]' "$DOWNSTREAM_REPOS"
    echo "docs-control"
    printf '%s\n' "${CLASSIFICATION_ONLY_REPOS[@]}"
  } | sort -u
)
while IFS= read -r repo; do
  [ -z "$repo" ] && continue
  if ! jq -e --arg r "$repo" '.repo_classes.repos | has($r)' "$GOVERNANCE_JSON" >/dev/null 2>&1; then
    UNCLASSIFIED_REPOS="${UNCLASSIFIED_REPOS} ${repo}"
  fi
done <<<"$GOVERNED_REPOS"

if [ -z "$UNCLASSIFIED_REPOS" ]; then
  pass "3.10 every governed repo has a repo_classes assignment"
else
  fail "3.10 every governed repo has a repo_classes assignment" \
    "unclassified:${UNCLASSIFIED_REPOS}"
fi

# Test 3.10a: the classification-only exception must remain developer/delegate.
classification_only_contract() {
  jq -e '
    .repo_classes as $rc |
    $rc.repos["self-hosted-runner"] == "developer" and
    $rc.classes.developer.authority == "delegate" and
    $rc.classes.developer.delegate_to == "claude-code|codex"
  ' >/dev/null
}
if classification_only_contract <"$GOVERNANCE_JSON"; then
  pass "3.10a self-hosted-runner is explicitly developer/delegate"
else
  fail "3.10a self-hosted-runner is explicitly developer/delegate" \
    "classification-only registration must not grant direct authoring authority"
fi

# Verify missing, wrong-class, wrong-authority and wrong-delegate fixtures fail.
for mutation in \
  'del(.repo_classes.repos["self-hosted-runner"])' \
  '.repo_classes.repos["self-hosted-runner"] = "content"' \
  '.repo_classes.classes.developer.authority = "author"' \
  '.repo_classes.classes.developer.delegate_to = "unknown"'; do
  if jq "$mutation" "$GOVERNANCE_JSON" | classification_only_contract; then
    fail "3.10a classification-only contract rejects $mutation" \
      "invalid classification fixture was accepted"
  else
    pass "3.10a classification-only contract rejects $mutation"
  fi
done

# Test 3.10b: classification must not silently enroll this infrastructure repo.
if jq -e 'index("self-hosted-runner") == null' "$DOWNSTREAM_REPOS" >/dev/null; then
  pass "3.10b self-hosted-runner remains outside downstream enrollment"
else
  fail "3.10b self-hosted-runner remains outside downstream enrollment" \
    "classification-only registration must not change managed-file inventory"
fi

# Test 3.10c: preregistration grants the exact content and governance roles.
order_of_operations_contract() {
  jq -e --slurpfile settings "$REPO_ROOT/.github/config/repo-settings.json" '
    .repo_classes as $rc |
    $rc.repos["order-of-operations"] == "content" and
    $rc.classes.content.authority == "author" and
    $settings[0].secrets_manifest.repo_roles["order-of-operations"] == ["governance"]
  ' >/dev/null
}
if order_of_operations_contract <"$GOVERNANCE_JSON"; then
  pass "3.10c order-of-operations is explicitly content/author with the governance role"
else
  fail "3.10c order-of-operations is explicitly content/author with the governance role" \
    "the preregistration must resolve the exact authoring authority and secret role"
fi
for mutation in \
  'del(.repo_classes.repos["order-of-operations"])' \
  '.repo_classes.repos["order-of-operations"] = "developer"' \
  '.repo_classes.classes.content.authority = "delegate"'; do
  if jq "$mutation" "$GOVERNANCE_JSON" | order_of_operations_contract; then
    fail "3.10c order-of-operations contract rejects $mutation" "invalid fixture was accepted"
  else
    pass "3.10c order-of-operations contract rejects $mutation"
  fi
done

# Test 3.11: reject assignments outside the exact classification set, including
# typo names; the exception above is one reviewed name, never a wildcard.
UNKNOWN_ASSIGNMENTS=""
ASSIGNED_REPOS=$(jq -r '.repo_classes.repos | keys[]' "$GOVERNANCE_JSON" 2>/dev/null || true)
while IFS= read -r repo; do
  [ -z "$repo" ] && continue
  if ! grep -qxF "$repo" <<<"$GOVERNED_REPOS"; then
    UNKNOWN_ASSIGNMENTS="${UNKNOWN_ASSIGNMENTS} ${repo}"
  fi
done <<<"$ASSIGNED_REPOS"

if [ -z "$UNKNOWN_ASSIGNMENTS" ]; then
  pass "3.11 no repo_classes assignment outside the governed set"
else
  fail "3.11 no repo_classes assignment outside the governed set" \
    "not in the explicit classification set:${UNKNOWN_ASSIGNMENTS}"
fi

# Verify near-name and unrelated exceptions are not implicitly authorized.
for repo in self-hosted-runner-extra order-of-operations-extra unregistered-repository; do
  if grep -qxF "$repo" <<<"$GOVERNED_REPOS"; then
    fail "3.11a classification set rejects $repo" "unknown name was accepted"
  else
    pass "3.11a classification set rejects $repo"
  fi
done

# ════════════════════════════════════════════════════════════════════
# SECTION 4: Hook Behavior — Self-Exclusion
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 4: Hook Self-Exclusion (docs-control) ==="

# Test 4.1: hook allows edits in docs-control itself
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(cd "$REPO_ROOT" && echo '{"tool_input":{"file_path":"CONTRIBUTING.md"}}' |
  bash .claude/hooks/protect-managed-files.sh 2>&1) || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "4.1 self-exclusion: protected file allowed in docs-control"

# Test 4.2: no BLOCKED message in docs-control
assert_not_contains "$OUTPUT" "BLOCKED" "4.2 self-exclusion: no BLOCKED message in docs-control"

# Test 4.3: hook blocks repos with similar names (substring bypass prevention)
EVIL_DOWN="$TMPDIR_BASE/evil-downstream"
mkdir -p "$EVIL_DOWN/.claude/hooks"
cp "$HOOK_SCRIPT" "$EVIL_DOWN/.claude/hooks/"
cp "$GOVERNANCE_JSON" "$EVIL_DOWN/.claude/"
(
  cd "$EVIL_DOWN"
  git init -q
  git remote add origin https://github.com/evil/docs-control-fork.git
)
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$EVIL_DOWN" "CLAUDE.md") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "4.3 substring bypass: evil/docs-control-fork is NOT self-excluded"

# Test 4.4: hook blocks repos with docs-control as substring prefix
EVIL_DOWN2="$TMPDIR_BASE/evil-downstream2"
mkdir -p "$EVIL_DOWN2/.claude/hooks"
cp "$HOOK_SCRIPT" "$EVIL_DOWN2/.claude/hooks/"
cp "$GOVERNANCE_JSON" "$EVIL_DOWN2/.claude/"
(
  cd "$EVIL_DOWN2"
  git init -q
  git remote add origin https://github.com/f5-sales-demo/docs-control-utils.git
)
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$EVIL_DOWN2" "CLAUDE.md") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "4.4 substring bypass: docs-control-utils is NOT self-excluded"

# Test 4.5: self-exclusion works with SSH remote URL format
SSH_DOWN="$TMPDIR_BASE/ssh-downstream"
mkdir -p "$SSH_DOWN/.claude/hooks"
cp "$HOOK_SCRIPT" "$SSH_DOWN/.claude/hooks/"
cp "$GOVERNANCE_JSON" "$SSH_DOWN/.claude/"
(
  cd "$SSH_DOWN"
  git init -q
  git remote add origin git@github.com:f5-sales-demo/docs-control.git
)
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$SSH_DOWN" "CONTRIBUTING.md") || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "4.5 self-exclusion works with SSH remote URL"

# ════════════════════════════════════════════════════════════════════
# SECTION 5: Hook Behavior — Blocking Protected Files
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5: Blocking Protected Files (downstream) ==="

setup_downstream

# Test each category of protected file
PROTECTED_TEST_CASES=(
  "CLAUDE.md"
  "AGENTS.md"
  "CONTRIBUTING.md"
  ".agents/skills/demo-components/SKILL.md"
  ".agents/skills/demo-components/agents/openai.yaml"
  ".gitignore"
  ".pre-commit-config.yaml"
  ".github/workflows/super-linter.yml"
  ".github/PULL_REQUEST_TEMPLATE.md"
  ".github/ISSUE_TEMPLATE/bug_report.md"
  "biome.json"
  ".editorconfig"
  "LICENSE"
  "README.md"
  ".claude/settings.json"
  ".claude/governance.json"
  ".claude/hooks/protect-managed-files.sh"
)

for file in "${PROTECTED_TEST_CASES[@]}"; do
  OUTPUT=""
  EXIT_CODE=0
  OUTPUT=$(run_hook "$DOWNSTREAM" "$file") || EXIT_CODE=$?
  assert_exit_code 2 "$EXIT_CODE" "5.x block: $file"
  assert_contains "$OUTPUT" "BLOCKED" "5.x message: $file shows BLOCKED"
  assert_contains "$OUTPUT" "docs-control" "5.x message: $file mentions docs-control"
done

# ════════════════════════════════════════════════════════════════════
# SECTION 5.5: Hook Behavior — Per-Repo skip_files Opt-Out
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 5.5: Per-Repo skip_files Opt-Out ==="

# Setup a second downstream whose origin points at xcsh (the repo with opt-outs)
XCSH_DOWN="$TMPDIR_BASE/xcsh-downstream"
mkdir -p "$XCSH_DOWN/.claude/hooks"
cp "$HOOK_SCRIPT" "$XCSH_DOWN/.claude/hooks/"
cp "$GOVERNANCE_JSON" "$XCSH_DOWN/.claude/"
(
  cd "$XCSH_DOWN"
  git init -q
  git remote add origin https://github.com/f5-sales-demo/xcsh.git
)

# Test 5.5.x: opted-out files are allowed for the opted-out repo
XCSH_SKIP_FILES=$(jq -r '.skip_files.xcsh[]?' "$GOVERNANCE_JSON" 2>/dev/null || echo "")
if [ -n "$XCSH_SKIP_FILES" ]; then
  while IFS= read -r skip_file; do
    [ -z "$skip_file" ] && continue
    OUTPUT=""
    EXIT_CODE=0
    OUTPUT=$(run_hook "$XCSH_DOWN" "$skip_file") || EXIT_CODE=$?
    assert_exit_code 0 "$EXIT_CODE" "5.5 opt-out allowed for xcsh: $skip_file"
    assert_not_contains "$OUTPUT" "BLOCKED" "5.5 opt-out no BLOCKED for xcsh: $skip_file"
  done <<<"$XCSH_SKIP_FILES"
else
  pass "5.5 (skipped: no skip_files.xcsh entries in governance.json)"
fi

# Test 5.5.N: non-opted-out protected files are STILL blocked for xcsh
# AGENTS.md is managed but not in xcsh's skip_files, so it must remain blocked.
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$XCSH_DOWN" "AGENTS.md") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "5.5 non-opted-out AGENTS.md still blocked for xcsh"
assert_contains "$OUTPUT" "BLOCKED" "5.5 non-opted-out AGENTS.md shows BLOCKED for xcsh"

# Test 5.5.N+1: a different downstream (was) is NOT opted out of biome.json
# The existing $DOWNSTREAM (origin=was) should still block biome.json.
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "biome.json") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "5.5 was (not opted-out) still blocks biome.json"

# ════════════════════════════════════════════════════════════════════
# SECTION 6: Hook Behavior — Allowing Non-Protected Files
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 6: Allowing Non-Protected Files (downstream) ==="

NON_PROTECTED_TEST_CASES=(
  "docs/index.mdx"
  "src/components/Header.astro"
  "astro.config.mjs"
  "package.json"
  "tsconfig.json"
  ".env"
  "docs/demo/phase-1.md"
  "DEMO_PRODUCT_EXPERTISE.md"
)

for file in "${NON_PROTECTED_TEST_CASES[@]}"; do
  OUTPUT=""
  EXIT_CODE=0
  OUTPUT=$(run_hook "$DOWNSTREAM" "$file") || EXIT_CODE=$?
  assert_exit_code 0 "$EXIT_CODE" "6.x allow: $file"
  assert_not_contains "$OUTPUT" "BLOCKED" "6.x no block message: $file"
done

# ════════════════════════════════════════════════════════════════════
# SECTION 7: Hook Behavior — Path Normalization
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 7: Path Normalization ==="

# Test 7.1: ./ prefix is stripped
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "./CLAUDE.md") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "7.1 ./ prefix stripped: ./CLAUDE.md blocked"

# Test 7.2: absolute path is normalized to repo-relative
ABS_PATH="$DOWNSTREAM/CONTRIBUTING.md"
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "$ABS_PATH") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "7.2 absolute path normalized: $ABS_PATH blocked"

# Test 7.3: nested ./ prefix in subdirectory
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "./.github/workflows/super-linter.yml") || EXIT_CODE=$?
assert_exit_code 2 "$EXIT_CODE" "7.3 ./ prefix in subdir: ./.github/workflows/super-linter.yml blocked"

# ════════════════════════════════════════════════════════════════════
# SECTION 8: Hook Behavior — Edge Cases
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 8: Edge Cases ==="

# Test 8.1: empty file_path
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(cd "$DOWNSTREAM" && echo '{"tool_input":{"file_path":""}}' |
  bash .claude/hooks/protect-managed-files.sh 2>&1) || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "8.1 empty file_path: allowed (exit 0)"

# Test 8.2: missing file_path key
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(cd "$DOWNSTREAM" && echo '{"tool_input":{"content":"hello"}}' |
  bash .claude/hooks/protect-managed-files.sh 2>&1) || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "8.2 missing file_path key: allowed (exit 0)"

# Test 8.3: missing governance.json (graceful fallback)
mv "$DOWNSTREAM/.claude/governance.json" "$DOWNSTREAM/.claude/governance.json.bak"
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "CLAUDE.md") || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "8.3 missing governance.json: allowed (exit 0)"
mv "$DOWNSTREAM/.claude/governance.json.bak" "$DOWNSTREAM/.claude/governance.json"

# Test 8.4: partial path match does NOT trigger (e.g., "CLAUDE.md.bak")
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "CLAUDE.md.bak") || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "8.4 partial match CLAUDE.md.bak: allowed (not protected)"

# Test 8.5: similar but different path (e.g., "my-CONTRIBUTING.md")
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "my-CONTRIBUTING.md") || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "8.5 similar path my-CONTRIBUTING.md: allowed (not protected)"

# Test 8.6: malformed JSON input (should not crash)
OUTPUT=""
EXIT_CODE=0
OUTPUT=$(cd "$DOWNSTREAM" && echo 'not json at all' |
  bash .claude/hooks/protect-managed-files.sh 2>&1) || EXIT_CODE=$?
assert_exit_code 0 "$EXIT_CODE" "8.6 malformed JSON input: allowed (exit 0, no crash)"

# ════════════════════════════════════════════════════════════════════
# SECTION 9: Hook Error Message Quality
# ════════════════════════════════════════════════════════════════════
echo ""
echo "=== Section 9: Error Message Quality ==="

OUTPUT=""
EXIT_CODE=0
OUTPUT=$(run_hook "$DOWNSTREAM" "CONTRIBUTING.md") || EXIT_CODE=$?
assert_contains "$OUTPUT" "BLOCKED" "9.1 message starts with BLOCKED"
assert_contains "$OUTPUT" "CONTRIBUTING.md" "9.2 message includes the file name"
assert_contains "$OUTPUT" "f5-sales-demo/docs-control" "9.3 message includes source repo"
assert_contains "$OUTPUT" "https://github.com/f5-sales-demo/docs-control" "9.4 message includes issue URL"
assert_contains "$OUTPUT" "governance.json" "9.5 message references governance manifest"
assert_contains "$OUTPUT" "synced to all downstream repos" "9.6 message explains auto-sync"

# NOTE: A former "Section 10: CLAUDE.md Content" asserted the exact wording and
# line count of CLAUDE.md. Those checks were out of scope for a protect-managed-
# files hook test and brittle against a human-maintained doc (they broke as
# CLAUDE.md legitimately evolved past the arbitrary caps), so they were removed.
# This suite's scope is JSON validity, file integrity, governance-manifest
# consistency, and hook behavior — not documentation prose.

# ════════════════════════════════════════════════════════════════════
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
