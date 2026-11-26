"""Every edge-case ID in pipelines/README.md has at least one automated test named for it."""

from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent
README = TESTS.parent / "README.md"
# Phase 2 (Research: E18-E20) is listed in the README but not built yet.
PHASE_1 = [f"E{i}" for i in range(1, 18)]


def _tested_ids() -> set[str]:
    ids = set()
    for path in TESTS.glob("test_*.py"):
        for match in re.finditer(r"^def test_((?:e\d{2}_)+)", path.read_text(), re.M):
            ids |= {f"E{int(n)}" for n in re.findall(r"e(\d{2})_", match.group(1))}
    return ids


def test_every_phase_1_edge_case_has_a_test():
    missing = [eid for eid in PHASE_1 if eid not in _tested_ids()]
    assert missing == [], f"edge cases without a test_eNN_ test: {missing}"


def test_readme_lists_every_edge_case():
    text = README.read_text()
    for eid in PHASE_1 + ["E18", "E19", "E20"]:
        assert re.search(rf"\|\s*{eid}\s*\|", text), eid
