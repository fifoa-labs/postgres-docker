# Release procedure

## Simple publishing (recommended)

`make build-postgres-18` remains a local-only build. Use
`make publish-postgres-18` to build and publish that major. `make publish`
publishes all four majors. `make push` remains a compatibility alias for image
publishing, but `publish` is the recommended unambiguous name. Git pushes are
separate and never performed by these image commands.


From a clean checkout with Docker logged into GHCR, run `make publish` to build
and publish all supported PostgreSQL majors (15, 16, 17, 18) for AMD64 and
ARM64 directly to their stable version and major tags. `latest` is updated
only for the default major (18). To publish one major, run
`make publish-postgres-16`. `make publish-timescaledb` publishes all four
TimescaleDB variants; `make publish-all` publishes both image families.
`make publish-timescaledb-18` publishes only PostgreSQL 18 with TimescaleDB.
No RC tags, release IDs, or confirmation flags are
created or required. The command runs repository checks and unit tests before
building and stops on failure. It inspects the resulting registry manifest,
but does not replace per-architecture runtime integration testing or security
review; run those separately when required. Stable tags are intentionally
updated in place.

The older candidate/verify/promote process below is retained for historical
compatibility, **not required or recommended for the current personal-image
publishing workflow**. The simple publisher checks
that the working tree is clean, but currently does not enforce `main` or equality
with `origin/main`. Review the source branch before publishing. It inspects the
published index, but does not test each published platform at runtime or scan
for vulnerabilities. No application deployment occurs.


A local development build, stable registry publication and deployment are
distinct operations. The Makefile is the supported interface. Normal publishing
uses `make publish-postgres-<major>`, `make publish`,
`make publish-timescaledb[-<major>]`, or `make publish-all`, with no release identifier,
RC tag or confirmation flag. The older candidate/verify/promote workflow remains
available for compatibility, but is not the recommended path.

## GHCR access and first publication

The default image repository is **`ghcr.io/fifoa-labs/postgres`**, configured in
`versions.json`. Keep the `ghcr.io` hostname: an unqualified image name targets
Docker Hub instead. The source repository remains `fifoa-labs/postgres-docker`.
Official PostgreSQL base-image references are build inputs, not output destinations.

For local publication, use a GitHub personal access token **(classic)** with
`write:packages` and an account permitted to create/write packages in `fifoa-labs`.
If the organization requires SSO, authorize the token for it. Use `read:packages`
and package read access on machines that only pull private images. Do not request
`delete:packages` for this workflow. Authenticate with your own GitHub username,
not the organization name:

```bash
docker login ghcr.io --username YOUR_GITHUB_USERNAME
```

Replace `YOUR_GITHUB_USERNAME`; enter the token at Docker's password prompt.
Do not put it in command arguments, Git, build arguments, receipts or chat.
For automation, supply it from a secret store through `--password-stdin`.
Git authentication and a prior Docker Hub login do not authenticate GHCR.

New GHCR packages default to private. Confirm intended package visibility and
organization/team/machine access after the first publication; this repository
does not change those settings. The Dockerfile already has the
`org.opencontainers.image.source` label pointing to the source repository to
associate the package when published. Organization policy can affect permissions
and inheritance. Public pulls do not require authentication; private pulls do.

Before publication, unset any obsolete shell `IMAGE_REPOSITORY` override to use
the matrix default, then inspect `make matrix`. An intentional override must be
consistent throughout any legacy candidate, verify and promote sequence. Authorization errors are not proof that a tag is absent: resolve credentials
and package permissions rather than bypassing the existing no-overwrite guard.

Changing the output repository does not rename running containers/local tags or
move existing registry packages. Old release receipts belong to their original
repository, commit and matrix; do not edit or reuse them for GHCR verification.
The simple publishing workflow needs no release identifier or candidate.
TimescaleDB stable tags use the `-timescaledb` suffix (including
`latest-timescaledb` for major 18); plain tags remain unchanged.
Preserve earlier receipts if using the historical workflow. Direct stable
publication **does not create a receipt**; record and retain the resulting
registry digest independently. Test a published digest on both architectures
before calling it runtime-verified. The previous development-image matrix is
not evidence of GHCR authentication, publication or pull permissions.

## Before a release

Review the relevant PostgreSQL release notes and each native extension's
compatibility/security requirements. Update `versions.json`. Verify base images
and matching development-header packages exist for BOTH architectures. Native
modules are rebuilt against the exact PostgreSQL headers; do not bypass new server
security checks to load an older module.

Run `make pre-push` on the feature branch, native image tests and the full CI matrix. Review package/image
vulnerabilities with your chosen scanner. Resolve findings or record a reviewed
exception; an SBOM is an inventory, not a vulnerability scan or a safety verdict.
Review the PR and merge it. Pull main and confirm the working tree is clean.
On main use `make check`, `make check-git-diff`, and `make check-compose` as needed;
`make pre-push` deliberately rejects main and is not a release-approval bypass.
Passing pre-push never substitutes for image tests, scans or candidate verification.

