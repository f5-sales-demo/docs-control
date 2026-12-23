# Node.js runtime

[The fleet baseline](../.github/config/node-version) declares the exact final
Node.js version for workflow jobs and build and test stages. Keep the existing
OS and architecture coverage.

Use `scripts/sync_node_version.py PATH` to render pins marked
with `# fleet-node-version` or synchronize a repository's `.node-version` or
`.nvmrc`. Use `--check` to verify the same paths in CI. Pin the setup action
by commit and verify the exact Node executable and bundled npm in the job.
On restricted runners, qualify the immutable image and cache before changing
workflow pins.

Run the default-branch audit with read access to the organization.

~~~sh
uv run --no-project --no-python-downloads --python "$(cat .github/config/python-version)" \
  --with PyYAML==6.0.5 python scripts/audit_node_workflows.py
~~~

Use `--repository NAME` for focused checks. Review dynamically assembled
commands and image references with job evidence. GitHub's JavaScript action
runtime, embedded product runtimes, and deployed application images use
their own runtime contracts. Preserve runtime-specific dependency installation
for deployed images that need it.

The runner repository's weekly review checks final Node releases across majors.
Promote a candidate once the required Actions builds, Homebrew bottles, signed
Linux archives, and job container variants are available.
