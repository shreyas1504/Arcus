"""Publish gate E8/E14 and the pin edit E15. Nothing here touches the network or GitHub."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile

import pytest

from pipelines import config, publish, run

SHA_A = "a" * 64
SHA_B = "b" * 64


def green_status(**overrides) -> dict:
    """What a fully green live run records."""
    steps = {name: {"ok": True, "detail": {}} for name in run.STEPS}
    steps["verify"]["detail"] = {"fixture": False, "manifest_sha256": SHA_A}
    steps["build_library"]["detail"] = {"embedder": "onnx:BAAI/bge-small-en-v1.5"}
    steps["pack"]["detail"] = {"version": 2, "archive": "dist/arcus-scenario-assets-v2.tar.gz", "sha256": SHA_B}
    steps["compare"]["detail"] = {"changed": True, "changed_members": ["factor_history.npz"]}
    status = {"source": "live", "steps": steps}
    for key, value in overrides.items():
        status[key] = value
    return status


def test_all_green_and_publish_true_proposes_a_release():
    decision = publish.decide(green_status(), "true")
    assert decision["publish"] is True and decision["artifact_only"] is False
    assert decision["tag"] == "scenario-assets-v2" and decision["sha256"] == SHA_B


# --------------------------------------------------------------------------- E14


@pytest.mark.parametrize("flag", [None, "", "false", "False", "0", "yes", "1"])
def test_e14_publish_not_true_means_artifact_only(flag):
    decision = publish.decide(green_status(), flag)
    assert decision["publish"] is False and decision["artifact_only"] is True
    assert "PUBLISH is not true" in decision["reason"]


def test_e14_decide_writes_github_outputs(tmp_path, monkeypatch, data_dir):
    run.write_status(green_status())
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("PUBLISH", "false")
    assert publish.main(["decide"]) == 0
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert lines["publish"] == "false" and lines["artifact_only"] == "true"
    assert lines["tag"] == "scenario-assets-v2"


def test_e14_fixture_builds_are_never_published():
    status = green_status(source="fixture")
    status["steps"]["verify"]["detail"]["fixture"] = True
    assert "fixture" in publish.decide(status, "true")["reason"]
    assert publish.decide(status, "true")["publish"] is False


def test_e14_stub_embedder_is_never_published():
    status = green_status()
    status["steps"]["build_library"]["detail"]["embedder"] = "fixture-hash"
    assert publish.decide(status, "true")["publish"] is False


def test_e14_unchanged_rebuild_is_not_published():
    status = green_status()
    status["steps"]["compare"]["detail"] = {"changed": False, "changed_members": []}
    decision = publish.decide(status, "true")
    assert decision["publish"] is False and "identical" in decision["reason"]


# --------------------------------------------------------------------------- E8 / E13 at the gate


@pytest.mark.parametrize("step", run.STEPS)
def test_e08_e13_any_red_or_missing_step_blocks_publish(step):
    status = green_status()
    status["steps"][step] = {"ok": False, "error": "StepFailed: boom"}
    decision = publish.decide(status, "true")
    assert decision["publish"] is False and step in decision["reason"]
    del status["steps"][step]
    assert publish.decide(status, "true")["publish"] is False


def test_e08_stale_freshness_blocks_publish():
    status = green_status()
    status["steps"]["dbt_freshness"] = {"ok": False, "error": "StepFailed: dbt source freshness exited 1"}
    assert publish.decide(status, "true")["reason"] == "gates not green: dbt_freshness"


# --------------------------------------------------------------------------- pin


def test_current_pin_reads_the_committed_defaults():
    pin = publish.current_pin()
    assert pin["version"] >= 1 and len(pin["sha256"]) == 64
    assert pin["url"] == publish.release_url(pin["version"])


def test_pin_rewrites_only_url_and_sha(tmp_path):
    target = tmp_path / "fetch_assets.py"
    shutil.copyfile(publish.FETCH_ASSETS, target)
    before = target.read_text()
    current = publish.current_pin(target)
    change = publish.write_pin(current["version"] + 1, SHA_B, target)
    after = target.read_text()
    assert change["after"] == {"url": publish.release_url(current["version"] + 1), "version": current["version"] + 1, "sha256": SHA_B}
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    assert len(changed) == 2 and len(before.splitlines()) == len(after.splitlines())


@pytest.mark.parametrize("version,sha", [(1, SHA_B), (0, SHA_B), (99, "not-a-sha"), (99, SHA_B.upper())])
def test_pin_refuses_old_versions_and_bad_hashes(tmp_path, version, sha):
    target = tmp_path / "fetch_assets.py"
    shutil.copyfile(publish.FETCH_ASSETS, target)
    with pytest.raises(config.PipelineError):
        publish.write_pin(version, sha, target)


# --------------------------------------------------------------------------- E15


def _assets_test(archive, pinned_sha) -> int:
    env = {**os.environ, "SCENARIO_LOCAL_ARCHIVE": str(archive), "SCENARIO_ASSET_SHA256": pinned_sha,
           "PYTHONPATH": str(config.ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "backend/tests/test_scenario_assets.py::test_sha256_is_pinned_and_matches_the_built_archive",
         "backend/tests/test_scenario_assets.py::test_local_archive_contains_exactly_the_members"],
        cwd=config.ROOT, env=env, capture_output=True,
    ).returncode


def test_e15_pin_sha_mismatch_fails_test_scenario_assets(tmp_path):
    for name in ("library.npz", "library.json", "factor_history.npz", "calibration.json"):
        (tmp_path / name).write_bytes(name.encode())
    archive = tmp_path / "arcus-scenario-assets-v9.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name in ("library.npz", "library.json", "factor_history.npz", "calibration.json"):
            tar.add(tmp_path / name, arcname=name)
    real = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert _assets_test(archive, real) == 0      # the pin matches the archive: green
    assert _assets_test(archive, SHA_A) != 0     # the pin does not: red
