#!/usr/bin/env node
'use strict';

// Central, deliberately serial fleet reconciler.  It owns all GitHub mutations
// so downstream repositories never need a governance dispatcher or token.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { GitHubRetryDeferredError, requestGitHubApi } = require('./github-api-resilience.cjs');

const SHA = /^[0-9a-f]{40}$/;
const MODES = new Set(['dry-run', 'pilot', 'full']);
const BRANCH_PREFIXES = new Set(['governance/reconcile', 'governance/bootstrap', 'governance/sync-managed-files']);
const ACTIVE_PR_LIMIT = 2;
const WRITE_GAP_MS = 1000;

function fail(message) {
  throw new Error(message);
}
function requireSha(value, name = 'source SHA') {
  if (!SHA.test(value || '')) fail(`${name} must be a full lowercase commit SHA`);
  return value;
}
function parseSelection(value, inventory) {
  if (!value) return inventory;
  const selected = [...new Set(value.split(',').filter(Boolean))];
  if (!selected.length || selected.some((name) => !inventory.includes(name))) fail('repository selection is invalid');
  return selected;
}
function repositoryApplies(entry, repo, skipFiles) {
  if ((entry.only_repos || []).length && !entry.only_repos.includes(repo)) return false;
  return !(skipFiles[repo] || []).includes(entry.dest);
}
function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`;
  if (value && typeof value === 'object')
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`)
      .join(',')}}`;
  return JSON.stringify(value);
}
function manifestStateDigest(files, absentPaths) {
  return `sha256:${crypto
    .createHash('sha256')
    .update(canonicalJson({ files, absent_paths: absentPaths }))
    .digest('hex')}`;
}
function validateManifest(config, manifest) {
  if (
    !manifest ||
    manifest.schema_version !== 2 ||
    !SHA.test(manifest.source_commit || '') ||
    !Array.isArray(manifest.files) ||
    !Array.isArray(manifest.absent_paths) ||
    typeof manifest.state_digest !== 'string'
  )
    fail('managed manifest schema version 2 is required');
  const configFiles = config.managed_files?.files || [];
  const configPaths = configFiles.map((entry) => entry.dest).sort();
  const manifestPaths = manifest.files.map((entry) => entry?.path);
  const configAbsent = [...(config.managed_files?.absent_files || [])].sort();
  const safePath = (value) =>
    typeof value === 'string' &&
    /^[A-Za-z0-9._/-]+$/.test(value) &&
    !value.startsWith('/') &&
    value.split('/').every((part) => part && part !== '.' && part !== '..');
  if (
    JSON.stringify(manifestPaths) !== JSON.stringify([...manifestPaths].sort()) ||
    new Set(manifestPaths).size !== manifestPaths.length ||
    JSON.stringify(manifest.absent_paths) !== JSON.stringify([...manifest.absent_paths].sort()) ||
    new Set(manifest.absent_paths).size !== manifest.absent_paths.length ||
    manifestPaths.some((entry) => !safePath(entry)) ||
    manifest.absent_paths.some((entry) => !safePath(entry)) ||
    manifestPaths.some((entry) => manifest.absent_paths.includes(entry))
  )
    fail('managed manifest present and absent paths must be sorted and unique');
  if (
    JSON.stringify(configPaths) !== JSON.stringify(manifestPaths) ||
    JSON.stringify(configAbsent) !== JSON.stringify(manifest.absent_paths)
  )
    fail('managed configuration and manifest paths disagree');
  const source = new Map(configFiles.map((entry) => [entry.dest, entry.src]));
  for (const receipt of manifest.files) {
    if (
      !receipt ||
      JSON.stringify(Object.keys(receipt).sort()) !== JSON.stringify(['mode', 'path', 'sha', 'size', 'src']) ||
      source.get(receipt.path) !== receipt.src ||
      !SHA.test(receipt.sha || '') ||
      !['100644', '100755'].includes(receipt.mode) ||
      !Number.isSafeInteger(receipt.size) ||
      receipt.size < 0
    )
      fail(`invalid manifest receipt for ${receipt?.path || 'unknown path'}`);
  }
  if (manifest.state_digest !== manifestStateDigest(manifest.files, manifest.absent_paths))
    fail('managed manifest state digest is invalid');
  return manifest;
}
function desiredEntries(config, manifest, repo) {
  validateManifest(config, manifest);
  const source = new Map((config.managed_files.files || []).map((entry) => [entry.dest, entry]));
  const skip = config.managed_files.skip_files || {};
  const files = [];
  for (const receipt of manifest.files) {
    const entry = source.get(receipt.path);
    if (!entry || !repositoryApplies(entry, repo, skip)) continue;
    files.push({ path: receipt.path, sha: receipt.sha, mode: receipt.mode, src: receipt.src });
  }
  const readmeSource = config.readme_sources?.[repo];
  if (readmeSource && !(skip[repo] || []).includes('README.md')) {
    if (!/^content\/[a-z0-9-]+\/README\.md$/.test(readmeSource)) fail('invalid canonical README source');
    if (files.some((entry) => entry.path === 'README.md')) fail('duplicate canonical README destination');
    const bytes = fs.readFileSync(path.join(__dirname, '..', readmeSource));
    const sha = crypto
      .createHash('sha1')
      .update(Buffer.from(`blob ${bytes.length}\0`))
      .update(bytes)
      .digest('hex');
    files.push({ path: 'README.md', sha, mode: '100644', src: readmeSource });
    files.sort((left, right) => left.path.localeCompare(right.path));
  }
  const deletes = manifest.absent_paths.filter((entry) => !(skip[repo] || []).includes(entry));
  for (const entry of source.values()) {
    const absentRepos = entry.absent_repos ?? [];
    if (
      !Array.isArray(absentRepos) ||
      absentRepos.some((name) => typeof name !== 'string' || !/^[a-z0-9][a-z0-9.-]*$/.test(name))
    )
      fail('managed absent_repos must be an array of repository names');
    if (!absentRepos.includes(repo)) continue;
    if (repositoryApplies(entry, repo, {})) fail(`managed path cannot be present and absent in ${repo}: ${entry.dest}`);
    if (!(skip[repo] || []).includes(entry.dest)) deletes.push(entry.dest);
  }
  return { files, deletes: [...new Set(deletes)].sort() };
}
function parseManagedPaths(value, config, manifest) {
  validateManifest(config, manifest);
  if (value === undefined || value === '') return null;
  let paths;
  try {
    paths = JSON.parse(value);
  } catch {
    fail('managed paths must be a JSON array');
  }
  const allowed = new Set([...manifest.files.map((entry) => entry.path), ...manifest.absent_paths]);
  if (
    !Array.isArray(paths) ||
    !paths.length ||
    new Set(paths).size !== paths.length ||
    paths.some((entry) => typeof entry !== 'string' || !allowed.has(entry))
  )
    fail('managed paths must be non-empty, unique canonical manifest paths');
  return paths.sort();
}
function selectManagedEntries(desired, paths) {
  if (paths === null) return desired;
  const selected = new Set(paths);
  return {
    files: desired.files.filter((entry) => selected.has(entry.path)),
    deletes: desired.deletes.filter((entry) => selected.has(entry)),
  };
}
async function verifyScopedSource(api, owner, config, manifest, sourceSha, sourceRoot) {
  if (manifest.source_commit !== sourceSha) fail('scoped source must match the complete manifest source');
  const repository = config.managed_files?.source_repo || `${owner}/docs-control`;
  validateSourceRepository(owner, repository);
  const root = fs.realpathSync(sourceRoot);
  const buffers = new Map();
  const files = manifest.files.map((entry) => ({ ...entry, path: entry.src }));
  if (
    new Set(files.map((entry) => entry.path)).size !== files.length ||
    files.some(
      (entry) =>
        !/^[A-Za-z0-9._/-]+$/.test(entry.path) ||
        entry.path.startsWith('/') ||
        entry.path.split('/').some((part) => !part || part === '.' || part === '..'),
    )
  )
    fail('scoped source paths are unsafe or ambiguous');
  for (const entry of files) {
    const file = path.join(root, entry.path);
    const info = fs.lstatSync(file);
    if (!info.isFile() || info.isSymbolicLink() || fs.realpathSync(file) !== file)
      fail('scoped source file custody differs');
    const bytes = fs.readFileSync(file);
    const blob = crypto
      .createHash('sha1')
      .update(Buffer.from(`blob ${bytes.length}\0`))
      .update(bytes)
      .digest('hex');
    if (blob !== entry.sha || bytes.length !== entry.size) fail('scoped source blob digest differs');
    buffers.set(entry.src, bytes);
  }
  const tree = await readManagedTree(api, owner, repository.split('/')[1], sourceSha, { files, deletes: [] });
  if (contentDiff(tree, { files, deletes: [] }).length) fail('scoped source tree differs from the complete manifest');
  return buffers;
}
function contentDiff(tree, desired) {
  const actual = new Map(
    (tree.tree || []).filter((entry) => entry.type === 'blob').map((entry) => [entry.path, entry]),
  );
  const changes = [];
  for (const wanted of desired.files) {
    const current = actual.get(wanted.path);
    if (!current || current.sha !== wanted.sha || current.mode !== wanted.mode)
      changes.push({ ...wanted, action: 'upsert' });
  }
  for (const absent of desired.deletes) if (actual.has(absent)) changes.push({ path: absent, action: 'delete' });
  return changes.sort((a, b) => a.path.localeCompare(b.path));
}
async function readManagedTree(api, owner, repo, revision, desired) {
  const endpoint = `repos/${owner}/${repo}/git/trees/${revision}`;
  const recursive = await api.request(`${endpoint}?recursive=1`, {
    operationName: `read managed tree for ${repo}`,
  });
  if (!Array.isArray(recursive?.tree) || typeof recursive.truncated !== 'boolean')
    fail(`managed tree response is malformed for ${repo}`);
  if (!recursive.truncated) return recursive;

  // GitHub caps recursive trees for large repositories. Read only paths governed
  // by this manifest so omitted entries cannot be mistaken for missing files.
  const root = await api.request(endpoint, { operationName: `read managed root tree for ${repo}` });
  if (!Array.isArray(root?.tree) || root.truncated !== false) fail(`managed root tree is incomplete for ${repo}`);
  const cache = new Map();
  const paths = [...new Set([...desired.files.map((file) => file.path), ...desired.deletes])].sort();
  const files = [];
  for (const path of paths) {
    const parts = path.split('/');
    let entries = root.tree;
    for (let index = 0; index < parts.length; index += 1) {
      const entry = entries.find((item) => item.path === parts[index]);
      if (!entry) break;
      if (index === parts.length - 1) {
        if (entry.type === 'blob') files.push({ ...entry, path });
        break;
      }
      if (entry.type !== 'tree') break;
      let subtree = cache.get(entry.sha);
      if (!subtree) {
        subtree = await api.request(`repos/${owner}/${repo}/git/trees/${entry.sha}`, {
          operationName: `read managed subtree for ${repo}`,
        });
        if (!Array.isArray(subtree?.tree) || subtree.truncated !== false)
          fail(`managed subtree is incomplete for ${repo}`);
        cache.set(entry.sha, subtree);
      }
      entries = subtree.tree;
    }
  }
  return { tree: files, truncated: false };
}

function reconciliationBranchPrefix(value = 'governance/reconcile') {
  if (!BRANCH_PREFIXES.has(value)) fail('reconciliation branch prefix is invalid');
  return value;
}
function branchName(sourceSha, repo, prefix = 'governance/sync-managed-files') {
  const approvedPrefix = reconciliationBranchPrefix(prefix);
  if (approvedPrefix === 'governance/sync-managed-files') {
    // Downstream developer-owned governance guards recognize this exact form.
    // The repository-derived positive number makes the ref deterministic without
    // exposing an arbitrary caller-controlled suffix.
    const repositoryId = crypto.createHash('sha256').update(repo).digest().readUInt32BE(0) || 1;
    return `${approvedPrefix}-${sourceSha.slice(0, 12)}-${repositoryId}-1`;
  }
  return `${approvedPrefix}-${sourceSha.slice(0, 12)}-${repo}`;
}
function isReconciliationBranch(ref) {
  return [...BRANCH_PREFIXES].some((prefix) => ref?.startsWith(`${prefix}-`));
}
function marker(sourceSha, desiredTree) {
  return `<!-- governance-reconciler source=${sourceSha} desired-tree=${desiredTree} -->`;
}
function issueTitle(sourceSha) {
  return `Governance reconciliation @ ${sourceSha.slice(0, 12)}`;
}
function managedCommitMessage(sourceSha) {
  // Protected targets require their real pull-request workflows.  Do not add a
  // skip-CI marker here: GitHub would suppress those checks before they can
  // satisfy branch protection.
  return `chore: reconcile governed files @ ${sourceSha.slice(0, 12)}`;
}

class ApiQueue {
  constructor({
    token,
    fetch,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
    now = () => Date.now(),
  }) {
    this.token = token;
    this.fetch = fetch;
    this.sleep = sleep;
    this.now = now;
    this.lastWrite = -Infinity;
  }
  async request(endpoint, options = {}) {
    const method = options.method || 'GET';
    const isWrite = !['GET', 'HEAD', 'OPTIONS'].includes(method);
    if (isWrite) {
      const wait = Math.max(0, WRITE_GAP_MS - (this.now() - this.lastWrite));
      if (wait) await this.sleep(wait);
    }
    const headers = { ...(options.headers || {}) };
    const data = await requestGitHubApi(endpoint, {
      token: this.token,
      fetch: this.fetch,
      method,
      body: options.body,
      headers,
      operationName: options.operationName || `${method} ${endpoint}`,
      totalWaitBudgetSeconds: 900,
    });
    if (isWrite) this.lastWrite = this.now();
    return data;
  }
}

async function activeGovernancePrs(api, owner, inventory, retired = new Set()) {
  let active = 0;
  for (const repo of inventory) {
    const prs = await api.request(`repos/${owner}/${repo}/pulls?state=open&per_page=100`, {
      operationName: `list reconciliation PRs for ${repo}`,
    });
    active += prs.filter((pr) => isReconciliationBranch(pr.head?.ref) && !retired.has(`${repo}#${pr.number}`)).length;
  }
  return active;
}

