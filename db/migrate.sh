#!/bin/sh
# Run inside postgres:16 with /migrations pointing at the repository's db/.
set -eu
cd "${JEJU_DB_DIR:-/migrations}"
program=$(mktemp)
trap 'rm -f "$program"' EXIT
cat > "$program" <<'SQL'
\set ON_ERROR_STOP on
SELECT pg_advisory_lock(172903, 4100);
DO $$ BEGIN
 IF current_database()<>'jeju_property_v2' THEN RAISE EXCEPTION 'unexpected database'; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS migration;
CREATE TABLE IF NOT EXISTS migration.applied (
    version integer PRIMARY KEY, filename text NOT NULL, sha256 text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
SQL
for file in bootstrap/v2.sql migrations/*.sql; do
    [ -f "$file" ] || continue
    base=${file##*/}
    version=${base%%_*}
    case "$file" in bootstrap/*) version=5;; */0004_*|*/0005_*) continue;; esac
    version=$(echo "$version" | sed 's/^0*//')
    sum=$(sha256sum "$file" | cut -d' ' -f1)
    cat >> "$program" <<SQL
DO \$\$ BEGIN
 IF EXISTS(SELECT FROM migration.applied WHERE version=$version AND (sha256<>'$sum' OR filename<>'$base'))
 THEN RAISE EXCEPTION 'migration $version checksum mismatch'; END IF;
 IF EXISTS(SELECT FROM migration.applied WHERE version>$version)
 AND NOT EXISTS(SELECT FROM migration.applied WHERE version=$version)
 THEN RAISE EXCEPTION 'migration history gap at $version'; END IF;
END \$\$;
SELECT NOT EXISTS(SELECT FROM migration.applied WHERE version=$version) AS apply \gset
\if :apply
SQL
    if [ "$version" != 10 ]; then echo 'BEGIN;' >> "$program"; fi
    if [ "$version" = 5 ]; then
        cat >> "$program" <<'SQL'
SELECT to_regnamespace('v2') IS NULL AS fresh \gset
\if :fresh
SQL
        cat "$file" >> "$program"
        cat >> "$program" <<'SQL'
\else
DO $$ BEGIN
 IF to_regclass('v2.listing_detail_fetch_state') IS NULL OR
    NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='v2.crawl_run'::regclass
               AND conname='crawl_run_complete_scope_v2_chk')
 THEN RAISE EXCEPTION 'existing schema requires collector migrations through 0005'; END IF;
END $$;
\endif
SQL
    else
        sed -e '/^BEGIN;$/d' -e '/^COMMIT;$/d' "$file" >> "$program"
    fi
    if [ "$version" = 10 ]; then
        cat >> "$program" <<'SQL'
DO $$ BEGIN
 IF EXISTS(SELECT FROM pg_index JOIN pg_class ON pg_class.oid=indexrelid
           WHERE relnamespace='v2'::regnamespace AND NOT indisvalid)
 THEN RAISE EXCEPTION 'invalid index requires inspection before retry'; END IF;
END $$;
SQL
    fi
    echo "INSERT INTO migration.applied(version,filename,sha256) VALUES ($version,'$base','$sum');" >> "$program"
    if [ "$version" != 10 ]; then echo 'COMMIT;' >> "$program"; fi
    printf '%s\n' '\endif' >> "$program"
done
echo "DO \$\$ BEGIN IF (SELECT max(version) FROM migration.applied) <> $version THEN RAISE EXCEPTION 'unsupported schema version'; END IF; END \$\$;" >> "$program"
psql -X -f "$program"
