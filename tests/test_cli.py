"""
Tests for the GridMerge command-line interface (gridmerge.cli).
"""

import os
import sys
import tempfile
import numpy as np
import pytest

from gridmerge import Grid
from gridmerge.cli import main


@pytest.fixture
def sample_grid_files():
    """Create temporary sample grids in mixed formats for CLI tests."""
    with tempfile.TemporaryDirectory() as tmpdir:
        g1 = Grid(np.full((10, 10), 100.0, dtype=np.float32), xmin=0, ymin=0, cellsize=10,
                  metadata={'crs': 'EPSG:32755', 'projection': 'MGA55', 'datum': 'GDA94'})
        g2 = Grid(np.full((10, 10), 120.0, dtype=np.float32), xmin=50, ymin=0, cellsize=10,
                  metadata={'crs': 'EPSG:32755', 'projection': 'MGA55', 'datum': 'GDA94'})
        g3 = Grid(np.full((10, 10), 140.0, dtype=np.float32), xmin=100, ymin=0, cellsize=10,
                  metadata={'crs': 'EPSG:32755', 'projection': 'MGA55', 'datum': 'GDA94'})

        f1 = os.path.join(tmpdir, "grid1.ers")
        f2 = os.path.join(tmpdir, "grid2.asc")
        f3 = os.path.join(tmpdir, "grid3.ers")
        g1.write(f1)
        g2.write(f2)
        g3.write(f3)

        yield tmpdir, f1, f2, f3


def _run_cli(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["gridmerge"] + argv)
    return main()


def test_cli_no_command_returns_nonzero(monkeypatch, capsys):
    rc = _run_cli(monkeypatch, [])
    assert rc == 1
    out = capsys.readouterr().out
    assert "GridMerge" in out


def test_cli_info_valid_and_displays_crs(monkeypatch, sample_grid_files, capsys):
    _, f1, f2, _ = sample_grid_files
    rc = _run_cli(monkeypatch, ["info", f1, f2])
    assert rc == 0
    out = capsys.readouterr().out
    assert "CRS: EPSG:32755" in out
    assert "Format: ERS" in out
    assert "Format: ASCII" in out


def test_cli_info_missing_file_returns_nonzero(monkeypatch, tmp_path):
    missing = str(tmp_path / "does_not_exist.ers")
    rc = _run_cli(monkeypatch, ["info", missing])
    assert rc == 1


def test_cli_merge_auto_chain(monkeypatch, sample_grid_files):
    tmpdir, f1, f2, f3 = sample_grid_files
    out_path = os.path.join(tmpdir, "merged_auto.asc")
    rc = _run_cli(monkeypatch, [
        "merge", f1, f2, f3, "-o", out_path, "--auto",
        "--feather-distance", "3", "--leveling-method", "chain"
    ])
    assert rc == 0
    assert os.path.exists(out_path)
    merged = Grid.read(out_path)
    # Chain leveling brings all three grids (100, 120, 140) to ~100
    assert np.allclose(merged.get_valid_data(), 100.0, atol=0.5)


def test_cli_merge_manual_global_with_priorities(monkeypatch, sample_grid_files):
    tmpdir, f1, f2, f3 = sample_grid_files
    out_path = os.path.join(tmpdir, "merged_global.ers")
    rc = _run_cli(monkeypatch, [
        "merge", f1, f2, f3, "-o", out_path,
        "--dc-shift", "--polynomial", "--polynomial-degree", "1",
        "--leveling-method", "global",
        "--priorities", "10", "50", "100",
        "--overlap-priority", "priority",
        "--robust",
    ])
    assert rc == 0
    merged = Grid.read(out_path)
    # Highest priority grid (f3 = 140) becomes reference
    assert np.allclose(merged.get_valid_data(), 140.0, atol=0.5)


def test_cli_level_command(monkeypatch, sample_grid_files):
    tmpdir, f1, f2, _ = sample_grid_files
    out_path = os.path.join(tmpdir, "leveled.asc")
    rc = _run_cli(monkeypatch, [
        "level", f1, f2, "-o", out_path,
        "--dc-shift", "--polynomial", "--polynomial-degree", "1", "--robust"
    ])
    assert rc == 0
    leveled = Grid.read(out_path)
    assert np.allclose(leveled.get_valid_data(), 100.0, atol=0.5)


def test_cli_merge_missing_input_returns_nonzero(monkeypatch, tmp_path):
    out_path = str(tmp_path / "out.asc")
    rc = _run_cli(monkeypatch, ["merge", str(tmp_path / "missing.asc"), "-o", out_path, "--auto"])
    assert rc == 1
