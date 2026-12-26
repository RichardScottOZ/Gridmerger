"""
Grid merging functionality.

This module provides algorithms for merging multiple grids with:
- Priority-based merging
- Feathering/blending in overlap regions
- Multi-grid merge support
"""

import numpy as np
import warnings
from typing import Callable, List, Optional, Tuple
from .grid import Grid
from .adjust import GridAdjuster


class GridMerger:
    """
    Provides algorithms for merging multiple grids.
    """
    
    @staticmethod
    def create_distance_weight(shape: Tuple[int, int], valid_mask: np.ndarray) -> np.ndarray:
        """
        Create distance-based weight array for feathering.
        
        Uses a 1-cell padded distance transform so both internal nodata holes
        and rectangular grid edges smoothly fade to 0 at boundaries.
        
        Args:
            shape: Shape of the grid (nrows, ncols)
            valid_mask: Boolean mask of valid data
            
        Returns:
            Weight array (0 to 1)
        """
        from scipy import ndimage
        
        padded = np.pad(valid_mask, pad_width=1, mode='constant', constant_values=False)
        distance = ndimage.distance_transform_edt(padded)[1:-1, 1:-1]
        
        # Normalize to 0-1 range
        if distance.max() > 0:
            weights = distance / distance.max()
        else:
            weights = valid_mask.astype(float)
        
        return weights
    
    @staticmethod
    def _compute_feather_blend(
        data1: np.ndarray,
        valid1: np.ndarray,
        data2: np.ndarray,
        valid2: np.ndarray,
        r1_start: int,
        c1_start: int,
        r2_start: int,
        c2_start: int,
        nrows: int,
        ncols: int,
        feather_distance: Optional[float] = None,
        weight_bias1: float = 1.0,
        weight_bias2: float = 1.0,
    ) -> Tuple[np.ndarray, np.ndarray]:
        """
        Compute seam-based feathered blend between two grids placed on a shared
        (nrows, ncols) canvas, running EDT only on the padded overlap ROI.
        
        Returns:
            Tuple of (blended_overlap_values, both_valid_mask_in_overlap_slice)
            plus the overlap slice via helper placement.
        """
        from scipy import ndimage

        r1_end = min(nrows, r1_start + data1.shape[0])
        c1_end = min(ncols, c1_start + data1.shape[1])
        r2_end = min(nrows, r2_start + data2.shape[0])
        c2_end = min(ncols, c2_start + data2.shape[1])

        ov_r0 = max(r1_start, r2_start)
        ov_r1 = min(r1_end, r2_end)
        ov_c0 = max(c1_start, c2_start)
        ov_c1 = min(c1_end, c2_end)

        if ov_r0 >= ov_r1 or ov_c0 >= ov_c1:
            return None, None

        sub_v1 = valid1[ov_r0 - r1_start:ov_r1 - r1_start, ov_c0 - c1_start:ov_c1 - c1_start]
        sub_v2 = valid2[ov_r0 - r2_start:ov_r1 - r2_start, ov_c0 - c2_start:ov_c1 - c2_start]
        both_valid = sub_v1 & sub_v2
        if not np.any(both_valid):
            return None, None

        ov_height = ov_r1 - ov_r0
        ov_width = ov_c1 - ov_c0
        if feather_distance is not None:
            fd_cells = max(1.0, float(feather_distance))
        else:
            fd_cells = float(max(1, min(ov_width, ov_height)))

        # Build localized padded ROI around the overlap bounding box
        pad = int(np.ceil(fd_cells)) + 1
        roi_r0 = max(0, ov_r0 - pad)
        roi_r1 = min(nrows, ov_r1 + pad)
        roi_c0 = max(0, ov_c0 - pad)
        roi_c1 = min(ncols, ov_c1 + pad)
        roi_h = roi_r1 - roi_r0
        roi_w = roi_c1 - roi_c0

        mask1_roi = np.zeros((roi_h, roi_w), dtype=bool)
        g1_r0 = max(r1_start, roi_r0)
        g1_r1 = min(r1_end, roi_r1)
        g1_c0 = max(c1_start, roi_c0)
        g1_c1 = min(c1_end, roi_c1)
        if g1_r0 < g1_r1 and g1_c0 < g1_c1:
            mask1_roi[g1_r0 - roi_r0:g1_r1 - roi_r0, g1_c0 - roi_c0:g1_c1 - roi_c0] = (
                valid1[g1_r0 - r1_start:g1_r1 - r1_start, g1_c0 - c1_start:g1_c1 - c1_start]
            )

        mask2_roi = np.zeros((roi_h, roi_w), dtype=bool)
        g2_r0 = max(r2_start, roi_r0)
        g2_r1 = min(r2_end, roi_r1)
        g2_c0 = max(c2_start, roi_c0)
        g2_c1 = min(c2_end, roi_c1)
        if g2_r0 < g2_r1 and g2_c0 < g2_c1:
            mask2_roi[g2_r0 - roi_r0:g2_r1 - roi_r0, g2_c0 - roi_c0:g2_c1 - roi_c0] = (
                valid2[g2_r0 - r2_start:g2_r1 - r2_start, g2_c0 - c2_start:g2_c1 - c2_start]
            )

        # Seam pixels: where one grid ends while the other grid continues
        seam1 = (~mask1_roi) & mask2_roi
        seam2 = (~mask2_roi) & mask1_roi

        if np.any(seam1):
            dist1_roi = ndimage.distance_transform_edt(~seam1)
        else:
            dist1_roi = np.full((roi_h, roi_w), fd_cells, dtype=np.float32)

        if np.any(seam2):
            dist2_roi = ndimage.distance_transform_edt(~seam2)
        else:
            dist2_roi = np.full((roi_h, roi_w), fd_cells, dtype=np.float32)

        # Extract distances over the overlap region
        d1 = dist1_roi[ov_r0 - roi_r0:ov_r1 - roi_r0, ov_c0 - roi_c0:ov_c1 - roi_c0]
        d2 = dist2_roi[ov_r0 - roi_r0:ov_r1 - roi_r0, ov_c0 - roi_c0:ov_c1 - roi_c0]

        w1 = np.clip(d1 / fd_cells, 0.0, 1.0).astype(np.float32) * float(weight_bias1)
        w2 = np.clip(d2 / fd_cells, 0.0, 1.0).astype(np.float32) * float(weight_bias2)
        total_w = w1 + w2
        safe_mask = both_valid & (total_w > 0)

        sub_d1 = data1[ov_r0 - r1_start:ov_r1 - r1_start, ov_c0 - c1_start:ov_c1 - c1_start]
        sub_d2 = data2[ov_r0 - r2_start:ov_r1 - r2_start, ov_c0 - c2_start:ov_c1 - c2_start]

        blended = (w1[safe_mask] * sub_d1[safe_mask] + w2[safe_mask] * sub_d2[safe_mask]) / total_w[safe_mask]
        return (ov_r0, ov_r1, ov_c0, ov_c1), (safe_mask, blended)

    @staticmethod
    def merge_two_grids(grid1: Grid, grid2: Grid, priority: str = 'first',
                       feather: bool = True, feather_distance: Optional[float] = None) -> Grid:
        """
        Merge two grids.
        
        Args:
            grid1: First grid
            grid2: Second grid
            priority: Priority mode ('first', 'second', 'blend')
            feather: Whether to apply feathering in overlap regions
            feather_distance: Distance for feathering (in cells), None for auto
            
        Returns:
            Merged grid
        """
        # Determine output grid bounds
        xmin = min(grid1.xmin, grid2.xmin)
        ymin = min(grid1.ymin, grid2.ymin)
        xmax = max(grid1.xmax, grid2.xmax)
        ymax = max(grid1.ymax, grid2.ymax)
        
        # Validate cellsize compatibility
        cellsize = grid1.cellsize
        if not np.isclose(grid1.cellsize, grid2.cellsize, rtol=1e-5):
            warnings.warn(
                f"Grids have different cell sizes ({grid1.cellsize} vs {grid2.cellsize}). "
                f"Using first grid's cell size ({cellsize}). Results may be inaccurate."
            )
        
        # Place grid1 and grid2 positions (row 0 = topmost ymax)
        col1_start = max(0, int(np.round((grid1.xmin - xmin) / cellsize)))
        row1_start = max(0, int(np.round((ymax - grid1.ymax) / cellsize)))
        col1_end = col1_start + grid1.ncols
        row1_end = row1_start + grid1.nrows
        
        col2_start = max(0, int(np.round((grid2.xmin - xmin) / cellsize)))
        row2_start = max(0, int(np.round((ymax - grid2.ymax) / cellsize)))
        col2_end = col2_start + grid2.ncols
        row2_end = row2_start + grid2.nrows
        
        # Calculate output grid dimensions guaranteed to accommodate both grids
        ncols = max(int(np.round((xmax - xmin) / cellsize)), col1_end, col2_end)
        nrows = max(int(np.round((ymax - ymin) / cellsize)), row1_end, row2_end)
        
        # Initialize output grid
        output_data = np.full((nrows, ncols), grid1.nodata_value, dtype=np.float32)
        
        # Use get_valid_mask() to properly handle NaN and Inf as invalid
        valid1 = grid1.get_valid_mask()
        valid2 = grid2.get_valid_mask()
        
        output_data[row1_start:row1_end, col1_start:col1_end][valid1] = grid1.data[valid1]
        
        # Determine how to handle overlap
        if priority == 'second':
            # Grid2 overwrites grid1
            output_data[row2_start:row2_end, col2_start:col2_end][valid2] = grid2.data[valid2]
        elif priority == 'first':
            # Grid1 has priority, only fill where grid1 has no data
            overlap_slice = (slice(row2_start, row2_end), slice(col2_start, col2_end))
            nodata_f32 = np.float32(grid1.nodata_value)
            no_data_in_grid1 = (output_data[overlap_slice] == nodata_f32) | ~np.isfinite(output_data[overlap_slice])
            mask = valid2 & no_data_in_grid1
            output_data[row2_start:row2_end, col2_start:col2_end][mask] = grid2.data[mask]
        elif priority == 'blend' and feather:
            # First place grid2 wherever grid1 has no valid data (preserves unique areas exactly)
            overlap_slice = (slice(row2_start, row2_end), slice(col2_start, col2_end))
            nodata_f32 = np.float32(grid1.nodata_value)
            no_data_in_grid1 = (output_data[overlap_slice] == nodata_f32) | ~np.isfinite(output_data[overlap_slice])
            unique2 = valid2 & no_data_in_grid1
            output_data[row2_start:row2_end, col2_start:col2_end][unique2] = grid2.data[unique2]

            # Then smoothly feather only where both grids have valid data
            bounds_info, blend_info = GridMerger._compute_feather_blend(
                grid1.data, valid1,
                grid2.data, valid2,
                row1_start, col1_start,
                row2_start, col2_start,
                nrows, ncols,
                feather_distance=feather_distance,
            )
            if bounds_info is not None and blend_info is not None:
                ov_r0, ov_r1, ov_c0, ov_c1 = bounds_info
                safe_mask, blended = blend_info
                output_data[ov_r0:ov_r1, ov_c0:ov_c1][safe_mask] = blended
        else:
            # Default: blend mode without feathering (simple average)
            overlap_slice = (slice(row2_start, row2_end), slice(col2_start, col2_end))
            nodata_f32 = np.float32(grid1.nodata_value)
            has_data_in_grid1 = (output_data[overlap_slice] != nodata_f32) & np.isfinite(output_data[overlap_slice])
            mask = valid2 & has_data_in_grid1
            
            if mask.any():
                # Average in overlap
                output_data[row2_start:row2_end, col2_start:col2_end][mask] = (
                    (output_data[row2_start:row2_end, col2_start:col2_end][mask] +
                     grid2.data[mask]) / 2.0
                )
            
            # Fill non-overlapping areas
            mask_no_overlap = valid2 & ~has_data_in_grid1
            output_data[row2_start:row2_end, col2_start:col2_end][mask_no_overlap] = \
                grid2.data[mask_no_overlap]
        
        # Create output Grid (adjust ymin if nrows grew due to rounding)
        out_ymin = ymax - nrows * cellsize
        metadata = grid1.metadata.copy()
        output_grid = Grid(output_data, xmin, out_ymin, cellsize, grid1.nodata_value, metadata)
        
        return output_grid
    
    @staticmethod
    def merge_multiple_grids(
        grids: List[Grid],
        priorities: Optional[List[int]] = None,
        level_to_first: bool = True,
        use_dc_shift: bool = True,
        use_scale: bool = False,
        polynomial_degree: Optional[int] = None,
        feather: bool = True,
        feather_distance: Optional[float] = None,
        leveling_method: str = 'chain',
        overlap_priority: str = 'blend',
        robust: bool = False,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Grid:
        """
        Merge multiple grids onto a pre-allocated union canvas.
        
        Args:
            grids: List of Grid objects to merge
            priorities: List of priority values (higher = more important), or None.
                When provided, the highest-priority grid is used as the leveling
                reference and merged first.
            level_to_first: Whether to level grids before merging
            use_dc_shift: Whether to use DC shift correction
            use_scale: Whether to use scale correction
            polynomial_degree: Polynomial degree for surface fitting (None to skip)
            feather: Whether to apply feathering in overlaps
            feather_distance: Distance for feathering (in cells), None for auto
            leveling_method: Multi-grid leveling strategy when ``level_to_first=True``:
                - ``'chain'`` (default): Maximum-overlap spanning tree from reference
                - ``'global'``: Simultaneous global least-squares leveling across all
                  overlapping pairs (eliminates chain drift)
                - ``'first'``: Legacy direct-to-reference leveling only
            overlap_priority: How overlaps are combined across grids:
                - ``'blend'`` (default): Symmetric feathered blending (or average if feather=False)
                - ``'weighted'``: Priority-weighted feathered blending
                - ``'priority'``: Strict priority precedence (higher-priority data kept intact)
            robust: Use median / Huber IRLS estimators during leveling
            progress_callback: Optional callable ``(step, total, stage)`` for progress tracking
            
        Returns:
            Merged grid
        """
        if not grids:
            raise ValueError("No grids provided for merging")
        
        if len(grids) == 1:
            return grids[0].copy()
        
        if priorities is not None and len(priorities) != len(grids):
            raise ValueError("Number of priorities must match number of grids")
        
        if leveling_method not in ('chain', 'global', 'first'):
            raise ValueError(
                f"Unknown leveling_method '{leveling_method}'. "
                "Expected 'chain', 'global', or 'first'."
            )
        if overlap_priority not in ('blend', 'weighted', 'priority'):
            raise ValueError(
                f"Unknown overlap_priority '{overlap_priority}'. "
                "Expected 'blend', 'weighted', or 'priority'."
            )
        
        # Choose reference grid: highest priority if priorities are given, else grid 0
        if priorities is not None:
            reference_index = int(np.argmax(priorities))
        else:
            reference_index = 0
        
        # Level grids if requested
        if level_to_first:
            if progress_callback:
                progress_callback(0, len(grids), "leveling")
            if leveling_method == 'chain':
                working_grids = GridAdjuster.level_grids_chain(
                    grids,
                    reference_index=reference_index,
                    use_dc_shift=use_dc_shift,
                    use_scale=use_scale,
                    polynomial_degree=polynomial_degree,
                    robust=robust,
                )
            elif leveling_method == 'global':
                if use_scale:
                    # Apply scale first via chain before global surface solve
                    scaled = GridAdjuster.level_grids_chain(
                        grids,
                        reference_index=reference_index,
                        use_dc_shift=False,
                        use_scale=True,
                        polynomial_degree=None,
                        robust=robust,
                    )
                else:
                    scaled = grids
                if polynomial_degree is not None:
                    global_deg = min(polynomial_degree, 2)
                    if polynomial_degree > 2:
                        warnings.warn(
                            "Global leveling supports degree up to 2; clamping degree 3 to 2."
                        )
                elif use_dc_shift:
                    global_deg = 0
                else:
                    global_deg = None
                if global_deg is not None:
                    working_grids = GridAdjuster.level_grids_global(
                        scaled,
                        reference_index=reference_index,
                        polynomial_degree=global_deg,
                        robust=robust,
                    )
                else:
                    working_grids = [g.copy() for g in scaled]
            else:  # 'first' (legacy direct-to-reference)
                reference_grid = grids[reference_index]
                working_grids = []
                for i, grid in enumerate(grids):
                    if i == reference_index:
                        working_grids.append(grid.copy())
                    else:
                        working_grids.append(
                            GridAdjuster.level_to_reference(
                                grid,
                                reference_grid,
                                use_dc_shift=use_dc_shift,
                                use_scale=use_scale,
                                polynomial_degree=polynomial_degree,
                                robust=robust,
                            )
                        )
        else:
            working_grids = [g.copy() for g in grids]
        
        # Sort by descending priority if provided
        if priorities is not None:
            order = sorted(range(len(working_grids)), key=lambda idx: priorities[idx], reverse=True)
            working_grids = [working_grids[idx] for idx in order]
            ordered_priorities = [float(priorities[idx]) for idx in order]
        else:
            ordered_priorities = [1.0] * len(working_grids)
        
        # Validate cellsize compatibility against first grid
        ref_grid = working_grids[0]
        cellsize = ref_grid.cellsize
        for g in working_grids[1:]:
            if not np.isclose(cellsize, g.cellsize, rtol=1e-5):
                warnings.warn(
                    f"Grids have different cell sizes ({cellsize} vs {g.cellsize}). "
                    f"Using reference grid's cell size ({cellsize}). Results may be inaccurate."
                )
        
        # Pre-allocate union canvas ONCE (avoids O(N) full-canvas reallocations)
        xmin = min(g.xmin for g in working_grids)
        ymin = min(g.ymin for g in working_grids)
        xmax = max(g.xmax for g in working_grids)
        ymax = max(g.ymax for g in working_grids)
        
        placements = []
        max_row_end = int(np.round((ymax - ymin) / cellsize))
        max_col_end = int(np.round((xmax - xmin) / cellsize))
        for g in working_grids:
            c0 = max(0, int(np.round((g.xmin - xmin) / cellsize)))
            r0 = max(0, int(np.round((ymax - g.ymax) / cellsize)))
            c1 = c0 + g.ncols
            r1 = r0 + g.nrows
            placements.append((r0, r1, c0, c1))
            max_row_end = max(max_row_end, r1)
            max_col_end = max(max_col_end, c1)
        
        nrows, ncols = max_row_end, max_col_end
        nodata_value = ref_grid.nodata_value
        canvas_data = np.full((nrows, ncols), nodata_value, dtype=np.float32)
        canvas_valid = np.zeros((nrows, ncols), dtype=bool)
        
        # Place first (highest-priority / reference) grid
        r0, r1, c0, c1 = placements[0]
        v0 = working_grids[0].get_valid_mask()
        canvas_data[r0:r1, c0:c1][v0] = working_grids[0].data[v0]
        canvas_valid[r0:r1, c0:c1] = v0
        
        if progress_callback:
            progress_callback(1, len(working_grids), "merging")
        
        # Track highest priority contributing so far for 'weighted' mode
        ref_prio = max(ordered_priorities[0], 1e-6)
        
        for idx in range(1, len(working_grids)):
            g = working_grids[idx]
            gr0, gr1, gc0, gc1 = placements[idx]
            gv = g.get_valid_mask()
            
            canvas_slice_valid = canvas_valid[gr0:gr1, gc0:gc1]
            unique_new = gv & ~canvas_slice_valid
            overlap_mask = gv & canvas_slice_valid
            
            # Copy non-overlapping valid pixels directly
            if np.any(unique_new):
                canvas_data[gr0:gr1, gc0:gc1][unique_new] = g.data[unique_new]
            
            # Handle overlapping pixels
            if np.any(overlap_mask):
                if overlap_priority == 'priority':
                    # Higher-priority grid(s) already placed; keep canvas intact
                    pass
                elif feather:
                    if overlap_priority == 'weighted':
                        w_bias1 = max(ref_prio, 1e-6)
                        w_bias2 = max(ordered_priorities[idx], 1e-6)
                    else:
                        w_bias1 = 1.0
                        w_bias2 = 1.0
                    bounds_info, blend_info = GridMerger._compute_feather_blend(
                        canvas_data, canvas_valid,
                        g.data, gv,
                        0, 0,
                        gr0, gc0,
                        nrows, ncols,
                        feather_distance=feather_distance,
                        weight_bias1=w_bias1,
                        weight_bias2=w_bias2,
                    )
                    if bounds_info is not None and blend_info is not None:
                        ov_r0, ov_r1, ov_c0, ov_c1 = bounds_info
                        safe_mask, blended = blend_info
                        canvas_data[ov_r0:ov_r1, ov_c0:ov_c1][safe_mask] = blended
                else:
                    if overlap_priority == 'weighted':
                        w1 = max(ref_prio, 1e-6)
                        w2 = max(ordered_priorities[idx], 1e-6)
                        canvas_data[gr0:gr1, gc0:gc1][overlap_mask] = (
                            w1 * canvas_data[gr0:gr1, gc0:gc1][overlap_mask]
                            + w2 * g.data[overlap_mask]
                        ) / (w1 + w2)
                    else:
                        canvas_data[gr0:gr1, gc0:gc1][overlap_mask] = (
                            canvas_data[gr0:gr1, gc0:gc1][overlap_mask] + g.data[overlap_mask]
                        ) / 2.0
            
            canvas_valid[gr0:gr1, gc0:gc1] |= gv
            
            if progress_callback:
                progress_callback(idx + 1, len(working_grids), "merging")
        
        out_ymin = ymax - nrows * cellsize
        metadata = ref_grid.metadata.copy()
        return Grid(canvas_data, xmin, out_ymin, cellsize, nodata_value, metadata)
    
    @staticmethod
    def merge_with_auto_leveling(
        grids: List[Grid],
        polynomial_degree: Optional[int] = 1,
        feather: bool = True,
        use_dc_shift: bool = True,
        use_scale: bool = False,
        feather_distance: Optional[float] = None,
        leveling_method: str = 'chain',
        robust: bool = False,
    ) -> Grid:
        """
        Merge grids with automatic leveling.
        
        This is a convenience method that applies the most common settings:
        - DC shift correction
        - Polynomial leveling (across the overlap graph by default)
        - Feathering in overlaps
        
        Args:
            grids: List of Grid objects to merge
            polynomial_degree: Polynomial degree for leveling (1=linear, 2=quadratic, None=skip)
            feather: Whether to apply feathering
            use_dc_shift: Whether to apply DC shift correction
            use_scale: Whether to apply scale correction
            feather_distance: Distance for feathering (in cells), None for auto
            leveling_method: 'chain' (default), 'global', or 'first'
            robust: Use median / Huber IRLS estimators during leveling
            
        Returns:
            Merged grid
        """
        return GridMerger.merge_multiple_grids(
            grids,
            priorities=None,
            level_to_first=True,
            use_dc_shift=use_dc_shift,
            use_scale=use_scale,
            polynomial_degree=polynomial_degree,
            feather=feather,
            feather_distance=feather_distance,
            leveling_method=leveling_method,
            robust=robust,
        )
