# Validation record — first implementation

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
release attestations; release candidates must be verified independently by digest.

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
| TimescaleDB images | Compatibility-gated; no real TimescaleDB image validation claimed |
| Image/package vulnerability review | No completed scan report recorded here |
| Frozen release inputs and candidate receipts | Not created by this local test session |
| Candidate-digest verification | Still required for both architectures before promotion |
| Merge, publication and application deployment | Separate review/approval steps; not performed by this record |

Follow [Releasing](RELEASING.md) for the remaining release requirements. Do not
edit candidate receipts or mark release verification complete using these local
results. A subsequent build can differ because base tags and package repositories
are mutable. Record scans and verification against the actual candidate artifacts.

## Registry namespace change

Subsequent development uses `ghcr.io/fifoa-labs/postgres`, configured in
`versions.json`. This changes output names, not PostgreSQL packages, maintenance
behavior or backup formats. The eight passes above still describe their original
artifacts, not published GHCR images. A new GHCR candidate needs its own build,
registry authentication, read permissions, digest verification and release receipt.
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
