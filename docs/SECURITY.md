# Image security and same-version rebuilds

This image is reusable PostgreSQL infrastructure. Security checks and maintenance
behavior are application-independent; no project data or credentials belong in it.
Read this with [Releasing](RELEASING.md) and [Operations](OPERATIONS.md).

## Pinned startup helper

The shared PostgreSQL 15-18 runtime replaces the inherited `gosu` binary with the
official **1.20** release. `versions.json` pins the release, its full source commit
for the license, and distinct SHA-256 digests for the AMD64 and ARM64 assets.
Build arguments are supplied by `tools/images.py`; there is no floating latest
helper download or fallback to the base image's older binary.

BuildKit verifies each binary download using `ADD --checksum` in an intermediate
scratch stage, before the binary can execute. Only the target architecture's
binary and its source-pinned Apache license enter the runtime. No downloader,
Go compiler, pip dependency, custom entrypoint or blanket OS upgrade is added.
The PostgreSQL/wal2json versions, official entrypoint, data layouts, `/backups`
and all four maintenance commands are unchanged.

The build ARG is deliberately named `GOSU_RELEASE`, not `GOSU_VERSION`: inherited
ENV values take precedence over same-named ARG values. The runtime explicitly
sets `GOSU_VERSION` from the reviewed release and asserts its actual version and
PostgreSQL UID/GID switching during the build.

Every `make test-postgres-<major>` and candidate `verify` run additionally starts
a short-lived, network-disabled, read-only helper-check container. It checks:

- Exact installed binary checksum, architecture, version and version environment.
- Named PostgreSQL UID/GID switching and numeric UID/GID switching.
- Child failure exit-code propagation, unknown-user rejection and license presence.

There are no application mounts, credentials or ports in that probe. Docker
removes its disposable container and associated anonymous volumes with `--rm`.
The existing full PostgreSQL integration suite follows only if the helper check
passes. A failed architecture is not recorded as verified in a release receipt.

`.github/workflows/image-inputs.yml` builds/tests all four majors on native AMD64
and ARM64 runners for pull requests changing image inputs, tooling or tests. It
also supports manual dispatch. This supplements the existing Validate workflow;
it does not publish images. Runner availability and billing still apply. Actual
CI results must be checked; the presence of a workflow is not passing evidence.

## Finding addressed, and what this does not claim

The maintainer's AMD64 scan of initial 18.7 digest
`sha256:ec226422cac233a8273f42302b563f6575b930c58dbf1ef84b65342ca76d31dc`
reported 181 findings (4 critical, 48 high, 46 medium, 70 low, 13 unspecified).
The subsequent location scan associated `CVE-2026-61801` and `CVE-2025-68121`
with `/usr/local/bin/gosu`. These are baseline reports, not scans of this change.

Upstream gosu 1.20 contains `github.com/moby/sys/user` **0.4.1**, the fix for
`CVE-2026-61801`. The release asset checksums are taken from GitHub's upstream
release-asset metadata. They are reviewed pins, not checksums downloaded from an
untrusted adjacent file during each build. The license URL uses the exact source
commit `29b939aa5bd4dc588af765b8248f6e39150d2565`.

**This update does not claim to fix all 181 findings.** Official gosu 1.20 binaries
still use Go 1.24.6. Go version-based findings can remain; neither a successful
helper test nor a lower scanner count proves that all vulnerable functions are
unreachable. Use upstream guidance and function-level analysis where appropriate,
and record precise evidence before classifying a finding as inapplicable.
No global ignore rule, severity filtering or fabricated VEX exception is added.

The other Debian/library findings remain a separate review. Do not remove needed
libraries, change Debian distributions, disable PostgreSQL features, or run broad
package upgrades just to lower a count. Fix supported applicable issues, scan both
architectures, and record reviewed exceptions with scope and rationale. An SBOM
is an inventory, not a completed vulnerability review.

## Publication checkpoint and recommended publishing

The following older digest is a **historical** reference, not a statement
about the latest stable tag. PostgreSQL 18.7 was previously promoted to `:18.7`, `:18` and `:latest`
from tested index digest
`sha256:1c10fb4c1754b87956d8c619bad8a652147087747678f07fd3049e3b23f8c396`.
The legacy RC tag remains attached to that same GHCR version; do **not** delete
that package version to remove only the RC tag. On November 20, 2026, the maintainer reported completing `make publish-all`
for the plain and TimescaleDB variants of PostgreSQL 15–18. The final
`18.7-timescaledb` OCI index showed AMD64 and ARM64 manifests; individual
other published digests and new vulnerability scans are not recorded here.

PR #4 is merged. The normal route is `make publish-postgres-<major>`,
`make publish`, `make publish-timescaledb`, or `make publish-all`: direct
stable multiarchitecture builds, no RC tags or release identifiers. The publisher checks the registry manifest but does not execute
post-push runtime tests or scan vulnerabilities. Keep security review and per-architecture verification as distinct evidence;
the historical candidate procedure below is optional, not part of ordinary
publication. A completed registry push is not proof that each platform passed
a vulnerability scan.

## Legacy same-version candidate workflow (optional)

A helper fix does not change the PostgreSQL version or introduce another image
family. Once a new candidate passes verification and security review, promotion
updates the **same** `:18.7`, `:18`, and `:latest` aliases. For other majors it
updates their version and major aliases; only the default major changes `latest`.
The package stays private unless its owner separately changes its visibility.

Use a fresh release identifier (for example `20261115.6`, only if unused) to keep
build receipts and candidate/revision tags separate. This is internal traceability,
not a requirement that consuming projects change to a new tag name. Existing
candidate/revision tags are still protected against overwrites; stable aliases
are intentionally movable. No force-push or deletion of previous images is needed.

From clean reviewed `main` matching GitHub, with GHCR authentication:

```bash
make candidate-postgres-18 RELEASE=20261115.6 CONFIRM=publish
make verify-postgres-18 RELEASE=20261115.6 CONFIRM=verify
```

Then scan the **new receipt's digest**, not the old `:18.7` alias. For each of
`linux/amd64` and `linux/arm64`, use `docker scout cves --platform ...` and preserve
the complete report. Confirm the Moby parser finding is gone, and assess remaining
findings. Follow all remaining release requirements in [Releasing](RELEASING.md).
Only after that review:

```bash
make promote-postgres-18 RELEASE=20261115.6 CONFIRM=release
```

Promotion points normal tags at the tested digest without rebuilding. If using the legacy process for another major, never reuse verification from
older source or edit a receipt to make it match. PostgreSQL version tags stay
`15.20`, `16.16`, `17.12` and `18.7` for this fix.

Keep `.artifacts/` receipts and raw scans outside Git and back them up separately.
A reviewed summary, exact artifact identifiers and CI links may be recorded in
release documentation. Repointing a tag does not restart containers and does not
change consumers pinned to an older digest. Application deployment is separate.

## Primary sources

- [gosu 1.20 release](https://github.com/tianon/gosu/releases/tag/1.20)
- [Release-asset checksums](https://api.github.com/repos/tianon/gosu/releases/tags/1.20)
- [gosu security policy](https://github.com/tianon/gosu/blob/1.20/SECURITY.md)
- [Go vulnerability analysis](https://go.dev/doc/security/vuln/)
- [Dockerfile checksummed downloads](https://docs.docker.com/reference/dockerfile/#add---checksum)
- [Docker Scout CVE reports](https://docs.docker.com/reference/cli/docker/scout/cves/)
