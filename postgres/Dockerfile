# syntax=docker/dockerfile:1
# Keep this valid default aligned with versions.json default_major (make check verifies it).
# Makefile builds always override it with the selected matrix entry.
ARG POSTGRES_IMAGE=docker.io/postgres:18.7-bookworm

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
ARG POSTGRES_EXPECTED
ARG WAL2JSON_COMMIT
ARG REVISION=uncommitted
LABEL org.opencontainers.image.title="PostgreSQL with maintenance tools" \
      org.opencontainers.image.source="https://github.com/fifoa-labs/postgres-docker" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.version="${POSTGRES_EXPECTED}" \
      io.fifoa.postgres.variant="postgres" \
      io.fifoa.wal2json.commit="${WAL2JSON_COMMIT}"
USER root
RUN set -eu; \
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
