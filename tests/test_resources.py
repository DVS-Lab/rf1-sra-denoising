"""Synthetic resource budgets. No dependence on a large host or Linux APIs."""
from collections import namedtuple
import json
from types import SimpleNamespace

import pytest

from common import GIB
import resources as rs


def budget(jobs="auto", reserve_cpu=2, reserve_gib=8, smoothing=12, l2=6):
    return rs.Budget({"scratch": ".", "output": "."}, jobs, reserve_cpu,
                     reserve_gib, smoothing, l2)


def snapshot(**overrides):
    return dict(usable_cpus=96, cpuset_cpus=96, cpu_percent=0., iowait_percent=0.,
                io_stall_percent=0., memory_stall_percent=0., busiest_disk_percent=0.,
                swap_bytes_per_second=0., disk={"scratch": {"free": 200 * GIB},
                                                "output": {"free": 500 * GIB}},
                available_bytes=196 * GIB) | overrides


def test_cpu_memory_shared_and_pilot():
    b = budget()
    s = snapshot()
    assert b.capacity(s, [], True, None) == dict(smoothing=8, l1=8, l2=6)
    assert b.capacity(s, [("smoothing", 0)] * 8, True, None) == dict.fromkeys(rs.STAGES, 0)
    # 188 GiB after reserves. Initially charge 3 GiB/L1, then 1.5 GiB floor.
    assert b.capacity(s, [], False, None)["l1"] == 62
    b.observe("l1", GIB)
    assert b.capacity(s, [], False, None)["l1"] == 85
    assert b.capacity(s, [("l2", 0)] * 6, False, None) == dict(smoothing=12, l1=79, l2=0)
    b.observe("l1", 4 * GIB)
    b.observe("l1", GIB)
    assert b.capacity(s, [], False, None)["l1"] == 37
    b.observe("smoothing", 1)
    assert b.estimates()["smoothing"] == 3 * GIB


def test_admission_reserves_recent_starts_and_respects_live_cap():
    b = budget(jobs=10, smoothing=2)
    s = snapshot(available_bytes=14 * GIB)
    assert b.capacity(s, [], False, None)["l1"] == 2
    # Both new jobs and already active jobs have future allocations to reserve.
    active = [("smoothing", 0), ("l1", 2 * GIB)]
    assert b.capacity(s, active, False, None) == dict(smoothing=0, l1=0, l2=1)
    s = snapshot()
    assert b.capacity(s, active, False, None) == dict(smoothing=1, l1=8, l2=6)
    assert b.capacity(s, active, False, 3) == dict.fromkeys(rs.STAGES, 1)
    assert b.capacity(s, active, False, 1) == dict.fromkeys(rs.STAGES, 0)


@pytest.mark.parametrize("restriction", [
    {"memory_stall_percent": 6}, {"iowait_percent": 35}, {"io_stall_percent": 20},
    {"swap_bytes_per_second": 2**20}, {"available_bytes": 9 * GIB},
    {"disk": {"scratch": {"free": 500}}}, {"cpu_percent": 100.},
])
def test_pressure_defers_launch(restriction):
    assert not any(budget().capacity(snapshot(**restriction), [], False, None).values())


def test_pressure_does_not_subtract_active_workers_twice():
    b = budget()
    active = [("l1", GIB)] * 12
    s = snapshot(cpu_percent=75.)
    assert b.capacity(s, active, False, None)["l1"] == 22
    assert b.capacity(s, active + [("l1", 0)], False, None)["l1"] == 21
    assert b.capacity(snapshot(busiest_disk_percent=97.), [], False, None)["l1"] == 47


@pytest.mark.parametrize("kwargs", [{"jobs": 0}, {"jobs": "bad"}, {"reserve_cpu": -1},
                                     {"reserve_gib": float("nan")}, {"smoothing": -1}, {"l2": 0}])
def test_invalid_limit(kwargs):
    with pytest.raises(ValueError):
        budget(**kwargs)


def test_nested_cgroup(tmp_path):
    parent = tmp_path / "parent"
    child = parent / "study"
    child.mkdir(parents=True)
    (parent / "cpu.max").write_text("350000 100000")
    (child / "cpu.max").write_text("max 100000")
    (child / "cpuset.cpus.effective").write_text("1,3-6")
    (parent / "memory.max").write_text(str(64 * GIB))
    (parent / "memory.current").write_text(str(58 * GIB))
    (parent / "memory.stat").write_text(f"inactive_file {3 * GIB}\n")
    (child / "memory.high").write_text(str(48 * GIB))
    (child / "memory.current").write_text(str(24 * GIB))
    limits = rs._cgroup("0::/parent/study\n", tmp_path)
    assert limits == dict(quota=3.5, cpus={1, 3, 4, 5, 6}, memory=48 * GIB, available=9 * GIB)


