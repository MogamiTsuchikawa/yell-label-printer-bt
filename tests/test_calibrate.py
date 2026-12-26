import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import calibrate as cal  # noqa: E402


def test_chart_contains_every_value():
    for seed in (1, 2):
        assert sorted(cal.order(seed)[:256]) == list(range(256))
        assert cal.chart(seed).shape == (270, 12)


def test_sample_photos_reproduce_the_table():
    """Slow (about a minute): solves the table from the photos in calibration/."""
    d = ROOT / "calibration"
    table, agree = cal.solve([
        cal.Photo(d / "chart1.png", [(90, 41), (770, 23), (800, 261), (72, 267)], 1),
        cal.Photo(d / "chart2.png", [(95, 36), (687, 45), (687, 242), (78, 227)], 2)])
    assert agree > .98
    assert np.argsort(table).astype(np.uint8).tobytes() == cal.ENCODE
