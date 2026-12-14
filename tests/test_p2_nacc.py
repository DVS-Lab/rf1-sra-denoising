"""Synthetic tests of the two P2 comparisons and the aggregate-only Git path."""
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

import common
import nacc_release as release

sys.path.append(str(Path(__file__).resolve().parents[1] / "docs"))
import p2_nacc as analysis
import p01_group as group


def sample(n=110):
    rng = np.random.default_rng(701)
    visits = []
    for i in range(n):
        age = 20 + i % 40
        sides = rng.normal(size=(2, 3))
        sides[:, 0] += 2
        sides[:, 1] += 6
        sides[:, 2] += 2 - (age - 20) * .3
        visits.append((f"private-person-{i}", "ses-01", True, age, sides, 1.))
    subject, _, _, age, sides, _ = visits[0]
    visits.extend([(subject, "ses-02", False, age + 5, sides * 2, .8),
                   (subject, "ses-03", False, None, sides + [1, 2, 3], .8)])
    return visits


def test_signed_change_and_age():
    visits = sample(12)
    for ref in (0, 1):
        effect, age = analysis.estimate(visits, len(visits) + 1, ref, 19)
        delta = [float((v[4][:, 2] - v[4][:, ref]).mean()) for v in visits]
        d = np.array([np.mean([delta[0], *delta[-2:]]), *delta[1:12]])
        assert (effect["eligible"], effect["visits"], effect["n"]) == (15, 14, 12)
        assert effect["change"] == pytest.approx(d.mean())
        assert effect["dz"] == pytest.approx(d.mean() / d.std(ddof=1))
        for key in ("full_change", "l2_change"):
            assert effect[key] == pytest.approx(np.mean(delta[:12]))
        # Only age-bearing visits contribute to BOTH sides of the regression.
        assert (age["missing_age_visits"], age["n"], age["visits"]) == (1, 12, 13)
        y = np.array([(delta[0] + delta[12]) / 2, *delta[1:12]])
        x = np.array([22.5, *range(21, 32)]) / 10
        X = np.column_stack((np.ones(len(x)), x))
        pinv = np.linalg.pinv(X)
        beta = pinv @ y
        residuals = (y - X @ beta) / (1 - np.diag(X @ pinv))
        se = np.linalg.norm(pinv[1] * residuals)
        assert age["slope"] == pytest.approx(beta[1])
        assert age["hc3_se"] == pytest.approx(se)
        assert age["baseline_slope"] == age["l2_slope"]


def test_shared_atlas_and_coverage():
    rois = np.array([[True] * 5 + [False] * 10, [False] * 5 + [True] * 10])
    values = np.array([[2.] * 5 + [7.] * 10, [3.] * 5 + [6.] * 10, [9.] * 5 + [5.] * 10])
    seen = []

    def reader(item):
        seen.append(item[1])
        mask = np.ones(15, dtype=bool)
        mask[:int(item[1][-1])] = False
        return values, mask

    triple = {common.PIPES[0]: dict(members=["run"])}
    items = [("person", f"ses-0{i}", True, triple) for i in (1, 2)]
    rows = {"run": dict(session="ses-01", baseline_age=25)}
    kept = analysis.extract(items, reader, 2, rows, rois)
    assert len(kept) == 1 and len(seen) == 2
    assert kept[0][3] == 25 and kept[0][5] == .8
    np.testing.assert_equal(kept[0][4], [[2, 3, 9], [7, 6, 5]])


def test_holm_families():
    data = {k: dict(p=p) for k, p in zip(release.KEYS, [.01, .001, .2, .1, .02, .002])}
    release.adjust(data)
    assert [v["holm3"] for v in data.values()] == pytest.approx([.02, .003, .2, .1, .04, .006])
    assert [v["holm6"] for v in data.values()] == pytest.approx([.04, .006, .2, .2, .06, .01])


@pytest.fixture(scope="module")
def estimates():
    visits = sample()
    e, a = {}, {}
    for ref, pair in enumerate(release.PAIRS):
        effect, age = analysis.estimate(visits, len(visits), ref, 19)
        for task in group.TASKS:
            e[task, pair], a[task, pair] = effect.copy(), age.copy()
    return e, a


def test_release_is_closed(estimates):
    effects, age = estimates
    files = release.render(effects, age)
    release.validate_files(files)
    assert set(files) == release.PATHS
    assert "private-person" not in str(files) and "ses-0" not in str(files)
    for path in files:
        with pytest.raises(ValueError):
            release.validate_files({**files, path: files[path] + "extra private notes\n"})
    with pytest.raises(ValueError):
        release.validate_files({**files, "private.log": "private"})
    for update in (dict(subject="example"), dict(change=float("nan")), dict(n=2), dict(p=1.1)):
        bad = dict(effects)
        k = release.KEYS[0]
        bad[k] = dict(bad[k], **update)
        with pytest.raises(ValueError):
            release.render(bad, age)


def test_git_isolated_idempotent_and_no_overwrite(tmp_path, estimates, monkeypatch):
    root = tmp_path / "local"
    remote = tmp_path / "remote"
    (root / "work").mkdir(parents=True)

    def git(*cmd):
        return subprocess.check_output(["git", "-C", str(root), *cmd], text=True).strip()

    git("init", "--quiet", "-b", "main")
    git("config", "user.name", "Synthetic Test")
    git("config", "user.email", "test@example.org")
    git("init", "--quiet", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("commit", "--quiet", "--allow-empty", "-m", "test")
    git("push", "-q", "origin", "main")
    revision = git("rev-parse", "HEAD")
    (root / "keep-local").write_text("private")
    git("add", "keep-local")
    files = release.render(*estimates)
    with pytest.raises(ValueError, match="destination"):
        release.publish(root, files, revision)

    def local_only(path):
        assert path == root and git("remote", "get-url", "--push", "origin") == str(remote)
    monkeypatch.setattr(release, "check_destination", local_only)
    new = release.publish(root, files, revision)
    assert new == git("rev-parse", "origin/main") != revision
    assert set(git("diff", "--name-only", revision, new).splitlines()) == release.PATHS
    assert git("rev-parse", "HEAD") == revision and git("diff", "--cached", "--name-only") == "keep-local"
    assert release.publish(root, files, revision) == new
    effects, age = estimates
    changed = {key: dict(v, p=.005) for key, v in age.items()}
    with pytest.raises(ValueError, match="overwrite"):
        release.publish(root, release.render(effects, changed), revision)
    assert git("rev-parse", "origin/main") == new
