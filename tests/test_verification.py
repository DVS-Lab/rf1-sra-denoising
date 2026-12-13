"""File-version hints may save reads, never a changed product or a new acquisition."""
import os
import time

import pytest

import common
import jobs
import preflight


@pytest.fixture
def stable(tmp_path, monkeypatch):
    path = tmp_path / "design.mat"
    path.write_text("original")
    # Stand in for a completed design older than a filesystem clock tick.
    later = time.time_ns() + 10**10
    monkeypatch.setattr(common.time, "time_ns", lambda: later)
    calls = []
    original = common.sha

    def count(p):
        calls.append(p)
        return original(p)

    monkeypatch.setattr(common, "sha", count)
    return path, calls


def test_reuse_only_stable_contents_and_bound_receipt(stable):
    path, calls = stable
    versions = {}
    products = common.freeze([path], versions=versions)
    assert versions and calls == [path]
    common.verify(products)
    assert calls == [path]
    # Simulate the handoff reader in a separate process.
    common._cached_sha.cache_clear()
    marker = dict(products=products, product_versions=versions)
    marker["seal"] = common.digest(marker)
    receipt = path.with_suffix(".json")
    common.write(receipt, marker)
    jobs.verify_products(jobs.unseal(receipt))
    assert calls == [path]
    # An earlier receipt has no hints. Compute the digest even for an identical file.
    jobs.verify_products({"products": products})
    assert calls == [path, path]
    common._cached_sha.cache_clear()
    with pytest.raises(ValueError, match="Changed"):
        common.verify({str(path): {"sha256": "a" * 64}}, versions=versions)
    assert len(calls) == 3


@pytest.mark.parametrize("change", ["replace", "edit", "remove"])
def test_same_size_change_with_original_mtime(stable, change):
    path, calls = stable
    versions = {}
    products = common.freeze([path], versions=versions)
    s = path.stat()
    if change == "remove":
        path.unlink()
        with pytest.raises(FileNotFoundError):
            common.verify(products, versions=versions)
        return
    if change == "replace":
        new = path.with_suffix(".tmp")
        new.write_text("modified")
        new.replace(path)
    else:
        time.sleep(.02)
        path.write_text("modified")
    os.utime(path, ns=(s.st_atime_ns, s.st_mtime_ns))
    assert path.stat().st_size == s.st_size
    with pytest.raises(ValueError, match="Changed"):
        common.verify(products, versions=versions)
    assert len(calls) == 2


def test_new_files_and_changes_during_hash_are_not_cached(stable, monkeypatch):
    path, calls = stable
    monkeypatch.setattr(common.time, "time_ns", lambda: path.stat().st_ctime_ns)
    versions = {}
    products = common.freeze([path], versions=versions)
    common.verify(products)
    assert len(calls) == 2 and not versions
    original = common.sha

    def replace(p):
        result = original(p)
        path.write_text("different size")
        return result

    monkeypatch.setattr(common, "sha", replace)
    with pytest.raises(ValueError, match="during hashing"):
        common.freeze([path])


def test_shared_snapshot_expires_at_the_next_pass(tmp_path, monkeypatch):
    idx = dict(root=tmp_path)
    rows = [dict(approved=True, bold="example_space-test.nii.gz", task="doors")]
    receipt = tmp_path / "runs/example/receipt.json"
    common.write(receipt, {"a": 1})
    plan = dict(rows=[], inventory_sha256=common.digest(rows), templates={}, spatial_evidence={},
                candidate_inventory=preflight.candidate_inventory(idx, rows))
    visits = []

    def index(roots):
        visits.append(roots)
        return idx

    monkeypatch.setattr(preflight.spatial, "index", index)
    monkeypatch.setattr(preflight, "scan", lambda *args: rows)
    observed = preflight.verify_inputs(plan, {}, rows, workers=2)
    preflight.verify_inputs(plan, {}, rows, workers=2, observed=observed)
    assert len(visits) == 1
    common.write(receipt, {"a": 2})
    with pytest.raises(ValueError, match="smoothing inventory changed"):
        preflight.verify_inputs(plan, {}, workers=2, observed=observed)
    assert len(visits) == 2
