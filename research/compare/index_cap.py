"""The conditional INDEX diagnostic is separate from the main frozen trials."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from . import run
from .audit import data
from .cases import BASE, digest, long_case, select_lme
from .meter import RUN, Meter, load, packet, save
from .metrics import calls, index_limit_count
from .replay import Playback, rebuild_and_check


def normalized_request(payload):
    if payload.get("max_tokens") != 8192:
        raise ValueError("Expected the separate 8192 ceiling")
    return digest(packet(dict(payload, max_tokens=3400)))


class Writer(Meter):
    def call(self, messages, limit=1200):
        if limit != 3400 or not self.key.endswith("-organize"):
            raise ValueError("Only INDEX generation can use the diagnostic ceiling")
        return super().call(messages, 8192)

    def send(self, key, payload, fingerprint, checkpoint):
        original = load(BASE / "main" / "private" / (key + ".json"))["receipt"]
        if normalized_request(payload) != original["request"]:
            raise RuntimeError("INDEX request differs beyond its ceiling")
        return super().send(key, payload, fingerprint, checkpoint)


class ReplayLimit(Playback):
    def call(self, messages, limit=1200):
        return super().call(messages, 8192 if self.stage == "write" else limit)


def main():
    if RUN.name != "index-cap":
        raise ValueError("Set SIX_RUN=index-cap for this diagnostic")
    primary = data(BASE / "main")
    if index_limit_count(primary) < 10:
        print("Diagnostic was not triggered")
        return
    commit = run.preflight()
    projects = {f"l{i:02d}": long_case(r) for i, r in enumerate(select_lme(), 1)}
    # run.stage looks up run.Meter. The independent answer module keeps its usual 1200 limit.
    with patch.object(run, "Meter", Writer), ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [
            pool.submit(run.run_block, project, 1, "index", docs, questions, commit)
            for project, (docs, questions) in projects.items()
        ]
        for job in jobs:
            job.result()
    records = {r["key"]: r for r in data()}
    for project, group in projects.items():
        with patch("research.compare.replay.Playback", ReplayLimit):
            check = rebuild_and_check(project, "index", records, [group])
        assert not any(
            check[k] for k in ("write_mismatch", "solve_mismatch", "different_tools", "changed_grade")
        )
        (receipt,) = calls(records[f"{project}-index-b1"])
        check["original_request"] = load(BASE / "main" / "private" / (receipt["key"] + ".json"))["receipt"][
            "request"
        ]
        save(RUN / "replay" / (project + ".json"), check)


if __name__ == "__main__":
    main()
