# GridMerge Python Package - Implementation Summary

## Overview

This document summarizes the implementation of the GridMerge Python package, inspired by the Minty Geophysics GridMerge methodology (https://www.mintygeophysics.com/GridMerge_Help/GridMerge_Help.html).

## Package Structure

```
gridmerge/
├── __init__.py          # Package initialization and public exports
├── grid.py              # Grid data structure, ERS/ASCII/GeoTIFF I/O, rioxarray alignment/reprojection
├── adjust.py            # DC shift, scaling, polynomial surface fitting, chain & global least-squares leveling
├── merge.py             # Seam-based feathered two-grid and pre-allocated multi-grid merging
├── utils.py             # Lightweight header inspection and batch reprojection utilities
└── cli.py               # Command-line interface (merge, level, info)

tests/
├── test_basic.py
├── test_bugfixes.py
├── test_cli.py
├── test_different_resolutions.py
├── test_formats.py
├── test_improvements.py
├── test_large_scale.py
├── test_non_intersecting.py
├── test_rioxarray.py
└── test_utils.py
```

## Core Components

### 1. Grid Class (`gridmerge/grid.py`)
- 2D float32 array storage with north-up georeferencing (`xmin`, `ymin`, `cellsize`, `nodata_value`, `metadata`).
- Multi-format I/O with auto-detection:
  - **ER Mapper (`.ers`)**: Nested block header parser/writer compatible with GDAL/QGIS, supporting LSB/MSB byte order and multiple cell types.
  - **GeoTIFF (`.tif`, `.tiff`)**: Rasterio / GDAL support with compression and south-up orientation handling.
  - **ASCII Grid (`.asc`, `.grd`)**: Header parsing with blank/comment handling and optional `.prj` CRS sidecar support.
- Lightweight `Grid.read_header()` for inspecting metadata without loading full pixel arrays.
- Optional `rioxarray` integration: `to_xarray()`, `from_xarray()`, `resample()`, `reproject()`, `align_to()` (extent-preserving alignment for mosaicking), and `match_grid()` (clip-to-reference).

### 2. GridAdjuster Class (`gridmerge/adjust.py`)
- Pairwise DC shift (`calculate_dc_shift`), scale (`calculate_scale_factor`), and normalized 2D polynomial surface fitting (degrees 1–3) with optional outlier-resistant estimation (`robust=True`: median / Huber IRLS).
- **Chain leveling** (`level_grids_chain`): Maximum-overlap spanning tree traversal from the reference grid across connected overlap components.
- **Global least-squares leveling** (`level_grids_global`): Simultaneous normal-equation solve across all overlapping pairs (degrees 0–2) to eliminate cumulative drift along long survey chains.

### 3. GridMerger Class (`gridmerge/merge.py`)
- Seam-based distance-transform feathering computed on a localized overlap ROI (`_compute_feather_blend`), ensuring smooth transitions across both internal nodata holes and rectangular grid edges.
- Pre-allocated union canvas in `merge_multiple_grids()` with priority-aware reference selection, configurable `leveling_method` (`'chain'`, `'global'`, `'first'`), `overlap_priority` (`'blend'`, `'weighted'`, `'priority'`), and optional `progress_callback`.

### 4. Utilities & CLI (`gridmerge/utils.py`, `gridmerge/cli.py`)
- `inspect_grids()`, `reproject_grids_to_reference()`, `prepare_grids_for_merge()`, and `interactive_reproject()`.
- `gridmerge` CLI supporting `merge`, `level`, and `info`.
