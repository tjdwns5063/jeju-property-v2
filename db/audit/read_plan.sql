-- Isolated evaluation: pg_trgm, index and write-cost experiments roll back together.
BEGIN;
EXPLAIN (ANALYZE,BUFFERS) SELECT count(*) FROM v2.official_asking_source WHERE official_id=:'oid';
EXPLAIN (ANALYZE,BUFFERS) SELECT count(*) FROM v2.price_fact WHERE official_id=:'oid';
CREATE TEMP TABLE price_write AS SELECT * FROM v2.price_fact WITH NO DATA;
EXPLAIN (ANALYZE,BUFFERS) INSERT INTO price_write SELECT * FROM v2.price_fact;
TRUNCATE price_write;
CREATE INDEX ON price_write(official_id,exclusive_area_m2,day);
EXPLAIN (ANALYZE,BUFFERS) INSERT INTO price_write SELECT * FROM v2.price_fact;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE TEMP TABLE names AS SELECT name FROM v2.official_complex;
ANALYZE names;
EXPLAIN (ANALYZE,BUFFERS) SELECT name FROM names WHERE name ILIKE '%부영%';
CREATE INDEX ON names USING gin (name gin_trgm_ops);
EXPLAIN (ANALYZE,BUFFERS) SELECT name FROM names WHERE name ILIKE '%부영%';
SELECT a.indexrelid::regclass,b.indexrelid::regclass FROM pg_index a JOIN pg_index b
 ON a.indrelid=b.indrelid AND a.indexrelid<b.indexrelid AND a.indkey=b.indkey
 AND a.indclass=b.indclass AND a.indoption=b.indoption AND a.indisunique=b.indisunique
 AND a.indcollation=b.indcollation AND a.indexprs::text IS NOT DISTINCT FROM b.indexprs::text
 AND a.indpred::text IS NOT DISTINCT FROM b.indpred::text
 WHERE a.indrelid::regclass::text LIKE 'v2.%';
ROLLBACK;