Pin base-image manifest-list digests in `versions.json` when freezing release
inputs. Exact patch tags alone are mutable; APT repositories can also change.
The builder asserts the actual server version, and the runtime records installed
Debian packages in `/usr/local/share/postgres-tools-packages.txt`. Preserve the
release receipt and BuildKit provenance/SBOM with the released image.

## Historical candidate -> verify -> promote (optional; creates RC tags)

This section documents old tooling for backward compatibility. The recommended
current workflow is direct stable publishing above; no RC process is necessary.

The following is a procedure, NOT an instruction to publish the first batch now.
Use a new `YYYYMMDD.N` identifier for every attempt that creates a new candidate.
Authenticate to GHCR as above; never commit registry credentials.

```bash
make candidate-postgres-18 RELEASE=20261115.1 CONFIRM=publish
make verify-postgres-18 RELEASE=20261115.1 CONFIRM=verify
make promote-postgres-18 RELEASE=20261115.1 CONFIRM=release
```

Candidate builds push a uniquely named `-rc-...` multi-architecture image with
provenance and an SBOM. They do not move production aliases. The exact returned
digest, source commit, version matrix hash and verification status are saved under
`.artifacts/`; keep this receipt on the machine performing the release.
A candidate tag has the form
`ghcr.io/fifoa-labs/postgres:<version>-rc-<release>-<commit-prefix>`.
The `candidate` and `verify` commands leave normal release aliases unchanged.

Verify runs the actual container suite against THAT digest on AMD64 and ARM64.
Docker Desktop may provide emulation for the other platform; a daemon without
such support must be configured appropriately. The command resets prior results
before rerunning and records each architecture only after its test succeeds.

Promotion refuses an existing immutable revision tag and requires both results.
It uses `docker buildx imagetools create` from the tested digest: no rebuild.
For PostgreSQL 18, approved aliases include:

```text
ghcr.io/fifoa-labs/postgres:<version>-r<release>
ghcr.io/fifoa-labs/postgres:<version>
ghcr.io/fifoa-labs/postgres:18
ghcr.io/fifoa-labs/postgres:latest
```

Other majors do not change `latest`. Optional variants use `-timescaledb` in
all corresponding tag families, including `latest-timescaledb`. There is no
`-standard` family. Revision tags are immutable by this workflow's policy;
registry permissions must prevent unrelated writers from overwriting them.

TimescaleDB variants are enabled in the pinned matrix; validate extension-bearing restores separately before using them for databases that depend on TimescaleDB. No GitHub Actions
workflow in this repository logs into a registry or publishes an image.

## Pull the verified candidate

After candidate verification passes, authenticate each project-test machine as
needed, then use the receipt's exact digest:

```text
docker pull ghcr.io/fifoa-labs/postgres@sha256:<verified-digest>
```

The digest is a placeholder, not a published artifact. Use the same fully qualified
reference in an isolated project Compose configuration. Do not promote stable
aliases as a prerequisite for testing. Review the deployment precautions below
before attaching any existing database or backup volume.

## Deploy separately

For a source that had TimescaleDB available but does not use it, follow the
[portable migration runbook](PORTABLE_MIGRATION.md). A plain image cannot load
`timescaledb` from `shared_preload_libraries`; check all database extension
catalogs and use a new volume for the first plain-image restore test.

A repository release never edits consumer Compose files. Inventory each existing
cluster and database, installed extensions, preload settings, replication slots,
image digest and volume layout before an upgrade. Restore-test an independent
backup. Stop/restart services deliberately and verify application behavior.

The old images installed TimescaleDB automatically in some initialized databases.
The FIFOA optional TimescaleDB image provides the library but does **not**
automatically create the extension in a new database.
No production hypertable use does not prove the extension is absent. A plain
image lacks its library; leaving `timescaledb` in `shared_preload_libraries` will
prevent startup. Do not remove an installed extension with CASCADE as an automatic
migration. Keep prior image digests and an independently tested recovery route.

Within-major PostgreSQL updates ordinarily do not require pg_upgrade, but release
notes can require reindexing, extension rebuilds or other checks. Minor-version
replacement is not permission to skip those checks. Major upgrades require a
separate migration strategy and must not reuse an incompatible data directory.

## Reference sources

- November release: https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/
- PostgreSQL 18.7 notes: https://www.postgresql.org/docs/18/release-18-7.html
- Official image contracts: https://hub.docker.com/_/postgres
- wal2json source/releases: https://github.com/eulerto/wal2json/releases
- Output-plugin allowlist: https://www.postgresql.org/docs/18/runtime-config-replication.html

- GitHub Container Registry: https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry
