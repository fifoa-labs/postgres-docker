# syntax=docker/dockerfile:1
# Keep this valid default aligned with versions.json default_major (make check verifies it).
# Makefile builds always override it with the selected matrix entry.
ARG POSTGRES_IMAGE=docker.io/postgres:18.7-bookworm

# Release assets are verified by BuildKit before COPY or execution. No downloader
# or Go compiler is added to the runtime; only the selected binary and license.
FROM scratch AS gosu-assets
ARG GOSU_RELEASE
ARG GOSU_COMMIT
ARG GOSU_AMD64_SHA256
ARG GOSU_ARM64_SHA256
ADD --checksum=sha256:${GOSU_AMD64_SHA256} https://github.com/tianon/gosu/releases/download/${GOSU_RELEASE}/gosu-amd64 /gosu-amd64
ADD --checksum=sha256:${GOSU_ARM64_SHA256} https://github.com/tianon/gosu/releases/download/${GOSU_RELEASE}/gosu-arm64 /gosu-arm64
ADD https://raw.githubusercontent.com/tianon/gosu/${GOSU_COMMIT}/LICENSE /gosu-LICENSE

# Compile native code against the EXACT server headers, never a floating APT version.
FROM ${POSTGRES_IMAGE} AS build-dependencies
USER root
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential ca-certificates git \
      "postgresql-server-dev-${PG_MAJOR}=${PG_VERSION}"; \
    rm -rf /var/lib/apt/lists/*

FROM build-dependencies AS wal2json-build
ARG WAL2JSON_COMMIT
RUN set -eu; \
    test "${#WAL2JSON_COMMIT}" -eq 40; \
    git init /src; cd /src; \
    git remote add origin https://github.com/eulerto/wal2json.git; \
    git fetch --depth=1 origin "$WAL2JSON_COMMIT"; \
    git checkout --detach FETCH_HEAD; \
    test "$(git rev-parse HEAD)" = "$WAL2JSON_COMMIT"; \
    make -j2 PG_CONFIG="/usr/lib/postgresql/${PG_MAJOR}/bin/pg_config"; \
    make install PG_CONFIG="/usr/lib/postgresql/${PG_MAJOR}/bin/pg_config" DESTDIR=/out; \
    install -D -m644 LICENSE /out/usr/local/share/licenses/wal2json/LICENSE

FROM ${POSTGRES_IMAGE} AS postgres
ARG TARGETARCH
ARG GOSU_RELEASE
ARG POSTGRES_EXPECTED
ARG WAL2JSON_COMMIT
ARG REVISION=uncommitted
LABEL org.opencontainers.image.title="PostgreSQL with maintenance tools" \
      org.opencontainers.image.source="https://github.com/fifoa-labs/postgres-docker" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.version="${POSTGRES_EXPECTED}" \
      io.fifoa.postgres.variant="postgres" \
      io.fifoa.wal2json.commit="${WAL2JSON_COMMIT}" \
      io.fifoa.gosu.version="${GOSU_RELEASE}"
USER root
# Avoid shadowing a build ARG with the base image's inherited GOSU_VERSION.
ENV GOSU_VERSION=${GOSU_RELEASE}
COPY --from=gosu-assets --chmod=0755 /gosu-${TARGETARCH} /usr/local/bin/gosu
COPY --from=gosu-assets --chmod=0644 /gosu-LICENSE /usr/local/share/licenses/gosu/LICENSE
RUN set -eu; \
    test "$(gosu --version | cut -d ' ' -f 1)" = "$GOSU_VERSION"; \
    test "$(gosu postgres id -u)" = "$(id -u postgres)"; \
    test "$(gosu postgres id -g)" = "$(id -g postgres)"; \
    apt-get update; \
    apt-get install -y --no-install-recommends python3; \
    rm -rf /var/lib/apt/lists/*; \
    test "$(postgres --version | awk '{print $3}')" = "$POSTGRES_EXPECTED"; \
    test -f "/usr/lib/postgresql/${PG_MAJOR}/lib/pg_stat_statements.so"; \
    test -f "/usr/lib/postgresql/${PG_MAJOR}/lib/auto_explain.so"; \
    install -d -o postgres -g postgres -m750 /backups
COPY --from=wal2json-build /out/ /
COPY --chmod=0755 postgres/maintenance.py /usr/local/lib/postgres-tools/maintenance.py
RUN set -eu; \
    for command in backup backups restore remove-old-backups; do \
      ln -s /usr/local/lib/postgres-tools/maintenance.py "/usr/local/bin/$command"; \
    done; \
    dpkg-query -W > /usr/local/share/postgres-tools-packages.txt
ENV BACKUP_DIR=/backups
# Keep the upstream entrypoint, PGDATA, user-switching and volume contracts unchanged.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=5 \
  CMD pg_isready -h 127.0.0.1 -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}" || exit 1
CMD ["postgres"]

# Deliberately unavailable through the Makefile until versions.json approves a commit.
FROM build-dependencies AS timescaledb-build
ARG TIMESCALEDB_COMMIT
RUN set -eu; \
    test "${#TIMESCALEDB_COMMIT}" -eq 40; \
    apt-get update; \
    apt-get install -y --no-install-recommends cmake libssl-dev; \
    rm -rf /var/lib/apt/lists/*; \
    git init /src; cd /src; \
    git remote add origin https://github.com/timescale/timescaledb.git; \
    git fetch --depth=1 origin "$TIMESCALEDB_COMMIT"; \
    git checkout --detach FETCH_HEAD; \
    test "$(git rev-parse HEAD)" = "$TIMESCALEDB_COMMIT"; \
    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
      -DPG_CONFIG="/usr/lib/postgresql/${PG_MAJOR}/bin/pg_config" \
      -DREGRESS_CHECKS=OFF -DWARNINGS_AS_ERRORS=OFF; \
    cmake --build build --parallel 2; \
    DESTDIR=/out cmake --install build; \
    install -D -m644 LICENSE /out/usr/local/share/licenses/timescaledb/LICENSE; \
    if test ! -f tsl/LICENSE-TIMESCALE; then exit 1; fi; \
    install -D -m644 tsl/LICENSE-TIMESCALE /out/usr/local/share/licenses/timescaledb/LICENSE-TIMESCALE

FROM postgres AS timescaledb
ARG TIMESCALEDB_COMMIT
LABEL io.fifoa.postgres.variant="timescaledb" \
      io.fifoa.timescaledb.commit="${TIMESCALEDB_COMMIT}"
COPY --from=timescaledb-build /out/ /
# With a Compose command override, explicitly keep timescaledb in the preload list.
# Installing the image does NOT run CREATE EXTENSION in any database.
CMD ["postgres", "-c", "shared_preload_libraries=timescaledb"]
