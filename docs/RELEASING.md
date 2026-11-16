# Release procedure

A local build, a registry candidate, a release alias and a deployed database are
four separate operations. None happens automatically as a side effect of another.
The Makefile is the supported interface. Registry commands require an explicit
confirmation, a release identifier, clean main and a commit matching GitHub main.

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

## Candidate -> verify -> promote

The following is a procedure, NOT an instruction to publish the first batch now.
Use a new `YYYYMMDD.N` identifier for every attempt that creates a new candidate.
Authenticate to your registry separately; never commit registry credentials.

```bash
make candidate-postgres-18 RELEASE=20261115.1 CONFIRM=publish
make verify-postgres-18 RELEASE=20261115.1 CONFIRM=verify
make promote-postgres-18 RELEASE=20261115.1 CONFIRM=release
```

Candidate builds push a uniquely named `-rc-...` multi-architecture image with
provenance and an SBOM. They do not move production aliases. The exact returned
digest, source commit, version matrix hash and verification status are saved under
`.artifacts/`; keep this receipt on the machine performing the release.

Verify runs the actual container suite against THAT digest on AMD64 and ARM64.
Docker Desktop may provide emulation for the other platform; a daemon without
such support must be configured appropriately. The command resets prior results
before rerunning and records each architecture only after its test succeeds.

Promotion refuses an existing immutable revision tag and requires both results.
It uses `docker buildx imagetools create` from the tested digest: no rebuild.
For PostgreSQL 18, approved aliases include:

```text
huydbui/postgres:<version>-r<release>
huydbui/postgres:<version>
huydbui/postgres:18
huydbui/postgres:latest
```

Other majors do not change `latest`. Optional variants use `-timescaledb` in
all corresponding tag families, including `latest-timescaledb`. There is no
`-standard` family. Revision tags are immutable by this workflow's policy;
registry permissions must prevent unrelated writers from overwriting them.

Do not bypass the compatibility gate to publish TimescaleDB. No GitHub Actions
workflow in this repository logs into a registry or publishes an image.

## Deploy separately

A repository release never edits consumer Compose files. Inventory each existing
cluster and database, installed extensions, preload settings, replication slots,
image digest and volume layout before an upgrade. Restore-test an independent
backup. Stop/restart services deliberately and verify application behavior.

The old images installed TimescaleDB automatically in some initialized databases.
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
