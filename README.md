# cicd

Shared CI/CD workflows and composite actions for Sneat repositories.

## Build once, deploy the validated artifact

`nx-ci.yml` can package repository-relative build outputs after lint, tests,
coverage and build complete. The artifact contains a reproducible tar archive,
the full source SHA, a JSON provenance manifest and a SHA-256 checksum.

`firebase-deploy.yml` downloads that artifact from the exact successful CI run,
verifies the SHA and checksum, and deploys it without installing application
dependencies or rebuilding source. Automatic and recovery deployments therefore
promote the same bytes that CI validated.

Coverage is part of the reusable Nx contract: callers provide a coverage command,
an LCOV path and an explicit minimum line-coverage percentage. A missing report or
a result below the threshold fails CI.

`playwright-artifact-e2e.yml` restores the same build artifact and can run several
Playwright suites sequentially after a single dependency/browser setup. Its SPA
server handles client-side routes, and Playwright configs opt out of their normal
development web server via `E2E_SKIP_WEBSERVER`, so E2E never rebuilds the app.

## Peer dependency ranges on packages we publish

`nx-ci.yml` scans every `package.json` in the checked-out repo for a bare
`^0.0.x` (or `~0.0.x`) range in `peerDependencies` on a `@sneat/*` or
`@sneat-team/*` package. Under semver, a caret on a `0.0.x` version permits
nothing but that exact patch, so the moment the dependency publishes its next
`0.0.x` patch, pnpm installs two physical copies side by side. Two copies
means two distinct `InjectionToken` objects, and Angular DI matches providers
by object identity — the app resolves one token, the library asks for the
other, and specs fail with `NG0201: No provider found for InjectionToken ...`
while TypeScript stays green throughout, because both copies are structurally
identical. Widen the range instead: an explicit union
(`^0.0.5 || ^0.0.6`), an interval (`>=0.0.5 <0.1.0`), or an exact pin all
resolve to a single installed copy.

The check runs via the `check-peer-ranges` composite action and is
report-only by default (`continue-on-error`, driven by the `peer-range-strict`
input) while the fleet clears its existing bare ranges; pass
`peer-range-strict: true` once a repo's own `@sneat/*` peerDependencies are
clean to make it a hard gate. Run it standalone with
`node actions/check-peer-ranges/check.mjs [directory]` (defaults to the
current directory) — this is also how `wb` and local runs invoke it.

Shared **reusable GitHub Actions workflows** and **composite actions** for
sneat-co repositories (e.g. [`assetus`](https://github.com/sneat-co/assetus),
[`listus`](https://github.com/sneat-co/listus)). One place to define how we lint,
test, build and e2e Go backends and Nx/Angular frontends, so consumer repos stay
a few lines long and upgrades happen once.

## What's here

### Reusable workflows (`.github/workflows/*.yml`, `on: workflow_call`)

| Workflow | Purpose | Key inputs |
|----------|---------|-----------|
| `go-ci.yml` | Lint (`gofmt` + `go vet`), `go test`, `go build` a Go module | `working-directory` (default `backend`), `gofmt` = `error` (default, fail on unformatted) / `warn` (annotate only) / `off`, `zero-uncovered-lines` (default `false`) |
| `nx-ci.yml` | `pnpm install` + `nx run-many -t <targets>` | `working-directory` (default `frontend`), `targets` (default `lint test build`), `node-version`, `pnpm-version`, `peer-range-strict` (default `false`; gates bare `^0.0.x` peer ranges on `@sneat/*` packages when `true`), `runs-on` (see [Your own machines](#your-own-machines-runs-on)) |
| `playwright-e2e.yml` | Playwright e2e for an Nx app (with browser cache) | `working-directory`, `e2e-project-directory` (required), `project` (default `chromium`) |
| `cf-deploy.yml` | Build a project (Astro landing, Nx app, or landing + assembled root-mounted app) and deploy to Cloudflare (Workers static assets) via wrangler | `working-directory` (default `frontend`), `build-command` (e.g. `pnpm build`; falls back to `pnpm exec nx build <build-target>` when empty), `build-target` (Nx fallback), `extra-install-directory` (second workspace to `pnpm install`, e.g. `.` or `frontend` for assembled apps), `cloudflare-account-id` (pass `${{ vars.CLOUDFLARE_ACCOUNT_ID }}`), `wrangler-config` (default `wrangler.jsonc`), `smoke-command` (optional post-deploy smoke), `setup-tinygo` (default `false`, installs TinyGo before the build for callers compiling Go to wasm), `tinygo-version` (default `0.41.1`), `runs-on` (see [Your own machines](#your-own-machines-runs-on)); secret `CLOUDFLARE_API_TOKEN` |
| `cloudrun-deploy.yml` | Sync a service's owned secrets from GitHub to Secret Manager, build and push its image, deploy it to Cloud Run, create or update its Scheduler job and Firestore TTLs, then check `/health-check` and the validation endpoint. See [Cloud Run deploy](#cloud-run-deploy-cloudrun-deployyml) | `service`, `wif_provider`, `deployer_sa` (required); `region` (default `europe-west3`), `project` (default `sneat-eur3-1`), `secret_prefix`, `owned_secrets`, `shared_secrets`, `required_secrets`, `env_vars`, `env_from_secrets`, `scheduler_job` (+ `scheduler_create_paused`, `scheduler_path`, `scheduler_cron`), `firestore_ttls`, `min_instances`/`max_instances`, `validate_path`, `runtime_sa`, `dry_run`, `pre_deploy_cmd` + `pre_deploy_secrets` (a last check right before the deploy), `runs-on` (see [Your own machines](#your-own-machines-runs-on)); call with `secrets: inherit` |
| `deps-policy.yml` | Gate a Go module against the fleet's dependency and layering policy (`policy/sneat-backend.yaml`). Lexical scan of import blocks and `go.mod` — **no credentials, no module downloads**, so it still reports when the build cannot start | `working-directory` (default `backend`), `policy` (override the document), `policy-ref` (ref of this repo the default policy is read from, default `main`), `wb-version` (default `v0.37.0`, the release that introduced the command; pinned rather than `latest`), `strict` (default `false`; only ever tightens) |
| `go-storage-driver-boundary.yml` | Focused adoption gate that uses the same WB dependency classification but fails only centrally enforcing `storage-driver` imports. It requires a declared repository type and fails closed on unusable policy/configuration, malformed reports, or unparseable Go files. Other policy findings remain visible and outside this focused check; use `deps-policy.yml` for the complete verdict | `working-directory` (default `backend`), `policy`, `policy-ref` (default `main`), `wb-version` (default WB CLI v0.37.0), `runs-on` (see [Your own machines](#your-own-machines-runs-on)) |
| `go-module-tags.yml` | Create and push idempotent, validated annotated Git tags (`<module-dir>/v<version>`) for one or more Go modules in subdirectories of the calling repository. The caller passes explicit `{dir, version}` pairs (e.g. from its own consumed Nx release version plans) — this workflow never guesses versions or scans for changes. Fails loudly on a `go.mod` module-path mismatch and refuses to move an existing tag onto a different commit; requires `permissions: contents: write` in the caller | `modules` (required JSON array of `{"dir", "version"}` pairs), `ref` (optional commit SHA, default `github.sha`) |

### Composite action (`actions/`)

| Action | Purpose |
|--------|---------|
| `check-go-coverage` | [Require zero uncovered executable Go ranges](#go-coverage-actionscheck-go-coverage) in a tested module. |
| `setup-pnpm-node` | Install pnpm + Node with pnpm-store cache and a frozen-lockfile install. The pnpm version comes from `packageManager` in the root `package.json`, else the `working-directory` one, else the `pnpm-version` input. The install step sets `PNPM_CONFIG_PM_ON_FAIL=ignore` so nested installs of GitHub-pinned dependencies (which pin their own `packageManager`) do not fail trying to switch pnpm versions. Used by `nx-ci.yml`, `playwright-e2e.yml`, `playwright-artifact-e2e.yml` and `cf-deploy.yml`. On self-hosted runners it also gives SWC a private folder for its native addon (`SWC_NATIVE_BINDING_CACHE`), because SWC refuses a folder below one that all users can write to, unless that one is root's and sticky like `/var/tmp`. |
| `setup-gcloud` | Put a pinned, checksum-verified Google Cloud CLI on `PATH` when the machine has none, as on self-hosted runners. Does nothing on `ubuntu-latest`. Used by `cloudrun-deploy.yml`. |
| `check-peer-ranges` | Fail (or, by default, warn) when a `@sneat/*`/`@sneat-team/*` package declares a bare `^0.0.x`/`~0.0.x` `peerDependencies` range. Used by `nx-ci.yml`; standalone via `node actions/check-peer-ranges/check.mjs [directory]`. |
| `go-module-tags` | Validate `{dir, version}` pairs against each module's `go.mod`, then create and push idempotent annotated `<dir>/v<version>` tags. Used by `go-module-tags.yml`; standalone via `GO_MODULE_TAGS_MODULES=... GITHUB_REPOSITORY=... actions/go-module-tags/tag-modules.sh`. |
| `renovate-copilot-fix` | When CI fails on a Renovate pull request, comment a mention of the Copilot coding agent so it pushes a fix. One request per head commit, `max-attempts` per dependency version, then the label `renovate-needs-human`. See [Renovate Copilot fix](#renovate-copilot-fix-actionsrenovate-copilot-fix). Offline test: `actions/renovate-copilot-fix/renovate-copilot-fix.test.sh`. |
| `renovate-copilot-refresh` | Bring a passing Copilot repair up to date without losing its changes. GitHub still applies branch protection and controls the merge. |

## Go coverage (`actions/check-go-coverage`)

The action defaults to full coverage. For a module below 100%, pass
`minimum: '123/127'` under `with`, using the actual covered and total
statement counts from a passing run. The check merges repeated ranges across
test binaries, verifies completeness, and compares fractions without rounding.
Raise the checked-in ratio with each improvement. Omitting it requires 100%.
Use the profile from the existing test step to avoid running the suite twice.

For a single public module, set `minimum-coverage: "123/127"` or set `zero-uncovered-lines: true` in the
reusable `go-ci.yml` workflow. Its test step generates one fresh profile
with workspaces disabled and instruments all packages in the module.
A test in one package can cover code in another. The pinned action checks
the profile before the build. Checkout credentials are not persisted in this mode. The default
keeps the existing `go test ./...` command.

Run the check once per module after the tests, with the same Go toolchain,
build tags and environment. Pin the action to the reviewed commit.

```yaml
- run: go test -coverpkg=./... -coverprofile=profile.cov ./...
  working-directory: backend
- uses: sneat-co/cicd/actions/check-go-coverage@<commit>
  with:
    module: backend
```

`module` defaults to the checkout root. `profile` defaults to `profile.cov`
relative to that module and may also be absolute. Set `tags` to the same
value as `go test -tags` if used. Callers own module discovery, checkout,
dependency setup and test execution. The check uses Git, Go and Python 3
on the runner with module downloads and Go workspaces disabled. It needs
no credentials or write permissions.

The selected Go files must match the tracked non-test files, excluding
nested modules. Modules with tracked vendored Go dependencies are unsupported
because Go omits the vendor tree from its package list. Hidden variants
fail the check. The local Go instrumenter
supplies the expected executable ranges and statement counts, including
columns. Missing or extra ranges fail. Any hit covers an exact repeated
counter, and zero-statement ranges do not require hits. A module with
production files must measure at least one statement. A header alone
is valid only for a selected test-only module without production files.

For an extension job alongside a separate whole-module check, set
`subtree: extensions/example` after running
`go test -coverprofile=profile.cov ./extensions/example/...`. The action
logs that scope and checks every descendant package. Supply one literal
directory relative to the module, with tracked production files. Paths
through symlinks, wildcards, nested modules and file exclusions are
unsupported. Leave `subtree` empty to check the whole module.

Run `python3 tests/test-check-go-coverage.py` for the offline integration tests.

## Renovate Copilot fix (`actions/renovate-copilot-fix`)

Event-driven (no schedule): a caller workflow runs the action after a failed
`pull_request` run on a `renovate/*` branch. The action posts a Copilot mention
with the failing jobs, using `COPILOT_TRIGGER_TOKEN` (a fine-grained PAT of a user
with a Copilot seat, Pull requests: read and write, kept as an org Actions secret;
a fine-grained token covers one owner, so each org needs its own token and secret)
for that one comment. The separate refresh action uses the same secret only for
GitHub’s update-branch API. Every read uses the workflow token, no pull request code
is checked out, and without the secret it only reports what it would request.

Caller `.github/workflows/renovate-copilot-fix.yml` (list every workflow of the
repository that runs on `pull_request`, except this one, under `workflows`):

```yaml
name: Renovate Copilot fix

on:
  workflow_run:
    workflows: ["CI"]
    types: [completed]
  workflow_dispatch:
    inputs:
      pr:
        description: Renovate pull request number (empty = every open Renovate pull request with a failing pull_request run)
        type: string
        default: ''

permissions:
  actions: read
  contents: read
  issues: write
  pull-requests: read

concurrency:
  group: renovate-copilot-fix-${{ github.event.workflow_run.head_branch || github.run_id }}
  cancel-in-progress: false

jobs:
  request-fix:
    if: >-
      github.event_name == 'workflow_dispatch' ||
      (github.event.workflow_run.event == 'pull_request' &&
       github.event.workflow_run.conclusion == 'failure' &&
       startsWith(github.event.workflow_run.head_branch, 'renovate/'))
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: sneat-co/cicd/actions/renovate-copilot-fix@main
        with:
          copilot-trigger-token: ${{ secrets.COPILOT_TRIGGER_TOKEN }}
          check-hint: go vet ./... && go test ./...
          pr: ${{ inputs.pr }}

  refresh-repair:
    if: >-
      github.event_name == 'workflow_run' &&
      github.event.workflow_run.head_repository.full_name == github.repository &&
      github.event.workflow_run.conclusion == 'success' &&
      ((github.event.workflow_run.event == 'pull_request' &&
        startsWith(github.event.workflow_run.head_branch, 'renovate/')) ||
       (github.event.workflow_run.event == 'push' &&
        github.event.workflow_run.head_branch == github.event.repository.default_branch))
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      contents: read
      checks: read
      pull-requests: read
    steps:
      - uses: sneat-co/cicd/actions/renovate-copilot-refresh@<reviewed-commit>
        with:
          copilot-trigger-token: ${{ secrets.COPILOT_TRIGGER_TOKEN }}
```

Inputs: `copilot-trigger-token`, `check-hint` (what Copilot should run before
pushing; default "the repository's own build and test commands"), `max-attempts`
(default `2`), `pr` (manual runs: one pull request number; empty sweeps every open
Renovate pull request whose newest `pull_request` run of any workflow failed).

The refresh job needs a reviewed full commit SHA in its `uses` line. Include
the CI workflow that runs on a default-branch push in the watched list.
After a successful Renovate pull-request run it checks that exact head.
After a successful default-branch run it checks open repairs in the same repository,
so an earlier green repair can catch up when another PR lands first.

Only same-repository, open, non-draft Renovate PRs with auto-merge enabled
by Renovate are candidates. A verified Copilot repair must still be the
last non-merge commit. A co-author trailer also needs a GitHub-signed commit
during that author's Copilot session. Subsequent merges must be GitHub-signed updates
from the base, including any resolutions made in GitHub’s conflict editor.
The resulting head must pass CI in either case. The action skips `renovate-needs-human`, conflicts,
and incomplete or failing GitHub Actions checks. At least one job must pass.
Set the optional `required-check` input to the aggregate job name (for
example `ci-ok`) to require exactly one explicit success for that gate.
The action rechecks opt-in and requests an update with `expected_head_sha`
only when behind. It never force-pushes, approves, enables auto-merge or
merges a PR. The updated branch runs CI again under the repository’s rules.

A failure only in a merge queue gets no repair request. Copilot's pushes wait for "Approve and run
workflows" unless the repository's Settings > Copilot > cloud agent > "Require
approval for workflow runs" is off.

## Cloud Run deploy (`cloudrun-deploy.yml`)

One deploy for every Cloud Run service, extracted from sneat-go's
`deploy-cloudrun.yml`. A caller names the service, how to authenticate and which
secrets it owns or borrows; the workflow does the rest and prints a
`Deployed revision: service=… revision=… commit=… url=…` line that ties the
running revision to its commit. Callers must use `secrets: inherit`, because
owned secrets are looked up by name at run time, and must grant
`id-token: write` (plus `actions: read` to deploy a CI-run artifact).

Secrets are namespaced per service, so a new service can never rotate a secret
that another service owns:

- An **owned** secret `X` is synced from the GitHub secret `X` to Secret Manager
  as `<secret_prefix>X` and bound as `X=<secret_prefix>X:latest`. The sync
  creates a missing secret (granting the runtime account `secretAccessor`), adds
  a version only when the value changed, and leaves Secret Manager alone when the
  GitHub secret is unset.
- A **shared** secret `X` is bound as `X=X:latest` and is never written.
- Both kinds are bound only when the Secret Manager secret exists.
  `required_secrets` lists names that must be bound, or the deploy stops first.
- `secret_bindings` maps an explicit environment name to a read-only Secret
  Manager reference, one `ENV_NAME=secret-name:version` per line. The version
  is a positive number or `latest`; a missing or disabled mapped secret/version
  fails the deploy. Mapped secrets are not copied or synchronized. Add the
  mapped environment name to `required_secrets` when the service requires it.
- A service that owns secrets must set `secret_prefix`; an empty prefix needs
  `allow_unprefixed_secrets: true` (sneat-go, the owner of the shared secrets).
  Secret lists take upper-case names only.
- The sync reads the owned values out of the secrets context and drops it before
  any `gcloud` call, so other inherited secrets never reach a child process.
- `env_from_secrets` names GitHub secrets that become plain environment values
  (keys that are not credentials); never use it for a credential.
- The runtime service account must already hold `secretAccessor` on every bound
  secret. The workflow checks this and fails with the exact
  `gcloud secrets add-iam-policy-binding` commands; it never grants it.

The workflow always sets `GOOGLE_CLOUD_PROJECT`, `FIREBASE_PROJECT_ID`,
`CLOUD_TASKS_LOCATION` and `CLOUD_TASKS_INVOKER_SA`, sets `SNEAT_TASKS_BASE_URL`
and `CLOUD_TASKS_OIDC_AUDIENCE` to the service's own URL (patching them in after
the first-ever deploy), and checks the service IAM policy for an unconditional
`roles/run.invoker` binding for the Cloud Tasks invoker account. If the binding
is present, the workflow skips the IAM write. If it is missing or the policy
cannot be read, the workflow attempts the grant and warns on failure. `scheduler_job` creates or updates one Scheduler
job authenticated with the GitHub secret `CRON_SWEEP_SECRET` by default. To use
OIDC, set both `scheduler_oidc_service_account` and an explicit HTTPS
`scheduler_oidc_audience`; the account must belong to the job's project. OIDC
updates remove the legacy `X-Cron-Secret` header. With
`scheduler_create_paused`, a new job is created without authentication, paused,
and only then given its configured authentication; if pausing or attaching
authentication fails, the job is deleted so a re-run recreates it paused. An
update never changes a job's paused or running state. OIDC setup requires the
deployer to have `iam.serviceAccounts.actAs` on the account, that account to
have `roles/run.invoker` on the Cloud Run service, and the project's Cloud
Scheduler service agent to retain `roles/cloudscheduler.serviceAgent`. The
workflow reports no IAM grants and creates no credentials.

`dry_run: true` replaces `gcloud` and `docker` with shims that print the
planned commands (environment and header values redacted) into the job summary.
The `Validate shared CI/CD` workflow runs it as a self-test, and
`tests/test-cloudrun-deploy.sh` runs every step's script against a fake gcloud.
`tests/fixtures/sneat-go-deploy/` holds sneat-go's secret lists as they are today.

## Dependency policy (`policy/`)

`policy/sneat-backend.yaml` states which kinds of repository may depend on
which kinds of dependency, and which direction imports may travel between
packages inside a repository. It replaces the hand-written `git grep`
architecture guards that calendarius, competios, togethered and gametable each
carried separately, with four differently-encoded allowlists between them.

It is applied by [`wb deps policy`](https://github.com/sneat-dev/wb), either
through `deps-policy.yml` above or locally:

```sh
wb deps policy check ./backend --policy sneat-co/cicd//policy/sneat-backend.yaml
wb deps policy explain github.com/dal-go/dalgo2firestore ./backend
```

A consuming repository declares its policy and type and may tighten but never loosen:

```yaml
# backend/.wb-deps-policy.yaml
policy: sneat-co/cicd//policy/sneat-backend.yaml
type: extension-implementation
```

The `type` declaration is required for governed Sneat backend repositories and
is the single source of truth for local checks and CI. Module-path detection
remains a diagnostic convenience in WB; the reusable workflow fails when WB
reports a detected type instead of a declared one.

Extension implementation source and tests may use DALgo and tests may use
`dalgo2memory`. They may not import storage drivers such as Cloud Firestore,
Firebase, or `dalgo2firestore`; only host composition repositories may wire
those concrete drivers.

It names the policy **source** and never a release. That is deliberate: a
repository frozen on an old policy would be carrying an exception nobody wrote
down. The release is resolved by the caller — `policy-ref` in the workflow
above — so a tightened rule reaches every repository at once.

**Changing this file changes the rules everywhere.** `validate-policy.yml`
runs `wb deps policy validate` and `wb deps policy test` on every pull request
touching `policy/`. Those catch mistakes in the document — chiefly a pattern an
earlier declaration already claims in full, which silently changes every verdict
downstream and errors nowhere. They do not measure who the change would break,
so run that yourself before merging and paste the output into the pull request:

```sh
wb deps policy impact policy/sneat-backend.yaml --match 'sneat-co/*'
```

Layer rules currently ship in `report` mode. Their mode lives in this document,
not in any repository, so no repository can demote a rule that binds everyone
else — and promoting them to `enforce` is one commit here once the burn-down
(`wb deps policy report --match 'sneat-co/*'`) reaches zero.

There is no exception mechanism: no baseline, no per-repository allowlist, no
severity dial. A repository either satisfies the rules or cannot gate on them.

## Deploy auth (org-level, one place)

Cloudflare deploys via `cf-deploy.yml` authenticate with two org-level values
(no per-repo secrets needed):

- **`CLOUDFLARE_API_TOKEN`** — org **secret** (Workers Scripts:Edit; Workers
  Routes / Zone:DNS:Edit only needed when CI must (re)attach custom domains).
- **`CLOUDFLARE_ACCOUNT_ID`** — org **variable** (an identifier, not a secret;
  it appears in dashboard URLs). Callers pass it as the
  `cloudflare-account-id` input: `${{ vars.CLOUDFLARE_ACCOUNT_ID }}`.
  Passing it explicitly avoids wrangler's `/memberships` auto-detect, which a
  scoped token can't call.

The canonical consumer shape:

```yaml
# .github/workflows/deploy-landings.yml in the consumer repo
name: Deploy landing (Cloudflare)
on:
  workflow_dispatch:
  push:
    branches: [main]
    paths: [landings/**]

jobs:
  deploy:
    uses: sneat-co/cicd/.github/workflows/cf-deploy.yml@main
    with:
      working-directory: landings
      build-command: pnpm build
      cloudflare-account-id: ${{ vars.CLOUDFLARE_ACCOUNT_ID }}
      # extra-install-directory: "."      # when the landing assembles a root-mounted app
      # smoke-command: node scripts/post-deploy-smoke.mjs https://example.com
    secrets:
      CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}
```

## Usage

A consumer repo with a Go `backend/` and an Nx `frontend/` gets a single CI
workflow: backend and frontend run in parallel, e2e runs only if both pass.

```yaml
# .github/workflows/ci.yml in the consumer repo
name: CI
on:
  push: { branches: [main] }
  pull_request:
permissions: { contents: read }
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

jobs:
  backend:
    uses: sneat-co/cicd/.github/workflows/go-ci.yml@main
    with:
      working-directory: backend

  architecture:
    uses: sneat-co/cicd/.github/workflows/deps-policy.yml@main
    with:
      working-directory: backend

  frontend:
    uses: sneat-co/cicd/.github/workflows/nx-ci.yml@main
    with:
      working-directory: frontend
      targets: "lint test build"

  e2e:
    needs: [backend, frontend]      # runs only when both succeed
    uses: sneat-co/cicd/.github/workflows/playwright-e2e.yml@main
    with:
      working-directory: frontend
      e2e-project-directory: frontend/apps/<app>-e2e
```

## Your own machines (`runs-on`)

`nx-ci.yml`, `cf-deploy.yml`, `cloudrun-deploy.yml`, `firestore-collections.yml` and
`go-storage-driver-boundary.yml` run on GitHub's `ubuntu-latest`. A private repository can run them on its own
machines instead:

```yaml
    with:
      runs-on: ${{ vars.CI_RUNS_ON }}
```

`CI_RUNS_ON` holds JSON, for example `["self-hosted","cup1ai"]` (one label needs
its quotes too: `"cup1ai"`). Without the input, with an empty variable, in a
scheduled run, or in a public repository, the jobs stay on `ubuntu-latest`, so
code from a public pull request never reaches your machines.

**Every job needs a fresh machine**, for example a new container per job. These
workflows were written for GitHub's throwaway machines: they put an access token
in the user's git settings while modules download, install `wb` into the user's
Go folder, and cache the user's pnpm store. On a machine that keeps its disk or
runs two jobs as one user, a cancelled job could leave the token behind and jobs
could disturb each other.

`cf-deploy.yml` also hands your Cloudflare token to that machine, and to a build
with `goprivate` its Go token, which stays until the machine is gone.

`cloudrun-deploy.yml` hands the machine production deploy access and, because it is
called with `secrets: inherit`, every secret the calling repository can read. The
machine needs Docker, `jq`, `curl` and `python3`; `gcloud` is installed when missing. A check made in an
earlier job goes stale while the deploy waits for a machine: repeat it in
`pre_deploy_cmd`, which runs right before the new revision is deployed.

Time in GitHub's queue does not count against `timeout-minutes`. But a machine
can accept a job and then make it wait in a job-started hook
(`ACTIONS_RUNNER_HOOK_JOB_STARTED`), for example for a free slot. That wait does
count: raise the limit on such machines, or the job ends before its first step.

## Versioning

Consumers pin `@main` for always-latest, or a tag/SHA for stability
(e.g. `@v1`). Prefer a moving `v1` tag for breaking-change isolation once this
stabilises.

## Shared Renovate policy

`default.json` is the shared Renovate preset for Sneat repositories. It runs
early on Monday mornings in the `Europe/Dublin` timezone and groups:

- GitHub Actions updates;
- JavaScript dependency updates detected by Renovate's `npm` manager, including
  pnpm workspaces and lockfiles;
- dependencies published from the `sneat-co` GitHub organization.

Consumer repositories enable it with:

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": [
    "config:recommended",
    "github>sneat-co/cicd"
  ]
}
```

Add ecosystem-specific presets before `github>sneat-co/cicd` when needed. Go
repositories currently also extend `github>sneat-co/sneat-renovate-go`.

## Prerequisite for private consumers

Because sneat-co repos are private, this repo must **allow Actions access from
other repositories in the organisation** so they can call these workflows/actions
(repo → Settings → Actions → General → *Access*, set to
"Accessible from repositories in the 'sneat-co' organization"). This is set via:

```bash
gh api -X PUT repos/sneat-co/cicd/actions/permissions/access \
  -f access_level=organization
```

### Private build artifact verification

`cf-deploy.yml` optionally accepts `build-github-app-client-id`,
`build-github-app-owner`, `build-github-app-repositories`, and the
`BUILD_GITHUB_APP_PRIVATE_KEY` secret. Supply all four together. The workflow
validates and normalizes the comma/newline repository list before minting a
short-lived installation token restricted to those repositories with contents
and attestations read permissions. The token is supplied as `GH_TOKEN` only to
the Build step, for authenticated release downloads and provenance verification;
the App installation must already allow both permissions. Publication and
Cloudflare deployment credentials remain separate. With no App inputs, the
existing `build-github-auth` behavior is unchanged.


### Dedicated private Go repository access for source builds

`cloudrun-deploy.yml` accepts optional `goprivate_git_repositories` (comma/newline
canonical `host/owner/repository`) and `goprivate_git_repository_token_secret`
(the name of an inherited GitHub secret). Supply both or neither. Call with
`secrets: inherit`; no new secret value is declared, minted or copied by this
configuration. Use a dedicated contents-read token restricted to the selected
repositories, and include those module paths in the caller's `goprivate`.

The named secret is resolved only for a real source build (`ci_run_id` empty,
nonempty `go_build_cmd`, and not `dry_run`). It must be present before source
fetch/build; missing credentials never borrow the Sneat token or DataTug App
token. Dry-run checks the nonsecret list/name configuration only and does not
prove credential availability or repository access. Artifact promotion skips
this source credential path.

Only HTTPS exact repository paths or optional terminal `.git` receive the token;
children, siblings, foreign hosts, malformed paths and other protocols do not.
The syntax and case-insensitive overlap contract follows `strongo/cicd`'s exact
repository credential mode. With `private_go_dependencies: true`, overlapping
Sneat namespace or exact DataTug backend/Core/CLI routes are rejected rather
than silently retaining another credential for the same recipient. The built-in
mode mints two SneatReleaser App tokens (contents read): one for DataTug
backend, Core and CLI, and one for `sneat-dev/readmeads`, which the Sneat token
cannot read; other `sneat-co/*` and `sneat-dev/*` paths use the Sneat token. Legacy-only
callers retain their existing behavior. The new helper appends process Git
configuration without overwriting declared built-in legacy routes; exact-only
mode clears ambient helper fallback even when process configuration already has
entries, preserving unrelated entries and restoring the original count on cleanup. Dedicated token/list files are runner-temporary mode600 and are
removed with helper registration after source build, including failure paths.
No dedicated token value or digest enters logs, artifacts, runtime secret sync
or deployment authority. Publish and pin this provider before wiring a caller;
this is not proof that a real source deploy has succeeded.
