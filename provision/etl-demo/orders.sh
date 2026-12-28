#!/bin/sh
set -eu
# The only password-free role can read exactly the synthetic table on a private network.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
REVOKE ALL ON DATABASE orders FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE ROLE orders_reader LOGIN;
GRANT CONNECT ON DATABASE orders TO orders_reader;
GRANT USAGE ON SCHEMA public TO orders_reader;
CREATE TABLE daily_orders AS
SELECT d AS day_number, 'C' || lpad((i % 30)::text, 2, '0') AS buyer,
       CASE WHEN i % 3 = 0 THEN 'E' ELSE 'W' END AS region,
       i + 1 AS days, i % 4 + 1 AS units, 10 AS price, (i % 7 < 2)::int AS refund_7d
FROM generate_series(1,31) AS d, generate_series(0,119) AS i;
ALTER TABLE daily_orders ADD PRIMARY KEY (day_number, days);
GRANT SELECT ON daily_orders TO orders_reader;
SQL
sed -i '1ihost orders orders_reader all trust' "$PGDATA/pg_hba.conf"
