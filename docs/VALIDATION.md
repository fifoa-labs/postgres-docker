# Validation record — initial implementation and subsequent release work

## Current status — November 20, 2026

- PR #5 (`feature/legacy-backup-restore-compat`) was merged to `main` and
  enables TimescaleDB source pins: PG15.20 / TS2.28.5; PG16.16, PG17.12,
  PG18.7 / TS2.32.1. The canonical managed backup/restore engine remained
  byte-identical to the updated legacy `huydbui/postgres` copy at this review.
- The maintainer reported running the local TimescaleDB integration suite for
  all four PostgreSQL majors on both ARM64 and AMD64. The actual suite creates
  `timescaledb`, a `metrics` hypertable, inserts records and compares a
  database snapshot across managed backup/restore. It also checks other
  database features and volume persistence. These are local-image reports,
  **not** post-publication digest-by-digest checks or custom-job testing.
- The maintainer reported successful `make publish-all` direct stable
  multiarchitecture publication for **both plain and TimescaleDB families**.
  The final visible registry output for `18.7-timescaledb` showed AMD64 and
  ARM64 OCI image manifests, plus attestation manifests, at index digest
  `sha256:3f1386737461118c72491fc7dca9709d4fd17fe379e06f5a07c8658bb6b428f9`.
  Individual published digests for the other seven variants are not
  independently recorded here. This was **not** an RC promotion.
- On November 20, a genuine ~6.4 GB Atlas `huydbui/postgres:18.7`
  `backup --modern` archive was copied to a Mac, SHA-256 matched its manifest,
  and `restore --yes --confirm-db atlas` returned success into a FIFOA
  `18.7-timescaledb` development container. Follow-up queries reported
  PostgreSQL 18.7 with `pg_stat_statements` 1.12, `pg_trgm` 1.6 and
  `plpgsql` 1.0. **No TimescaleDB extension was installed in that source
  database.** Other server image migrations were reported working by the
  maintainer, but application-by-application restore drills were not supplied.
- Not yet proven by that real-data drill: portable backup of an
  **installed-but-unused** TimescaleDB extension into a **plain** FIFOA image;
  PostgreSQL 15/16 installed-extension removal; and legacy hypertable/job
  cross-image restoration. See [Portable migration](PORTABLE_MIGRATION.md).
- No new comprehensive vulnerability scan of the published eight-image
  family is recorded here. Direct publication does not constitute security
  sign-off.

## Historical checkpoint — November 15/16, 2026 (not current status)

- PR #4 (`fix/simple-push-no-rc`) introduces simple direct stable publishing;
  the maintainer reports `make test` passing **147 tests** and `make pre-push`
  passing, including Compose checks for majors 15–18. This is local fast-test
  evidence, not Docker integration or a registry publication.
- PR #4 is open and unmerged at this checkpoint. No new 15.20, 16.16 or 17.12
  stable GHCR publication is confirmed. A failed Fish/Python one-off command
  did not publish images and should not be reused.
- PostgreSQL 18.7 was previously promoted under `:18.7`, `:18`, `:latest`
  and `:18.7-r20261115.6`, all referencing the tested index digest
  `sha256:1c10fb4c1754b87956d8c619bad8a652147087747678f07fd3049e3b23f8c396`.
  An obsolete RC tag shares that GHCR package version. Never delete that
  version merely to remove its RC tag.
- Earlier security comparison for PostgreSQL 18.7 reported 181 to 180 findings,
  with `CVE-2026-61801` removed and no new findings. Other findings remain;
  this is not a blanket security sign-off. Both architecture candidate tests
  were reported passed before PG 18.7 promotion.
- The new `publish` workflow runs unit checks and inspects the published
  multiarchitecture index, but does **not** run published-digest database
  integration tests or security scans. No application deployment is implied.

## Scope and evidence

The initial local development-image matrix is complete. This is a validation
checkpoint, not a release announcement or permission to deploy.

- Implementation checkpoint: `dcb218e6f2eba0ef7d031d60f2cde13f29de5773`
  (`fix: restore create-aware archives and empty databases`).
- Branch during testing: `feature/postgres-image-hardening`.
- Test host reported by the maintainer: `tumble-planet`, an Apple Silicon Mac.
- Session: November 15, 2026, America/Chicago. UTC timestamps in the session's
  container and CI logs can be November 16.
- Local evidence: the maintainer ran the Makefile build/test commands and supplied
  the successful integration summaries during the development session. These are
  maintainer-reported results, not Docker runs performed by the assistant.

