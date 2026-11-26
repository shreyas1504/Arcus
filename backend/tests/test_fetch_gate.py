"""Yahoo fetch subprocesses run one at a time (memory on the 512 MB Render instance)."""

from __future__ import annotations

import subprocess
import threading
import time

from backend.data import fetcher


def test_fetch_subprocesses_never_overlap(monkeypatch):
    running, peak = 0, 0
    lock = threading.Lock()

    def fake_run(*args, **kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return subprocess.CompletedProcess(args, 0, stdout="{}", stderr="")

    monkeypatch.setattr(fetcher.subprocess, "run", fake_run)
    threads = [threading.Thread(target=fetcher._run_fetch_subprocess, args=(["x"],)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 1


def test_every_download_goes_through_the_gate():
    source = open(fetcher.__file__).read()
    assert source.count("subprocess.run(") == 1  # only inside _run_fetch_subprocess
    assert source.count("_run_fetch_subprocess(") >= 5  # the helper + its 4 callers