async function listAll(api, endpoint, operationName) {
  const separator = endpoint.includes('?') ? '&' : '?';
  const items = [];
  for (let page = 1; ; page += 1) {
    const batch = await api.request(`${endpoint}${separator}per_page=100&page=${page}`, {
      operationName: `${operationName} page ${page}`,
    });
    if (!Array.isArray(batch)) fail(`${operationName} returned malformed pagination data`);
    items.push(...batch);
    if (batch.length < 100) return items;
  }
}

function reconciliationMarker(body) {
  return body?.match(/<!-- governance-reconciler source=[0-9a-f]{40} desired-tree=[0-9a-f]{64} -->/)?.[0];
}

function reconciliationOwnership(pr, owner, repo) {
  const match =
    typeof pr?.body === 'string' &&
    pr.body.match(
      /^<!-- governance-reconciler source=([0-9a-f]{40}) desired-tree=([0-9a-f]{64}) -->\n\nCloses #([1-9][0-9]*)$/,
    );
  if (!match) fail(`reconciliation PR ownership metadata is invalid for ${repo}`);
  const [, sourceSha, desiredTree, issueText] = match;
  const issue = Number(issueText);
  const expectedBranches = [...BRANCH_PREFIXES].map((prefix) => branchName(sourceSha, repo, prefix));
  if (
    !Number.isSafeInteger(issue) ||
    issue < 1 ||
    !Number.isSafeInteger(pr.number) ||
    pr.number < 1 ||
    typeof pr.user?.login !== 'string' ||
    !pr.user.login ||
    pr.title !== issueTitle(sourceSha) ||
    pr.base?.ref !== 'main' ||
    pr.head?.repo?.full_name !== `${owner}/${repo}` ||
    !SHA.test(pr.head?.sha || '') ||
    !expectedBranches.includes(pr.head?.ref)
  )
    fail(`reconciliation PR ownership metadata is invalid for ${repo}`);
  return { sourceSha, desiredTree, issue, branch: pr.head.ref, headSha: pr.head.sha };
}