The implementation checkpoint is the source revision supplied for this test
session. Full local logs and a complete set of immutable image digests have not
been committed as evidence. Mutable `-dev` tags and pasted summaries are not
release attestations; published artifacts must be verified independently by digest; the
optional historical candidate workflow is not the normal publish path.

## Completed local integration matrix

| PostgreSQL | Development tag (previous registry) | linux/arm64 | linux/amd64 |
| --- | --- | --- | --- |
| 18.7 | `18.7-dev` | Passed | Passed |
| 17.12 | `17.12-dev` | Passed | Passed |
| 16.16 | `16.16-dev` | Passed | Passed |
| 15.20 | `15.20-dev` | Passed | Passed |

These runs used the previous personal registry namespace at the implementation
checkpoint above. Only the tag portion is shown to avoid presenting obsolete
image references as current instructions. The exact historical references remain
in that commit and the original session output; they have not been relabeled as
GHCR test results.

PostgreSQL 18's first successful ARM64 run reported `(native)`; its startup logs
identified `aarch64`. The remaining runs explicitly selected the platform. AMD64
was targeted through Docker on the same Mac; this record does not claim native
AMD64 hardware validation or identify an emulation backend from the summaries.

Each reported run ended with `ALL INTEGRATION CHECKS PASSED` for its image and
platform. The suite covers empty database restore, properties-only restore,
initialization and version checks, application startup arguments, observability
libraries, actual wal2json decoding, populated backup/restore, corruption
rejection, scoped retention, and data/backup persistence across container
recreation. It uses disposable containers and volumes rather than application
Compose services. This is correctness validation of the test fixtures, not a
production-size performance benchmark or a restore drill for every application.

## Independently checked CI evidence

GitHub Actions run [43783509620](https://github.com/fifoa-labs/postgres-docker/actions/runs/43783509620)
checked out the implementation checkpoint above. Its `quality` job ran
`make check` successfully on the Ubuntu 24.04 runner. The job log reports:

```text
Repository structure, version matrix and 7 Python source files validated.
Ran 89 tests in 0.171s
OK
```

That run was triggered by a push. Its `pull-request-image` and
`full-image-matrix` jobs were skipped by their event conditions. Do not describe
this as eight successful GitHub-hosted container jobs: the eight integration
results above came from the maintainer's Mac.

The successful quality log also reports a Node.js 20 deprecation warning for
the pinned checkout action, which the runner executed with Node.js 24. Track a
reviewed checkout-action update separately; do not silently change its pin or
claim the CI run was warning-free.

## What remains separate

| Gate | Status at this checkpoint |
| --- | --- |
| Local plain-image integration matrix | All eight combinations passed, as reported above |
| Fast checks on implementation checkpoint | GitHub quality job passed, 89 tests |
| Pull-request container check | Not yet run in the cited push workflow |
| GitHub-hosted full native matrix | Not yet run in the cited push workflow |
| TimescaleDB images | At this **historical** checkpoint, compatibility-gated; see current status above |
| Image/package vulnerability review | No completed scan report recorded here |
| Frozen release inputs and candidate receipts | Not created by this local test session |
| Candidate-digest verification | Applied to the **historical optional** promotion route; direct publisher has no candidate stage |
| Merge, publication and application deployment | Not performed at this **historical** checkpoint; see current status above |

Follow [Releasing](RELEASING.md) for the remaining release requirements. Do not
edit candidate receipts or mark release verification complete using these local
results. A subsequent build can differ because base tags and package repositories
are mutable. Record scans and verification against the actual candidate artifacts.

## Registry namespace change

Subsequent development uses `ghcr.io/fifoa-labs/postgres`, configured in
`versions.json`. This changes output names, not PostgreSQL packages, maintenance
behavior or backup formats. The eight passes above still describe their original
artifacts, not published GHCR images. A new simple GHCR publication needs its own build, registry authentication,
read permissions and digest verification. Legacy candidates additionally need
their own receipt.
Do not transfer earlier candidate verification between repositories or edit old
receipts to make them match. See [Releasing](RELEASING.md).

## Local workspace notes

Building another platform replaces that platform-neutral local `-dev` tag; it
does not change a running container. Before using a development tag for native
ARM64 work again, explicitly build the desired platform, for example:

```bash
make build-postgres-18 PLATFORM=linux/arm64
```

Recreating a development container to use a newly built image is a separate
operation. Preserve its environment, data volume and backup mount. Do not delete
volumes or reset an application database as part of this validation checkpoint.

Documentation-only changes recording these results do not require repeating all
eight local builds. Any later changes to image inputs, maintenance behavior or
the integration suite need the relevant checks again. Keep `make check` green
and follow the full release gates before publication.
