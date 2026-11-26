"""Library edge cases E10-E13: the events gate, packing, determinism, stop-on-failure."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from pipelines import config, run
from scenario import build_library, data, fetch_assets


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- E10


def test_e10_events_gate_runs_the_existing_test_file_unchanged(monkeypatch):
    calls = []
    monkeypatch.setattr(run, "_run", lambda cmd, **kw: calls.append((cmd, kw)))
    run.step_events_gate()
    (cmd, kw), = calls
    assert cmd[1:4] == ["-m", "pytest", "backend/tests/test_scenario_events.py"]
    assert kw["env"] == {"SCENARIO_REQUIRE_VERIFIED": "1"}


def test_e10_a_failing_events_gate_raises(monkeypatch):
    monkeypatch.setattr(run.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1))
    with pytest.raises(run.StepFailed, match="exited 1"):
        run.step_events_gate()


def test_e10_events_gate_passes_on_the_committed_events():
    run.step_events_gate()  # the real backend test on the real scenario/events/*.jsonl


def test_e10_events_gate_runs_before_anything_is_loaded():
    assert run.STEPS.index("events_gate") < run.STEPS.index("load") < run.STEPS.index("build_library")


# --------------------------------------------------------------------------- E11


@pytest.mark.parametrize("missing", fetch_assets.MEMBERS)
def test_e11_pack_refuses_incomplete_members(tmp_path, missing):
    for name in fetch_assets.MEMBERS:
        if name != missing:
            (tmp_path / name).write_bytes(b"x")
    with pytest.raises(SystemExit, match=f"Missing in .*{missing}"):
        fetch_assets.pack(tmp_path, tmp_path / "out.tar.gz")
    assert not (tmp_path / "out.tar.gz").exists()


def test_e11_pack_step_fails_without_calibration(data_dir, snapshot, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", snapshot)
    run.write_status({"source": "fixture", "steps": {}})
    run.step_build_library()  # library files only: calibration_gate has not run
    assert not (config.ASSETS_DIR / "calibration.json").exists()
    with pytest.raises(run.StepFailed, match="fetch_assets"):
        run.step_pack()
    assert not list((data_dir / "dist").glob("*.tar.gz"))


# --------------------------------------------------------------------------- E12


def test_e12_rebuild_with_unchanged_inputs_is_byte_identical(data_dir, snapshot, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", snapshot)
    run.write_status({"source": "fixture", "steps": {}})
    first = run.step_build_library()["files"]
    second = run.step_build_library()["files"]
    assert first == second
    assert set(first) == {"library.npz", "factor_history.npz", "library.json"}


def test_e12_onnx_embedder_is_deterministic_on_cpu():
    from research import embedder

    if not (embedder.DEFAULT_MODEL_DIR / "model.onnx").is_file():
        pytest.skip("no local BGE ONNX model (CI): determinism of the stub embedder is covered above")
    model = embedder.OnnxEmbedder()
    texts = ["Fed raises rates by 75 basis points", "Strait of Hormuz closed to tankers"]
    assert model.encode(texts).tobytes() == embedder.OnnxEmbedder().encode(texts).tobytes()


def test_e12_archive_bytes_may_differ_but_members_do_not(tmp_path):
    """tar.gz stores mtimes, so publish decisions compare member hashes, not archive hashes."""
    import tarfile

    src = tmp_path / "src"
    src.mkdir()
    for name in fetch_assets.MEMBERS:
        (src / name).write_bytes(name.encode() * 100)
    members = []
    for archive in ("a.tar.gz", "b.tar.gz"):
        fetch_assets.pack(src, tmp_path / archive)
        with tarfile.open(tmp_path / archive) as tar:
            members.append({m.name: hashlib.sha256(tar.extractfile(m).read()).hexdigest() for m in tar.getmembers()})
    assert members[0] == members[1]
    assert set(members[0]) == set(fetch_assets.MEMBERS)


# --------------------------------------------------------------------------- calibration gate


def test_calibration_gate_refuses_a_library_with_other_holdout_events(data_dir, snapshot, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", snapshot)
    run.write_status({"source": "fixture", "steps": {}})
    run.step_build_library()
    meta = json.loads((config.ASSETS_DIR / "library.json").read_text())
    meta["events"] = [e for e in meta["events"] if e["split"] != "holdout" or e["id"] != meta["events"][-1]["id"]]
    (config.ASSETS_DIR / "library.json").write_text(json.dumps(meta))
    with pytest.raises(run.StepFailed, match="calibration does not apply"):
        run.step_calibration_gate()


def test_calibration_gate_passes_on_the_committed_events(data_dir, snapshot, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", snapshot)
    run.write_status({"source": "fixture", "steps": {}})
    run.step_build_library()
    detail = run.step_calibration_gate()
    assert detail["events_loaded"] >= 140
    assert _sha(config.ASSETS_DIR / "calibration.json") == _sha(config.CALIBRATION)


# --------------------------------------------------------------------------- E13 (unit)


def test_e13_first_failure_stops_every_later_step(data_dir, monkeypatch):
    ran = []
    for name in run.STEPS[1:]:
        def fake(name=name):
            ran.append(name)
            if name == "dbt_build":
                raise run.StepFailed("dbt test unique_dim_events_event_id failed")
            return {}
        monkeypatch.setattr(run, f"step_{name}", fake)
    monkeypatch.setattr(run, "step_acquire", lambda source, end: ran.append("acquire") or {})

    assert run.run_all("fixture") is False
    assert ran == list(run.STEPS[: run.STEPS.index("dbt_build") + 1])
    status = run.read_status()
    assert status["steps"]["dbt_build"]["ok"] is False
    assert not {"build_library", "pack", "compare"} & set(status["steps"])


def test_e13_a_new_run_clears_the_previous_runs_results(data_dir, monkeypatch):
    run.write_status({"source": "live", "steps": {n: {"ok": True} for n in run.STEPS}})
    monkeypatch.setattr(run, "step_acquire", lambda source, end: (_ for _ in ()).throw(run.StepFailed("network")))
    assert run.run_all("live") is False
    assert set(run.read_status()["steps"]) == {"acquire"}


def test_guard_refuses_writing_into_served_directories():
    for path in ("scenario/assets/library.npz", "scenario/eval/calibration.json", "research/data/x", "scenario/raw"):
        with pytest.raises(config.PipelineError, match="refusing to write"):
            config.guard_output(config.ROOT / path)
    assert data.MANIFEST_NAME == "manifest.json"


# --------------------------------------------------------------------------- run report


def test_run_report_is_built_from_the_runs_own_records():
    from pipelines import report

    status = {"source": "live", "started_at": "2026-11-26T00:00:00+00:00",
              "steps": {name: {"ok": True, "seconds": 1.0, "detail": {}} for name in run.STEPS}}
    status["steps"]["parity"]["detail"] = {"values_compared": 1036867, "mismatches": []}
    text = report.render(status, {"series": {"SPY": {"rows": 7040, "first": "1998-12-01", "last": "2026-11-25"}}}, None)
    assert "all 11 steps passed" in text and "1,036,867 values compared, 0 mismatches" in text
    assert "| SPY | 7040 | 1998-12-01 | 2026-11-25 |" in text
    status["steps"]["dbt_build"] = {"ok": False, "error": "StepFailed: dbt build exited 1"}
    del status["steps"]["pack"]
    failed = report.render(status, None, None)
    assert "**Result: FAILED.**" in failed and "| pack | not run |" in failed