async function verifyReconciliationOwner(api, owner, repo, pr) {
  const ownership = reconciliationOwnership(pr, owner, repo);
  const commits = await listAll(
    api,
    `repos/${owner}/${repo}/pulls/${pr.number}/commits`,
    `verify reconciliation commit for ${repo}#${pr.number}`,
  );
  if (
    commits.length !== 1 ||
    commits[0]?.sha !== ownership.headSha ||
    commits[0]?.parents?.length !== 1 ||
    commits[0]?.commit?.message !== managedCommitMessage(ownership.sourceSha)
  )
    fail(`reconciliation PR commit is invalid for ${repo}#${pr.number}`);
  const issue = await api.request(`repos/${owner}/${repo}/issues/${ownership.issue}`, {
    operationName: `verify reconciliation tracker for ${repo}#${pr.number}`,
  });
  const expectedIssueBody = `${marker(ownership.sourceSha, ownership.desiredTree)}\n\nCentral reconciliation of managed files.`;
  if (
    issue?.number !== ownership.issue ||
    issue?.pull_request ||
    issue?.state !== 'open' ||
    issue?.user?.login !== pr.user.login ||
    issue?.title !== issueTitle(ownership.sourceSha) ||
    issue?.body !== expectedIssueBody
  )
    fail(`reconciliation tracker issue is invalid for ${repo}#${pr.number}`);
  return ownership;
}

function validateSourceRepository(owner, sourceRepository) {
  const sourceParts = sourceRepository?.split('/') || [];
  if (
    sourceParts.length !== 2 ||
    sourceParts[0] !== owner ||
    sourceParts.some((part) => !/^[A-Za-z0-9_.-]+$/.test(part))
  )
    fail('managed source repository is invalid');
}

