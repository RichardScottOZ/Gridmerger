"""
Tests covering bug fixes, leveling upgrades, format robustness, and performance
improvements across Grid, GridAdjuster, and GridMerger.
"""

import os
import tempfile
import warnings
import numpy as np
import pytest

from gridmerge import Grid, GridAdjuster, GridMerger

try:
    import rasterio
    from rasterio.transform import Affine
    RASTERIO_AVAILABLE = True
except ImportError:
    RASTERIO_AVAILABLE = False

try:
    import xarray as xr
    import rioxarray  # noqa: F401
    RIOXARRAY_AVAILABLE = True
except ImportError:
    RIOXARRAY_AVAILABLE = False


class TestGridValidationAndNoData:
    def test_non_2d_data_raises(self):
        with pytest.raises(ValueError, match="2D array"):
            Grid(np.ones(10), xmin=0, ymin=0, cellsize=1)

    def test_non_positive_cellsize_raises(self):
        with pytest.raises(ValueError, match="positive"):
            Grid(np.ones((5, 5)), xmin=0, ymin=0, cellsize=0)
        with pytest.raises(ValueError, match="positive"):
            Grid(np.ones((5, 5)), xmin=0, ymin=0, cellsize=-10)

    def test_float32_nodata_precision_handled(self):
        # -9999.9 is not exact in float32; get_valid_mask must still recognize it
        data = np.array([[1.0, -9999.9], [2.0, 3.0]], dtype=np.float32)
        g = Grid(data, xmin=0, ymin=0, cellsize=1, nodata_value=-9999.9)
        mask = g.get_valid_mask()
        assert mask[0, 1] is np.bool_(False)
        assert len(g.get_valid_data()) == 3

    def test_nan_as_nodata_value(self):
        data = np.array([[1.0, np.nan], [2.0, 3.0]], dtype=np.float32)
        g = Grid(data, xmin=0, ymin=0, cellsize=1, nodata_value=np.nan)
        assert len(g.get_valid_data()) == 3


class TestSeamFeathering:
    def test_rectangular_grids_feather_smoothly_without_step_seams(self):
        """Full (no-nodata) overlapping grids must produce a smooth monotonic ramp."""
        g1 = Grid(np.full((10, 10), 100.0, dtype=np.float32), xmin=0, ymin=0, cellsize=1)
        g2 = Grid(np.full((10, 10), 200.0, dtype=np.float32), xmin=5, ymin=0, cellsize=1)

        merged = GridMerger.merge_two_grids(g1, g2, priority='blend', feather=True)

        # Unique areas exact
        assert np.allclose(merged.data[:, :5], 100.0)
        assert np.allclose(merged.data[:, 10:], 200.0)

        # Overlap (cols 5..9) must strictly increase from near 100 to near 200 on every row
        for row in [0, 5, 9]:
            ramp = merged.data[row, 5:10]
            assert np.all(np.diff(ramp) > 0), f"Row {row} not strictly increasing: {ramp}"
            assert ramp[0] < 130.0
            assert ramp[-1] > 170.0

    def test_feather_distance_in_cells_on_large_cellsize(self):
        """feather_distance is specified in cells even when cellsize is 100m."""
        g1 = Grid(np.full((10, 20), 100.0, dtype=np.float32), xmin=0, ymin=0, cellsize=100)
        g2 = Grid(np.full((10, 20), 200.0, dtype=np.float32), xmin=1000, ymin=0, cellsize=100)

        # 10-cell overlap; feather_distance=2 cells should reach ~50/50 in center
        # while cells at distance 1 from seam are strongly weighted to the continuous grid
        m_narrow = GridMerger.merge_two_grids(g1, g2, priority='blend', feather=True, feather_distance=2)
        m_wide = GridMerger.merge_two_grids(g1, g2, priority='blend', feather=True, feather_distance=10)

        # At col 12 (dist from seam2=3 >= 2, dist from seam1=8 >= 2):
        # narrow feathering (2 cells) clips both weights to 1.0 -> 150.0,
        # wide feathering (10 cells) still weights grid1 higher (< 140.0)
        assert np.isclose(m_narrow.data[5, 12], 150.0, atol=1e-3)
        assert m_wide.data[5, 12] < 140.0


