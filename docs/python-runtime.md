# Python runtime

The exact approved CPython patch version is recorded in
[the fleet configuration](../.github/config/python-version).
Keep the supported operating systems and architectures when updating CI jobs.

Render the approved version into workflow keys marked with
`# fleet-python-version` and into repository `.python-version` files with
`scripts/sync-python-version.py PATH`. Use `--check` to verify the same paths
without changing files. For each runner image, update the interpreter URL and
checksum lock with the version, publish the image, and verify its immutable
digest on the standard and container-build canaries before changing self-hosted
workflow pins.

On hosted runners, select the exact patch with the pinned setup action. On
restricted self-hosted runners, verify the cache entry in the immutable runner
image before selecting it. Run a version and executable check inside the uv or
virtual environment used by the job.

Run the static audit with read access to every organization repository.

~~~sh
uv run --no-project --no-python-downloads --python "$(cat .github/config/python-version)" \
  --with PyYAML==6.0.5 python scripts/audit-python-workflows.py
~~~

The audit reads default branches by commit SHA, follows statically referenced
reusable workflows and composite actions owned by the organization, and reports
version pins and lookup errors. Use `--repository NAME` for focused checks.
Review resolved workflow paths, invoked scripts and container images against
job logs before closing the rollout. Script and image references assembled at
runtime require inspection alongside the static report.

The runner repository's weekly tool-update workflow reports a coordinated
candidate only when Python.org lists a published final release and the required
GitHub Actions, Homebrew, and uv builds are available. Update the fleet and host
versions through the normal reviewed rollout after the candidate is qualified.