async function retireSupersededContentPrs({ api, owner, sourceRepository, sourceSha, repos, mode }) {
  requireSha(sourceSha);
  validateSourceRepository(owner, sourceRepository);
  if (!MODES.has(mode)) fail('mode must be dry-run, pilot, or full');
  const verified = [];
  const comparisons = new Map();
  for (const repo of repos) {
    const pulls = await listAll(api, `repos/${owner}/${repo}/pulls?state=open`, `list reconciliation PRs for ${repo}`);
    const current = [];
    for (const pr of pulls.filter((entry) => isReconciliationBranch(entry.head?.ref))) {
      const ownership = await verifyReconciliationOwner(api, owner, repo, pr);
      if (ownership.sourceSha === sourceSha) {
        current.push(pr.number);
        verified.push({ repo, pull: pr.number, issue: ownership.issue, sourceSha, status: 'current' });
        continue;
      }
      let comparison = comparisons.get(ownership.sourceSha);
      if (!comparison) {
        comparison = await api.request(`repos/${sourceRepository}/compare/${ownership.sourceSha}...${sourceSha}`, {
          operationName: `verify superseded reconciliation source ${ownership.sourceSha}`,
        });
        comparisons.set(ownership.sourceSha, comparison);
      }
      if (
        comparison?.status !== 'ahead' ||
        !Number.isSafeInteger(comparison.ahead_by) ||
        comparison.ahead_by < 1 ||
        comparison.behind_by !== 0 ||
        comparison.merge_base_commit?.sha !== ownership.sourceSha
      )
        fail(`reconciliation source ${ownership.sourceSha} is not an ancestor of ${sourceSha}`);
      verified.push({
        repo,
        pull: pr.number,
        issue: ownership.issue,
        sourceSha: ownership.sourceSha,
        branch: ownership.branch,
        status: mode === 'dry-run' ? 'would-retire' : 'retired',
      });
    }
    if (current.length > 1) fail(`multiple current reconciliation PRs exist for ${repo}`);
  }
  if (mode !== 'dry-run') {
    for (const item of verified.filter((entry) => entry.status === 'retired')) {
      await api.request(`repos/${owner}/${item.repo}/pulls/${item.pull}`, {
        method: 'PATCH',
        body: { state: 'closed' },
        operationName: `close superseded reconciliation PR ${item.repo}#${item.pull}`,
      });
      await api.request(`repos/${owner}/${item.repo}/git/refs/heads/${item.branch}`, {
        method: 'DELETE',
        operationName: `delete superseded reconciliation branch for ${item.repo}#${item.pull}`,
      });
      await api.request(`repos/${owner}/${item.repo}/issues/${item.issue}`, {
        method: 'PATCH',
        body: { state: 'closed', state_reason: 'not_planned' },
        operationName: `close superseded reconciliation tracker ${item.repo}#${item.issue}`,
      });
    }
  }
  return verified.map(({ branch: _branch, ...item }) => item);
}

async function retireCurrentContentPrs({
  api,
  owner,
  sourceRepository,
  sourceSha,
  inventory,
  selection,
  mode,
  config,
  manifest,
}) {
  requireSha(sourceSha);
  validateSourceRepository(owner, sourceRepository);
  if (!['dry-run', 'full'].includes(mode)) fail('retire-only mode must be dry-run or full');
  if (typeof selection !== 'string' || !selection.length)
    fail('retire-only requires an explicit non-empty repository selection');
  const repos = parseSelection(selection, inventory);
  validateManifest(config, manifest);
  if (manifest.source_commit !== sourceSha) fail('retire-only source must match the managed manifest source');
  const sourceCommit = await api.request(`repos/${sourceRepository}/commits/${sourceSha}`, {
    operationName: `verify managed source ${sourceSha}`,
  });
  if (sourceCommit?.sha !== sourceSha) fail(`managed source ${sourceSha} could not be verified`);

  const verified = [];
  for (const repo of repos) {
    const pulls = await listAll(api, `repos/${owner}/${repo}/pulls?state=open`, `list reconciliation PRs for ${repo}`);
    const candidates = pulls.filter((entry) => isReconciliationBranch(entry.head?.ref));
    if (candidates.length !== 1) fail(`retire-only requires exactly one reconciliation PR for ${repo}`);
    const pr = candidates[0];
    const ownership = await verifyReconciliationOwner(api, owner, repo, pr);
    if (ownership.sourceSha !== sourceSha) fail(`retire-only reconciliation source mismatch for ${repo}#${pr.number}`);
    const desired = desiredEntries(config, manifest, repo);
    const desiredTree = crypto.createHash('sha256').update(JSON.stringify(desired)).digest('hex');
    if (ownership.desiredTree !== desiredTree) fail(`retire-only desired tree mismatch for ${repo}#${pr.number}`);
    verified.push({
      repo,
      pull: pr.number,
      issue: ownership.issue,
      sourceSha,
      branch: ownership.branch,
      status: mode === 'dry-run' ? 'would-retire' : 'retired',
    });
  }

  if (mode === 'full') {
    for (const item of verified) {
      await api.request(`repos/${owner}/${item.repo}/pulls/${item.pull}`, {
        method: 'PATCH',
        body: { state: 'closed' },
        operationName: `close current reconciliation PR ${item.repo}#${item.pull}`,
      });
      await api.request(`repos/${owner}/${item.repo}/git/refs/heads/${item.branch}`, {
        method: 'DELETE',
        operationName: `delete current reconciliation branch for ${item.repo}#${item.pull}`,
      });
      await api.request(`repos/${owner}/${item.repo}/issues/${item.issue}`, {
        method: 'PATCH',
        body: { state: 'closed', state_reason: 'not_planned' },
        operationName: `close current reconciliation tracker ${item.repo}#${item.issue}`,
      });
    }
  }

  return {
    sourceSha,
    mode,
    operation: 'retire-only',
    repositories: verified.map(({ branch: _branch, ...item }) => item),
  };
}

async function closeMergedReconciliationIssues(api, owner, repo, mode) {
  const issues = await listAll(
    api,
    `repos/${owner}/${repo}/issues?state=open`,
    `list open reconciliation issues for ${repo}`,
  );
  const trackers = issues.filter(
    (issue) =>
      !issue.pull_request &&
      issue.title?.startsWith('Governance reconciliation @ ') &&
      reconciliationMarker(issue.body),
  );
  if (!trackers.length) return [];
  const pulls = await listAll(
    api,
    `repos/${owner}/${repo}/pulls?state=closed&sort=updated&direction=desc`,
    `list completed reconciliation PRs for ${repo}`,
  );
  const closed = [];
  for (const issue of trackers) {
    const note = reconciliationMarker(issue.body);
    const closingPattern = new RegExp(`^Closes #${issue.number}$`, 'm');
    const merged = pulls.find(
      (pr) =>
        pr.merged_at &&
        pr.base?.ref === 'main' &&
        isReconciliationBranch(pr.head?.ref) &&
        pr.body?.includes(note) &&
        closingPattern.test(pr.body),
    );
    if (!merged) continue;
    if (mode !== 'dry-run')
      await api.request(`repos/${owner}/${repo}/issues/${issue.number}`, {
        method: 'PATCH',
        body: { state: 'closed', state_reason: 'completed' },
        operationName: `close delivered reconciliation issue ${repo}#${issue.number}`,
      });
    closed.push({ issue: issue.number, pull: merged.number, status: mode === 'dry-run' ? 'would-close' : 'closed' });
  }
  return closed;
}

