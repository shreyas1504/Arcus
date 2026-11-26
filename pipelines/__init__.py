"""Arcus data pipelines: Postgres staging, dbt marts, Airflow DAGs, gated asset publishing.

Nothing here runs on the API's request path. The live app keeps downloading a pinned,
SHA256-checked release (`python -m scenario.fetch_assets` on Render). This package only
produces a *candidate* release and the evidence that it is safe to pin.
"""