def test_v1_cgroup(tmp_path):
    cpu = tmp_path / "cpu/job"
    cpu.mkdir(parents=True)
    (cpu / "cpu.cfs_quota_us").write_text("200000")
    (cpu / "cpu.cfs_period_us").write_text("100000")
    memory = tmp_path / "memory/job"
    memory.mkdir(parents=True)
    (memory / "memory.limit_in_bytes").write_text(str(32 * GIB))
    (memory / "memory.usage_in_bytes").write_text(str(12 * GIB))
    limits = rs._cgroup("1:cpu,cpuacct:/job\n2:memory:/job", tmp_path)
    assert limits == dict(quota=2., cpus=None, memory=32 * GIB, available=20 * GIB)


def test_counters_and_snapshot(monkeypatch):
    cpu = namedtuple("CPU", "user idle iowait")
    values = iter([
        dict(time=0., cpu=[cpu(1, 1, 0)] * 8, swap=SimpleNamespace(sin=0, sout=0),
             disks={"test": SimpleNamespace(busy_time=100)}),
        dict(time=2., cpu=[cpu(2, 1.5, .5)] * 8, swap=SimpleNamespace(sin=1024, sout=0, used=2**20),
             disks={"test": SimpleNamespace(busy_time=1700)}),
    ])
    monkeypatch.setattr(rs, "_counters", lambda: next(values))
    monkeypatch.setattr(rs, "_cgroup", lambda: dict(quota=4.2, cpus=set(range(6)),
                                                    memory=48 * GIB, available=24 * GIB))
    monkeypatch.setattr(rs.psutil, "virtual_memory", lambda: SimpleNamespace(total=64 * GIB, available=32 * GIB))
    monkeypatch.setattr(rs.os, "sched_getaffinity", lambda _: set(range(1, 8)), raising=False)
    s = budget().snapshot()
    json.dumps(s, allow_nan=False)
    assert s["cpu_percent"] == 50 and s["iowait_percent"] == 25
    assert s["busiest_disk_percent"] == 80 and s["swap_bytes_per_second"] == 512
    assert s["usable_cpus"] == 4 and s["cpuset_cpus"] == 5
    assert s["total_bytes"] == 48 * GIB and s["available_bytes"] == 24 * GIB


def test_complete_process_tree_and_private_names(monkeypatch):
    from contextlib import nullcontext

    class Fake:
        def __init__(self, name, count):
            self.label, self.count = name, count

        def name(self):
            return self.label

        def oneshot(self):
            return nullcontext()

        def num_threads(self):
            return self.count

        def memory_info(self):
            return SimpleNamespace(rss=2 * GIB)

    proc = Fake("private-name", 1)
    monkeypatch.setattr(rs.psutil, "Process", lambda _: proc)
    monkeypatch.setattr(rs, "_tree", lambda p: [p, Fake("film_gls", 1), Fake("film_gls", 3)])
    assert rs.sample(100) == dict(rss=6 * GIB, processes=3, threads={"other": 1, "film_gls": 3})


def test_shared_scratch_reservation_and_recovery():
    b = budget()
    b.scratch_per_worker = 3 * GIB
    s = snapshot()
    s["disk"]["scratch"]["free"] = 10 * GIB  # three peaks and the 1 GiB reserve
    assert b.capacity(s, [], False, None) == dict.fromkeys(rs.STAGES, 3)
    active = [("smoothing", 0), ("l1", 0)]
    assert b.capacity(s, active, False, None) == dict.fromkeys(rs.STAGES, 1)
    s["disk"]["scratch"]["free"] -= 1
    assert not any(b.capacity(s, active, False, None).values())
    s["disk"]["scratch"]["free"] = 31 * GIB
    assert b.capacity(s, active, False, None)["l1"] == 8


def test_overlap_accounts_for_live_parent_and_releases_its_slots(tmp_path):
    b = budget(jobs=12, l2=4)
    b.parent_progress = tmp_path / "progress.json"
    b.parent_progress.write_text(json.dumps(dict(active={"l1": 3, "l2": 1},
        rss_budget={"l1": 2 * GIB, "l2": GIB})))
    assert b.capacity(snapshot(**b.parent_usage()), [], False, None) == dict(smoothing=8, l1=8, l2=3)
    assert b.capacity(snapshot(**b.parent_usage(), available_bytes=21 * GIB), [], False, None)["l1"] == 2
    b.parent_progress.write_text(json.dumps(dict(active={})))
    assert b.capacity(snapshot(**b.parent_usage()), [], False, None)["l1"] == 12