async function enableManagedAutoMerge(api, repo, pullRequestId) {
  await api.request('graphql', {
    method: 'POST',
    body: {
      query:
        'mutation($id:ID!){enablePullRequestAutoMerge(input:{pullRequestId:$id,mergeMethod:SQUASH}){pullRequest{number}}}',
      variables: { id: pullRequestId },
    },
    operationName: `enable reconciliation auto-merge for ${repo}`,
  });
}

function assertAttestableRecovery({ pr, note, changes, files, headTree, desired }) {
  if (pr.base?.ref !== 'main' || !pr.body?.includes(note) || !/^Closes #[1-9][0-9]*$/m.test(pr.body))
    fail('recovered reconciliation PR metadata is invalid');
  const expectedPaths = changes.map((change) => change.path).sort();
  const actualPaths = files
    .flatMap((file) => [
      file.filename,
      ...(file.status === 'renamed' && typeof file.previous_filename === 'string' ? [file.previous_filename] : []),
    ])
    .sort();
  if (JSON.stringify(actualPaths) !== JSON.stringify(expectedPaths))
    fail('recovered reconciliation PR contains unexpected paths');
  if (contentDiff(headTree, desired).length)
    fail('recovered reconciliation PR does not contain the desired managed tree');
}

async function createContentPr(
  api,
  {
    owner,
    repo,
    sourceSha,
    desiredTree,
    desired,
    baseSha,
    changes,
    sourceRoot,
    sourceBuffers,
    mode,
    capacityAvailable,
    branchPrefix,
  },
) {
  const branch = branchName(sourceSha, repo, branchPrefix);
  const note = marker(sourceSha, desiredTree);
  const open = await api.request(
    `repos/${owner}/${repo}/pulls?state=open&head=${owner}:${encodeURIComponent(branch)}&per_page=10`,
    { operationName: `find recovered PR for ${repo}` },
  );
  if (open.length) {
    const recovered = open[0];
    const files = await api.request(`repos/${owner}/${repo}/pulls/${recovered.number}/files?per_page=100`, {
      operationName: `verify recovered PR paths for ${repo}`,
    });
    const headTree = await readManagedTree(api, owner, repo, recovered.head.sha, desired);
    assertAttestableRecovery({ pr: recovered, note, changes, files, headTree, desired });
    if (mode !== 'dry-run') await enableManagedAutoMerge(api, repo, recovered.node_id);
    return { status: mode === 'dry-run' ? 'would-recover' : 'recovered', pr: recovered.number };
  }
  if (mode === 'dry-run') return { status: 'would-create', changes: changes.length };
  if (!capacityAvailable) return { status: 'deferred-capacity' };
  const baseTree = await api.request(`repos/${owner}/${repo}/git/commits/${baseSha}`, {
    operationName: `read base tree for ${repo}`,
  });
  const tree = changes.map((change) => {
    if (change.action === 'delete') return { path: change.path, mode: '100644', type: 'blob', sha: null };
    const bytes = sourceBuffers ? sourceBuffers.get(change.src) : fs.readFileSync(path.join(sourceRoot, change.src));
    if (!Buffer.isBuffer(bytes)) fail('scoped source buffer is missing');
    return { path: change.path, mode: change.mode, type: 'blob', content: bytes.toString('utf8') };
  });
  const createdTree = await api.request(`repos/${owner}/${repo}/git/trees`, {
    method: 'POST',
    body: { base_tree: baseTree.tree.sha, tree },
    operationName: `build managed tree for ${repo}`,
  });
  const commit = await api.request(`repos/${owner}/${repo}/git/commits`, {
    method: 'POST',
    body: {
      message: managedCommitMessage(sourceSha),
      tree: createdTree.sha,
      parents: [baseSha],
    },
    operationName: `commit managed files for ${repo}`,
  });
  await api.request(`repos/${owner}/${repo}/git/refs`, {
    method: 'POST',
    body: { ref: `refs/heads/${branch}`, sha: commit.sha },
    operationName: `create governance branch for ${repo}`,
  });
  const issues = await api.request(`repos/${owner}/${repo}/issues?state=open&per_page=100`, {
    operationName: `find reconciliation issue for ${repo}`,
  });
  let issue = issues.find(
    (item) => !item.pull_request && item.title === issueTitle(sourceSha) && item.body?.includes(note),
  );
  if (!issue)
    issue = await api.request(`repos/${owner}/${repo}/issues`, {
      method: 'POST',
      body: {
        title: issueTitle(sourceSha),
        body: `${note}\n\nCentral reconciliation of managed files.`,
        labels: ['governance'],
      },
      operationName: `create reconciliation issue for ${repo}`,
    });
  const pr = await api.request(`repos/${owner}/${repo}/pulls`, {
    method: 'POST',
    body: { title: issueTitle(sourceSha), head: branch, base: 'main', body: `${note}\n\nCloses #${issue.number}` },
    operationName: `create reconciliation PR for ${repo}`,
  });
  await enableManagedAutoMerge(api, repo, pr.node_id);
  return { status: 'created', pr: pr.number, changes: changes.length };
}

async function reconcileContent(options) {
  const {
    api,
    owner,
    sourceSha,
    mode,
    inventory,
    config,
    manifest,
    sourceRoot,
    selection,
    managedPaths,
    branchPrefix = 'governance/sync-managed-files',
  } = options;
  requireSha(sourceSha);
  if (!MODES.has(mode)) fail('mode must be dry-run, pilot, or full');
  reconciliationBranchPrefix(branchPrefix);
  const paths = parseManagedPaths(managedPaths, config, manifest);
  const sourceBuffers =
    paths !== null ? await verifyScopedSource(api, owner, config, manifest, sourceSha, sourceRoot) : null;
  const repos = parseSelection(selection, inventory);
  const archived = new Set();
  for (const repo of inventory) {
    const metadata = await api.request(`repos/${owner}/${repo}`, {
      operationName: `read archive state for ${repo}`,
    });
    if (typeof metadata?.archived !== 'boolean') fail(`archive state is missing for ${repo}`);
    if (metadata.archived) archived.add(repo);
  }
  const activeInventory = inventory.filter((repo) => !archived.has(repo));
  const writableRepos = repos.filter((repo) => !archived.has(repo));
  const retiredOwners =
    paths !== null
      ? []
      : await retireSupersededContentPrs({
          api,
          owner,
          sourceRepository: config.managed_files?.source_repo || `${owner}/docs-control`,
          sourceSha,
          repos: writableRepos,
          mode,
        });
  const retired = new Set(
    retiredOwners.filter((entry) => entry.status === 'retired').map((entry) => `${entry.repo}#${entry.pull}`),
  );
  const result = {
    sourceSha,
    mode,
    retiredOwners,
    repositories: [],
    deferred: false,
    ...(paths !== null ? { managedPaths: paths } : {}),
  };
  let active = await activeGovernancePrs(api, owner, activeInventory, retired);
  for (const repo of repos) {
    if (archived.has(repo)) {
      result.repositories.push({ repo, status: 'skipped-archived' });
      continue;
    }
    const main = await api.request(`repos/${owner}/${repo}/commits/main`, {
      operationName: `read protected main for ${repo}`,
    });
    const desired = selectManagedEntries(desiredEntries(config, manifest, repo), paths);
    const tree = await readManagedTree(api, owner, repo, main.sha, desired);
    const changes = contentDiff(tree, desired);
    const desiredTree = require('node:crypto').createHash('sha256').update(JSON.stringify(desired)).digest('hex');
    if (!changes.length) {
      const reconciledIssues = paths !== null ? [] : await closeMergedReconciliationIssues(api, owner, repo, mode);
      result.repositories.push({ repo, status: 'noop', reconciledIssues });
      continue;
    }
    const outcome = await createContentPr(api, {
      owner,
      repo,
      sourceSha,
      desiredTree,
      desired,
      baseSha: main.sha,
      changes,
      sourceRoot,
      sourceBuffers,
      mode,
      capacityAvailable: active < ACTIVE_PR_LIMIT,
      branchPrefix,
    });
    if (outcome.status === 'created') active += 1;
    if (outcome.status === 'deferred-capacity') result.deferred = true;
    result.repositories.push({ repo, ...outcome });
  }
  return result;
}

function settingsDelta(current, desired) {
  const delta = {};
  for (const [key, value] of Object.entries(desired))
    if (JSON.stringify(current[key]) !== JSON.stringify(value)) delta[key] = value;
  return delta;
}
function desiredRepositorySettings(config, repo) {
  const base = config.repository || {};
  const override = config.repo_overrides?.[repo]?.repository;
  if (override === undefined) return base;
  if (!override || typeof override !== 'object' || Array.isArray(override))
    fail(`repository settings override is malformed for ${repo}`);
  const allowed = new Set(['homepage', 'description']);
  if (Object.keys(override).some((key) => !allowed.has(key)))
    fail(`repository settings override contains unsupported fields for ${repo}`);
  return { ...base, ...override };
}
function desiredProtection(config, repo, mergeQueueActive = false) {
  const base = (config.branch_protection || []).find((entry) => entry.branch === 'main');
  if (!base) return null;
  const override = config.repo_overrides?.[repo] || {};
  const {
    self_contexts: _selfContexts,
    contexts: _configuredContexts,
    checks: _configuredChecks,
    ...requiredStatusChecks
  } = base.required_status_checks || {};
  const excludedContexts = new Set(override.excluded_required_contexts || []);
  // This reconciler only manages downstream repositories. `self_contexts`
  // documents docs-control's own unqualified workflow names; downstream
  // workflows report the qualified names in `contexts`.
  const configuredContexts = [
    ...(base.required_status_checks?.contexts || []),
    ...(override.additional_contexts || []),
  ];
  const contexts = [...new Set(configuredContexts)].filter((context) => !excludedContexts.has(context)).sort();
  const checks = contexts.map((context) => ({
    context,
    // GitHub documents -1 as an explicit any-app binding. Exact-commit central
    // statuses can then satisfy the complete repository-specific check set on
    // managed PRs, while developer PRs still have to run those same contexts.
    app_id: -1,
  }));
  checks.sort((a, b) => a.context.localeCompare(b.context) || a.app_id - b.app_id);
  return {
    enforce_admins: base.enforce_admins,
    required_status_checks: {
      ...requiredStatusChecks,
      strict: mergeQueueActive ? false : requiredStatusChecks.strict,
      contexts: [],
      checks,
    },
    required_pull_request_reviews: base.required_pull_request_reviews,
    restrictions: base.restrictions,
    required_linear_history: base.required_linear_history,
    allow_force_pushes: base.allow_force_pushes,
    allow_deletions: base.allow_deletions,
    block_creations: base.block_creations,
    required_conversation_resolution: base.required_conversation_resolution,
    lock_branch: base.lock_branch,
    allow_fork_syncing: base.allow_fork_syncing,
  };
}
function currentProtection(protection) {
  const enabled = (value) => (typeof value === 'object' ? Boolean(value.enabled) : Boolean(value));
  const identities = (items = []) =>
    items.map((item) => (typeof item === 'string' ? item : item.login || item.slug)).sort();
  const review = protection.required_pull_request_reviews;
  const normalizedReview =
    review === null
      ? null
      : {
          dismiss_stale_reviews: review?.dismiss_stale_reviews || false,
          require_code_owner_reviews: review?.require_code_owner_reviews || false,
          required_approving_review_count: review?.required_approving_review_count || 0,
          require_last_push_approval: review?.require_last_push_approval || false,
          dismissal_restrictions: {
            users: identities(review?.dismissal_restrictions?.users),
            teams: identities(review?.dismissal_restrictions?.teams),
          },
          bypass_pull_request_allowances: {
            users: identities(review?.bypass_pull_request_allowances?.users),
            teams: identities(review?.bypass_pull_request_allowances?.teams),
            apps: identities(review?.bypass_pull_request_allowances?.apps),
          },
        };
  const normalizedRestrictions = {
    users: identities(protection.restrictions?.users),
    teams: identities(protection.restrictions?.teams),
    apps: identities(protection.restrictions?.apps),
  };
  const restrictions =
    protection.restrictions === null || Object.values(normalizedRestrictions).every((items) => items.length === 0)
      ? null
      : normalizedRestrictions;
  const checks = [...(protection.required_status_checks?.checks || [])]
    .map((check) => ({ context: check.context, app_id: check.app_id ?? -1 }))
    .sort((a, b) => a.context.localeCompare(b.context) || a.app_id - b.app_id);
  return {
    enforce_admins: enabled(protection.enforce_admins),
    required_status_checks: protection.required_status_checks && {
      strict: protection.required_status_checks.strict,
      contexts: checks.length ? [] : [...(protection.required_status_checks.contexts || [])].sort(),
      checks,
    },
    required_pull_request_reviews: normalizedReview,
    restrictions,
    required_linear_history: enabled(protection.required_linear_history),
    allow_force_pushes: enabled(protection.allow_force_pushes),
    allow_deletions: enabled(protection.allow_deletions),
    block_creations: enabled(protection.block_creations),
    required_conversation_resolution: enabled(protection.required_conversation_resolution),
    lock_branch: enabled(protection.lock_branch),
    allow_fork_syncing: enabled(protection.allow_fork_syncing),
  };
}
function aggregateProtection(protection) {
  if (!protection) return protection;
  const status = protection.required_status_checks;
  return {
    ...protection,
    required_status_checks:
      status === null
        ? null
        : {
            strict: status.strict,
            contexts: (status.checks || []).map((check) => check.context).sort(),
          },
  };
}
async function readCurrentProtection(api, owner, repo) {
  try {
    const protection = await api.request(`repos/${owner}/${repo}/branches/main/protection`, {
      operationName: `read branch protection for ${repo}`,
    });
    return currentProtection(protection);
  } catch (error) {
    if (error?.status === 404 && error?.message === 'Branch not protected') return null;
    throw error;
  }
}
// Operators activate and remove the queue explicitly. Reconciliation relaxes
// classic freshness only while GitHub verifies the exact queue rule and checks.
async function verifiedMainMergeQueue(api, owner, repo, config) {
  const spec = config.repo_overrides?.[repo]?.main_merge_queue;
  if (!spec) return false;
  const repository = `${owner}/${repo}`;
  const rules = await api.request(`repos/${repository}/rules/branches/main`, {
    operationName: `read effective main rules for ${repo}`,
  });
  const queue = rules.find(
    (rule) =>
      rule.type === 'merge_queue' && rule.ruleset_source_type === 'Repository' && rule.ruleset_source === repository,
  );
  if (!queue) return false;
  const ruleset = await api.request(`repos/${repository}/rulesets/${queue.ruleset_id}`, {
    operationName: `verify exact main merge queue for ${repo}`,
  });
  const refs = ruleset.conditions?.ref_name;
  const queueChecks = rules.find(
    (rule) => rule.type === 'required_status_checks' && rule.ruleset_id === queue.ruleset_id,
  )?.parameters;
  const expectedChecks = desiredProtection(config, repo).required_status_checks.checks.map(
    ({ context }) => `${context}:${spec.integration_id}`,
  );
  const actualChecks = queueChecks?.required_status_checks
    ?.map(({ context, integration_id }) => `${context}:${integration_id}`)
    .sort();
  return (
    ruleset.name === spec.ruleset_name &&
    ruleset.enforcement === 'active' &&
    ruleset.target === 'branch' &&
    ruleset.bypass_actors?.length === 0 &&
    JSON.stringify(refs?.include) === '["refs/heads/main"]' &&
    refs?.exclude?.length === 0 &&
    Object.keys(settingsDelta(queue.parameters || {}, spec.parameters)).length === 0 &&
    queueChecks?.strict_required_status_checks_policy === false &&
    JSON.stringify(actualChecks) === JSON.stringify(expectedChecks)
  );
}

async function reconcileSettings(options) {
  const { api, owner, inventory, config, selection, mode } = options;
  const repos = parseSelection(selection, inventory);
  const result = [];
  for (const repo of repos) {
    const current = await api.request(`repos/${owner}/${repo}`, { operationName: `read settings for ${repo}` });
    const delta = settingsDelta(current, desiredRepositorySettings(config, repo));
    if (mode === 'dry-run') {
      result.push({ repo, status: Object.keys(delta).length ? 'would-update' : 'noop', delta });
      continue;
    }
    if (Object.keys(delta).length) {
      await api.request(`repos/${owner}/${repo}`, {
        method: 'PATCH',
        body: delta,
        operationName: `repair settings for ${repo}`,
      });
      const verified = await api.request(`repos/${owner}/${repo}`, { operationName: `verify settings for ${repo}` });
      if (Object.keys(settingsDelta(verified, delta)).length) fail(`settings verification failed for ${repo}`);
    }
    const actions = await api.request(`repos/${owner}/${repo}/actions/permissions/workflow`, {
      operationName: `read Actions policy for ${repo}`,
    });
    const actionsDelta = settingsDelta(actions, config.actions_permissions || {});
    if (Object.keys(actionsDelta).length) {
      await api.request(`repos/${owner}/${repo}/actions/permissions/workflow`, {
        method: 'PUT',
        body: actionsDelta,
        operationName: `repair Actions policy for ${repo}`,
      });
    }
    const fork = await api.request(`repos/${owner}/${repo}/actions/permissions/fork-pr-contributor-approval`, {
      operationName: `read fork approval policy for ${repo}`,
    });
    const forkDelta = settingsDelta(fork, config.actions_fork_pr_approval || {});
    if (Object.keys(forkDelta).length) {
      await api.request(`repos/${owner}/${repo}/actions/permissions/fork-pr-contributor-approval`, {
        method: 'PUT',
        body: forkDelta,
        operationName: `repair fork approval policy for ${repo}`,
      });
    }
    const normalizedProtection = await readCurrentProtection(api, owner, repo);
    const mergeQueueActive = await verifiedMainMergeQueue(api, owner, repo, config);
    const wantedProtection = desiredProtection(config, repo, mergeQueueActive);
    const aggregateDelta =
      JSON.stringify(aggregateProtection(normalizedProtection)) ===
      JSON.stringify(aggregateProtection(wantedProtection))
        ? null
        : aggregateProtection(wantedProtection);
    const statusChecksDelta =
      JSON.stringify(normalizedProtection?.required_status_checks) ===
      JSON.stringify(wantedProtection.required_status_checks)
        ? null
        : wantedProtection.required_status_checks;
    if (aggregateDelta) {
      await api.request(`repos/${owner}/${repo}/branches/main/protection`, {
        method: 'PUT',
        body: aggregateDelta,
        operationName: `repair branch protection for ${repo}`,
      });
    }
    if (statusChecksDelta || aggregateDelta) {
      await api.request(`repos/${owner}/${repo}/branches/main/protection/required_status_checks`, {
        method: 'PATCH',
        body: wantedProtection.required_status_checks,
        operationName: `repair required check bindings for ${repo}`,
      });
      const verified = await api.request(`repos/${owner}/${repo}/branches/main/protection`, {
        operationName: `verify branch protection for ${repo}`,
      });
      if (JSON.stringify(currentProtection(verified)) !== JSON.stringify(wantedProtection))
        fail(`branch protection verification failed for ${repo}`);
    }
    result.push({
      repo,
      status:
        Object.keys(delta).length ||
        Object.keys(actionsDelta).length ||
        Object.keys(forkDelta).length ||
        aggregateDelta ||
        statusChecksDelta
          ? 'updated'
          : 'noop',
      delta,
    });
  }
  return result;
}

async function reconcileImmutableReleases({ api, owner, inventory, config, selection, mode }) {
  const repo = selection?.trim();
  if (!['dry-run', 'pilot'].includes(mode) || !repo || !inventory.includes(repo))
    fail('immutable releases require one explicit inventory repository in dry-run or pilot mode');
  if (config.repo_overrides?.[repo]?.immutable_releases !== true)
    fail(`immutable releases are not configured for ${repo}`);

  const endpoint = `repos/${owner}/${repo}/immutable-releases`;
  const current = await api.request(endpoint, { operationName: `read immutable releases for ${repo}` });
  if (typeof current?.enabled !== 'boolean') fail(`unknown immutable release state for ${repo}`);
  if (current.enabled) return [{ repo, status: 'noop', enabled: true }];
  if (mode === 'dry-run') return [{ repo, status: 'would-enable', enabled: false }];

  await api.request(endpoint, { method: 'PUT', operationName: `enable immutable releases for ${repo}` });
  const verified = await api.request(endpoint, { operationName: `verify immutable releases for ${repo}` });
  if (verified?.enabled !== true) fail(`immutable release verification failed for ${repo}`);
  return [{ repo, status: 'enabled', enabled: true }];
}

async function main() {
  const mode = process.env.RECONCILE_MODE || 'full';
  const kind = process.env.RECONCILE_KIND || 'content';
  const operation = process.env.RECONCILE_OPERATION || 'reconcile';
  const root = process.env.GITHUB_WORKSPACE || process.cwd();
  const token = process.env.GH_TOKEN;
  if (!token) fail('GH_TOKEN is required (GitHub App installation token preferred)');
  const sourceSha =
    process.env.SOURCE_SHA ||
    JSON.parse(fs.readFileSync(path.join(root, '.github/config/managed-files-manifest.json'))).source_commit;
  const inventory = JSON.parse(fs.readFileSync(path.join(root, '.github/config/downstream-repos.json')));
  const config = JSON.parse(fs.readFileSync(path.join(root, '.github/config/repo-settings.json')));
  const manifest = JSON.parse(fs.readFileSync(path.join(root, '.github/config/managed-files-manifest.json')));
  const owner = (process.env.GITHUB_REPOSITORY || 'f5-sales-demo/docs-control').split('/')[0];
  const api = new ApiQueue({ token });
  if (!['reconcile', 'retire-only'].includes(operation)) fail('content reconciliation operation is invalid');
  if (kind === 'settings' && operation !== 'reconcile') fail('settings reconciliation does not support retire-only');
  if (process.env.MANAGED_PATHS && (kind !== 'content' || operation !== 'reconcile'))
    fail('managed path selection supports content reconciliation only');
  if (process.env.RECONCILE_IMMUTABLE_RELEASES === 'true') {
    if (kind !== 'settings') fail('immutable release reconciliation requires the settings workflow');
    const result = await reconcileImmutableReleases({
      api,
      owner,
      inventory,
      config,
      selection: process.env.REPOSITORIES,
      mode,
    });
    console.log(JSON.stringify(result, null, 2));
    return;
  }
  const result =
    kind === 'settings'
      ? await reconcileSettings({ api, owner, inventory, config, selection: process.env.REPOSITORIES, mode })
      : operation === 'retire-only'
        ? await retireCurrentContentPrs({
            api,
            owner,
            sourceRepository: config.managed_files?.source_repo || `${owner}/docs-control`,
            sourceSha,
            inventory,
            selection: process.env.REPOSITORIES,
            mode,
            config,
            manifest,
          })
        : await reconcileContent({
            api,
            owner,
            sourceSha,
            mode,
            inventory,
            config,
            manifest,
            sourceRoot: root,
            managedPaths: process.env.MANAGED_PATHS,
            selection: process.env.REPOSITORIES,
            branchPrefix: reconciliationBranchPrefix(
              process.env.RECONCILE_BRANCH_PREFIX || 'governance/sync-managed-files',
            ),
          });
  console.log(JSON.stringify(result, null, 2));
}
if (require.main === module)
  main().catch((error) => {
    console.error(error.stack || error.message);
    process.exit(error instanceof GitHubRetryDeferredError ? 84 : 1);
  });

module.exports = {
  ACTIVE_PR_LIMIT,
  ApiQueue,
  aggregateProtection,
  assertAttestableRecovery,
  contentDiff,
  branchName,
  closeMergedReconciliationIssues,
  currentProtection,
  desiredEntries,
  desiredRepositorySettings,
  desiredProtection,
  managedCommitMessage,
  manifestStateDigest,
  reconciliationBranchPrefix,
  parseSelection,
  parseManagedPaths,
  selectManagedEntries,
  readCurrentProtection,
  readManagedTree,
  reconcileContent,
  reconcileImmutableReleases,
  reconcileSettings,
  retireCurrentContentPrs,
  retireSupersededContentPrs,
  repositoryApplies,
  requireSha,
  settingsDelta,
  validateManifest,
  verifiedMainMergeQueue,
};
