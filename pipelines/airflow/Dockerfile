# Airflow 2.10 plus what the pipeline steps import. dbt lives in its own venv so its
# pins never fight Airflow's (the usual dbt-in-Airflow dependency clash).
FROM apache/airflow:2.10.5-python3.11

USER root
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
USER airflow

COPY pipelines/airflow/requirements-airflow.txt /tmp/requirements-airflow.txt
# Pinning apache-airflow in the same install stops pip from up- or downgrading it.
RUN pip install --no-cache-dir "apache-airflow==2.10.5" -r /tmp/requirements-airflow.txt

RUN python -m venv /home/airflow/dbt-venv \
 && /home/airflow/dbt-venv/bin/pip install --no-cache-dir "dbt-core>=1.10,<2" "dbt-postgres>=1.9,<2"

WORKDIR /opt/arcus