class TestSubPixelOverlap:
    def test_half_cell_offset_overlap_has_matching_shapes(self):
        a = Grid(np.full((10, 10), 100.0, dtype=np.float32), xmin=0.0, ymin=0.0, cellsize=1.0)
        b = Grid(np.full((10, 5), 115.0, dtype=np.float32), xmin=4.5, ymin=0.0, cellsize=1.0)

        r1, c1, r2, c2 = a.get_overlap(b)
        assert a.data[r1, c1].shape == b.data[r2, c2].shape

        dc = GridAdjuster.calculate_dc_shift(a, b)
        assert dc is not None
        assert np.isclose(dc, -15.0)


class TestFormatRobustness:
    def test_ers_metadata_and_path_with_ers_in_dirname(self):
        data = np.arange(20, dtype=np.float32).reshape(4, 5)
        g = Grid(
            data, xmin=500000.0, ymin=6500000.0, cellsize=50.0, nodata_value=-9999.0,
            metadata={'projection': 'MGA55', 'datum': 'GDA94', 'units': 'METERS', 'crs': 'EPSG:32755'}
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            nested = os.path.join(tmpdir, "project.ers.data")
            os.makedirs(nested)
            filepath = os.path.join(nested, "survey.ers")
            g.write_ers(filepath)
            assert os.path.exists(os.path.join(nested, "survey"))

            g2 = Grid.read_ers(filepath)
            assert np.allclose(g2.data, g.data)
            assert g2.metadata['projection'] == 'MGA55'
            assert g2.metadata['datum'] == 'GDA94'
            assert g2.metadata['units'] == 'METERS'
            assert g2.metadata['crs'] == 'EPSG:32755'
            assert np.isclose(g2.xmin, 500000.0)
            assert np.isclose(g2.ymin, 6500000.0)

            hdr = Grid.read_header(filepath)
            assert hdr['shape'] == (4, 5)
            assert hdr['crs'] == 'EPSG:32755'
            assert np.isclose(hdr['cellsize'], 50.0)

    def test_ers_msbfirst_and_nonzero_reg_cell_y(self):
        data = np.array([[1.0, 2.0], [3.0, 4.0]], dtype='>f4')
        with tempfile.TemporaryDirectory() as tmpdir:
            data_path = os.path.join(tmpdir, "bigendian")
            ers_path = data_path + ".ers"
            data.tofile(data_path)
            with open(ers_path, "w") as f:
                f.write(
                    'DatasetHeader Begin\n'
                    '  ByteOrder = MSBFirst\n'
                    '  RasterInfo Begin\n'
                    '    CellType = IEEE4ByteReal\n'
                    '    NullCellValue = -99999.0\n'
                    '    CellInfo Begin\n'
                    '      Xdimension = 10.0\n'
                    '      Ydimension = 10.0\n'
                    '    CellInfo End\n'
                    '    NrOfLines = 2\n'
                    '    NrOfCellsPerLine = 2\n'
                    '    RegistrationCell Begin\n'
                    '      X = 1.0\n'
                    '      Y = 1.0\n'
                    '    RegistrationCell End\n'
                    '    RegistrationCoord Begin\n'
                    '      Eastings = 110.0\n'
                    '      Northings = 190.0\n'
                    '    RegistrationCoord End\n'
                    '  RasterInfo End\n'
                    'DatasetHeader End\n'
                )
            g = Grid.read_ers(ers_path)
            assert np.allclose(g.data, [[1.0, 2.0], [3.0, 4.0]])
            # reg_x=1 at Eastings=110 -> xmin=100; reg_y=1 at Northings=190 -> ymax=200 -> ymin=180
            assert np.isclose(g.xmin, 100.0)
            assert np.isclose(g.ymax, 200.0)
            assert np.isclose(g.ymin, 180.0)

    def test_ascii_blank_lines_single_row_and_small_values(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fp = os.path.join(tmpdir, "blank_header.asc")
            with open(fp, "w") as f:
                f.write("ncols 3\n\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\nnodata_value -9999\n\n")
                f.write("1.23e-8 4.56e-8 7.89e-8\n")
            g = Grid.read_ascii(fp)
            assert g.shape == (1, 3)
            assert np.allclose(g.data, [[1.23e-8, 4.56e-8, 7.89e-8]], rtol=1e-5)

            out = os.path.join(tmpdir, "out.asc")
            g.write_ascii(out)
            g2 = Grid.read_ascii(out)
            assert np.allclose(g2.data, g.data, rtol=1e-5)

            hdr = Grid.read_header(out)
            assert hdr['shape'] == (1, 3)

    @pytest.mark.skipif(not RASTERIO_AVAILABLE, reason="rasterio not installed")
    def test_geotiff_round_trip_compression_and_south_up(self):
        data = np.arange(24, dtype=np.float32).reshape(4, 6)
        g = Grid(data, xmin=500000.0, ymin=6500000.0, cellsize=25.0,
                 nodata_value=-9999.0, metadata={'crs': 'EPSG:32755'})

        with tempfile.TemporaryDirectory() as tmpdir:
            tif = os.path.join(tmpdir, "test.tif")
            g.write_geotiff(tif, compress='deflate')
            g2 = Grid.read_geotiff(tif)
            assert np.allclose(g2.data, g.data)
            assert g2.metadata['crs'] == 'EPSG:32755'
            assert np.isclose(g2.xmin, g.xmin)
            assert np.isclose(g2.ymin, g.ymin)

            hdr = Grid.read_header(tif)
            assert hdr['shape'] == (4, 6)
            assert hdr['crs'] == 'EPSG:32755'

            # Write a south-up GeoTIFF and ensure read_geotiff flips it to north-up
            su_tif = os.path.join(tmpdir, "south_up.tif")
            transform = Affine.translation(0.0, 0.0) * Affine.scale(10.0, 10.0)
            with rasterio.open(
                su_tif, "w", driver="GTiff", height=4, width=6, count=1,
                dtype=np.float32, crs="EPSG:32755", transform=transform, nodata=-9999.0
            ) as dst:
                dst.write(data[::-1, :], 1)
            g_su = Grid.read_geotiff(su_tif)
            assert np.allclose(g_su.data, data)
            assert np.isclose(g_su.ymin, 0.0)
            assert np.isclose(g_su.ymax, 40.0)

    @pytest.mark.skipif(not RASTERIO_AVAILABLE, reason="rasterio not installed")
    def test_ers_readable_by_gdal_rasterio(self):
        data = np.arange(16, dtype=np.float32).reshape(4, 4)
        g = Grid(data, xmin=500000.0, ymin=6500000.0, cellsize=100.0)
        with tempfile.TemporaryDirectory() as tmpdir:
            ers = os.path.join(tmpdir, "gdal_check.ers")
            g.write_ers(ers)
            with rasterio.open(ers) as src:
                assert (src.height, src.width) == (4, 4)
                assert np.allclose(src.read(1), data)


class TestMultiGridLevelingAndPriorities:
    def test_chain_and_global_leveling_3x3_mosaic(self):
        """All 9 tiles in a 3x3 mosaic (most not touching tile 0) must level to ~100."""
        grids = []
        for i in range(9):
            r, c = divmod(i, 3)
            grids.append(
                Grid(np.full((10, 10), 100.0 + i * 50.0, dtype=np.float32),
                     xmin=c * 8, ymin=r * 8, cellsize=1)
            )

        m_chain = GridMerger.merge_with_auto_leveling(grids, polynomial_degree=1, leveling_method='chain')
        m_global = GridMerger.merge_with_auto_leveling(grids, polynomial_degree=1, leveling_method='global')

        assert np.allclose(m_chain.get_valid_data(), 100.0, atol=0.1)
        assert np.allclose(m_global.get_valid_data(), 100.0, atol=0.1)

    def test_global_leveling_eliminates_loop_drift(self):
        """Global DC leveling minimizes misfit simultaneously across a closed 4-grid loop."""
        # 2x2 ring of 4 grids with true baseline 100, plus biased offsets
        g0 = Grid(np.full((10, 10), 100.0, dtype=np.float32), xmin=0, ymin=0, cellsize=1)
        g1 = Grid(np.full((10, 10), 120.0, dtype=np.float32), xmin=6, ymin=0, cellsize=1)
        g2 = Grid(np.full((10, 10), 150.0, dtype=np.float32), xmin=6, ymin=6, cellsize=1)
        g3 = Grid(np.full((10, 10), 130.0, dtype=np.float32), xmin=0, ymin=6, cellsize=1)

        leveled = GridAdjuster.level_grids_global([g0, g1, g2, g3], reference_index=0, polynomial_degree=0)
        for g in leveled:
            assert np.allclose(g.get_valid_data(), 100.0, atol=1e-3)

    def test_global_leveling_removes_planar_tilts(self):
        """Global degree-1 leveling removes distinct planar tilts across a chain."""
        def make_tilted(xmin, offset, sx, sy):
            rows, cols = np.mgrid[0:20, 0:20]
            x = xmin + cols * 10.0
            y = 200.0 - rows * 10.0
            true_field = 1000.0 + 0.05 * x - 0.02 * y
            bias = offset + sx * x + sy * y
            return Grid((true_field + bias).astype(np.float32), xmin=xmin, ymin=0.0, cellsize=10.0)

        g0 = make_tilted(0.0, 0.0, 0.0, 0.0)
        g1 = make_tilted(120.0, 50.0, 0.1, -0.05)
        g2 = make_tilted(240.0, -30.0, -0.08, 0.04)

        leveled = GridAdjuster.level_grids_global([g0, g1, g2], reference_index=0, polynomial_degree=1)
        # Check residual RMS in both overlaps is tiny
        for a, b in [(leveled[0], leveled[1]), (leveled[1], leveled[2])]:
            r1, c1, r2, c2 = a.get_overlap(b)
            rms = float(np.sqrt(np.mean((a.data[r1, c1] - b.data[r2, c2]) ** 2)))
            assert rms < 0.2

    def test_priorities_select_reference_and_control_overlap(self):
        g_low = Grid(np.full((10, 10), 500.0, dtype=np.float32), xmin=0, ymin=0, cellsize=1)
        g_high = Grid(np.full((10, 10), 100.0, dtype=np.float32), xmin=5, ymin=0, cellsize=1)

        # High priority grid is index 1 -> becomes reference (baseline 100)
        merged = GridMerger.merge_multiple_grids(
            [g_low, g_high],
            priorities=[10, 100],
            level_to_first=True,
            polynomial_degree=None,
            overlap_priority='priority',
        )
        assert np.allclose(merged.get_valid_data(), 100.0, atol=1e-2)

        # Without leveling, 'priority' preserves high-priority value in overlap (cols 5..9)
        merged_strict = GridMerger.merge_multiple_grids(
            [g_low, g_high],
            priorities=[10, 100],
            level_to_first=False,
            overlap_priority='priority',
        )
        assert np.allclose(merged_strict.data[:, 5:10], 100.0)
        assert np.allclose(merged_strict.data[:, :5], 500.0)

        # 'weighted' biases overlap toward higher-priority grid (100 vs 10)
        merged_weighted = GridMerger.merge_multiple_grids(
            [g_low, g_high],
            priorities=[10, 100],
            level_to_first=False,
            feather=False,
            overlap_priority='weighted',
        )
        assert np.allclose(merged_weighted.data[:, 5:10], (100 * 100 + 10 * 500) / 110.0, atol=1e-2)

    def test_robust_dc_and_polynomial_resist_outliers(self):
        d1 = np.full((15, 15), 100.0, dtype=np.float32)
        d2 = np.full((15, 15), 110.0, dtype=np.float32)
        d2[0, 0] = 50000.0  # Extreme outlier spike

        g1 = Grid(d1, xmin=0, ymin=0, cellsize=1)
        g2 = Grid(d2, xmin=0, ymin=0, cellsize=1)

        dc_rob = GridAdjuster.calculate_dc_shift(g1, g2, robust=True)
        assert abs(dc_rob - (-10.0)) < 0.01

        coeffs = GridAdjuster.fit_surface_in_overlap(g1, g2, degree=1, robust=True)
        assert coeffs is not None
        assert abs(coeffs[0] - (-10.0)) < 0.5

    def test_evaluate_polynomial_2d_accepts_packed_coeffs(self):
        rows, cols = np.mgrid[0:10, 0:10]
        x = 500000.0 + cols * 100.0
        y = 7001000.0 - rows * 100.0
        d1 = (100.0 + 0.01 * (x - 500000.0) - 0.02 * (y - 7000000.0)).astype(np.float32)
        d2 = np.zeros((10, 10), dtype=np.float32)

        g1 = Grid(d1, xmin=500000.0, ymin=7000000.0, cellsize=100.0)
        g2 = Grid(d2, xmin=500000.0, ymin=7000000.0, cellsize=100.0)

        coeffs = GridAdjuster.fit_surface_in_overlap(g1, g2, degree=1)
        evaluated = GridAdjuster.evaluate_polynomial_2d(x, y, coeffs, degree=1)
        assert np.allclose(evaluated, d1, atol=0.1)

    def test_progress_callback_invoked(self):
        grids = [
            Grid(np.full((8, 8), 100.0 + i, dtype=np.float32), xmin=i * 5, ymin=0, cellsize=1)
            for i in range(4)
        ]
        events = []
        GridMerger.merge_multiple_grids(
            grids,
            progress_callback=lambda step, total, stage: events.append((step, total, stage)),
        )
        assert any(stage == "leveling" for _, _, stage in events)
        assert events[-1] == (4, 4, "merging")

    def test_merge_with_auto_leveling_accepts_documented_kwargs(self):
        g1 = Grid(np.full((10, 10), 100.0, dtype=np.float32), xmin=0, ymin=0, cellsize=1)
        g2 = Grid(np.full((10, 10), 110.0, dtype=np.float32), xmin=5, ymin=0, cellsize=1)

        merged = GridMerger.merge_with_auto_leveling(
            [g1, g2],
            use_dc_shift=True,
            polynomial_degree=1,
            feather=True,
            feather_distance=3,
        )
        assert np.allclose(merged.get_valid_data(), 100.0, atol=0.5)


@pytest.mark.skipif(not RIOXARRAY_AVAILABLE, reason="rioxarray not installed")
class TestRioxarrayImprovements:
    def test_align_to_preserves_extent_and_snaps_lattice(self):
        ref = Grid(np.full((10, 10), 100.0, dtype=np.float32),
                   xmin=500000.0, ymin=6500000.0, cellsize=100.0,
                   metadata={'crs': 'EPSG:32755'})
        adj = Grid(np.full((20, 20), 200.0, dtype=np.float32),
                   xmin=500500.0, ymin=6500000.0, cellsize=50.0,
                   metadata={'crs': 'EPSG:32755'})

        aligned = adj.align_to(ref, method='average')
        assert np.isclose(aligned.cellsize, 100.0)
        assert aligned.metadata['crs'] == 'EPSG:32755'
        # Full extent (500500..501500) preserved instead of clipped to ref (500000..501000)
        assert np.isclose(aligned.xmin, 500500.0)
        assert np.isclose(aligned.xmax, 501500.0)
        assert len(aligned.get_valid_data()) == 100

    def test_from_xarray_handles_south_up_orientation(self):
        data = np.arange(12, dtype=np.float32).reshape(3, 4)
        # Ascending y coordinates (south-up)
        da = xr.DataArray(
            data[::-1, :],
            coords={'y': [5.0, 15.0, 25.0], 'x': [5.0, 15.0, 25.0, 35.0]},
            dims=['y', 'x'],
        )
        g = Grid.from_xarray(da)
        assert np.allclose(g.data, data)

    def test_to_xarray_fractional_cellsize_exact_length(self):
        g = Grid(np.ones((37, 43), dtype=np.float32),
                 xmin=140.123456, ymin=-30.654321, cellsize=0.0008333333333333334)
        da = g.to_xarray()
        assert da.shape == (37, 43)
        assert da.rio.nodata == g.nodata_value
