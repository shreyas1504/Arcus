-- One Postgres server, two databases: `arcus` (the warehouse) and `airflow` (its metadata).
CREATE DATABASE airflow OWNER arcus;
