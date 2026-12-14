"""Check the public tables against each other and the reviewed release."""
import csv
from decimal import Decimal
from itertools import product
from pathlib import Path

import pytest

import common
import records


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports/randomise"


def read_table(name):
    with (REPORT / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def test_reviewed_randomise_files_only():
    for filename in ("README.md", "clusters.tsv", "comparisons.tsv"):
        path = REPORT / filename
        rel = str(path.relative_to(ROOT))
        data = path.read_bytes().decode("utf-8")
        records.inspect_file(rel, data)
        with pytest.raises(ValueError, match="Unexpected group report"):
            records.inspect_file(rel, data + "\n")
    with pytest.raises(ValueError):
        records.inspect_file("reports/randomise/participants.tsv", "unapproved")


def test_corrected_counts_and_overlap():
    expected = set(product(common.MEASURES, ("P1-P0", "P2-P0", "P2-P1")))
    summary = read_table("comparisons.tsv")
    peaks = read_table("clusters.tsv")
    assert len(summary) == len(expected) and len(peaks) == 43
    passed = 0
    touched = 0
    tests = 0
    for row in summary:
        key = row["measure"], row["contrast"]
        expected.remove(key)
        clusters = [r for r in peaks if (r["measure"], r["contrast"]) == key]
        overlap = []
        count = 0
        for peak in clusters:
            p = Decimal(peak["p_pair"])
            nine = Decimal(peak["p_nine"])
            assert Decimal(".0001") <= p <= Decimal(".05") and nine == p * 9
            survives = nine <= Decimal(".05")
            assert int(peak["survives_nine"]) == survives
            count += survives
            assert float(peak["peak_t"]) <= -3.1
            left, right = int(peak["nacc_left"]), int(peak["nacc_right"])
            assert 0 <= left <= int(row["nacc_left_searched"])
            assert 0 <= right <= int(row["nacc_right_searched"])
            assert left + right <= int(peak["voxels"]) <= int(row["mask_voxels"])
            if left + right:
                overlap.append(p)
        assert len(clusters) == int(row["clusters_pair05"])
        assert max(int(r["voxels"]) for r in clusters) == int(row["largest"])
        for name in ("p_pair", "p_nine"):
            assert min(Decimal(r[name]) for r in clusters) == Decimal(row["min_" + name])
        assert (str(min(overlap)) if overlap else "NA") == row["min_p_pair_with_nacc"]
        nacc = sum(p * 9 <= Decimal(".05") for p in overlap)
        assert nacc == int(row["clusters_nine05_with_nacc"])
        assert count == int(row["clusters_nine05"])
        passed += count
        tests += count > 0
        touched += nacc
    assert not expected
    assert (passed, tests, touched) == (12, 8, 6)
