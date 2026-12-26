"""
Grid adjustment algorithms.

This module provides algorithms for adjusting grids including:
- DC shift (baseline correction)
- Scaling adjustment
- Polynomial fitting for tilt and gradient removal
"""

import numpy as np
import warnings
from typing import Dict, List, Optional, Tuple
from .grid import Grid


class GridAdjuster:
    """
    Provides algorithms for adjusting and leveling grids.
    """
    
    @staticmethod
    def calculate_dc_shift(grid1: Grid, grid2: Grid, robust: bool = False) -> Optional[float]:
        """
        Calculate DC shift (baseline offset) between two grids in overlap region.
        
        Args:
            grid1: First grid (reference)
            grid2: Second grid to adjust
            robust: If True, use median difference instead of mean (outlier-resistant)
            
        Returns:
            DC shift value to add to grid2, or None if no valid overlap
        """
        overlap = grid1.get_overlap(grid2)
        if overlap is None:
            return None
        
        r1, c1, r2, c2 = overlap
        
        # Get overlap data
        data1 = grid1.data[r1, c1]
        data2 = grid2.data[r2, c2]
        
        # Get valid data (exclude nodata values and NaN/Inf)
        mask1 = grid1.get_valid_mask()[r1, c1]
        mask2 = grid2.get_valid_mask()[r2, c2]
        valid_mask = mask1 & mask2
        
        if not np.any(valid_mask):
            return None
        
        diff = data1[valid_mask].astype(np.float64) - data2[valid_mask].astype(np.float64)
        
        if robust:
            return float(np.median(diff))
        return float(np.mean(diff))
    
    @staticmethod
    def calculate_scale_factor(grid1: Grid, grid2: Grid) -> Optional[float]:
        """
        Calculate scale factor between two grids in overlap region.
        
        Args:
            grid1: First grid (reference)
            grid2: Second grid to scale
            
        Returns:
            Scale factor to multiply grid2 by, or None if no valid overlap
        """
        overlap = grid1.get_overlap(grid2)
        if overlap is None:
            return None
        
        r1, c1, r2, c2 = overlap
        
        # Get overlap data
        data1 = grid1.data[r1, c1]
        data2 = grid2.data[r2, c2]
        
        # Get valid data (exclude nodata values and NaN/Inf)
        mask1 = grid1.get_valid_mask()[r1, c1]
        mask2 = grid2.get_valid_mask()[r2, c2]
        valid_mask = mask1 & mask2
        
        if not np.any(valid_mask):
            return None
        
        valid1 = data1[valid_mask]
        valid2 = data2[valid_mask]
        
        # Calculate scale factor using standard deviations
        std1 = np.std(valid1)
        std2 = np.std(valid2)
        
        if std2 == 0:
            return None
        
        scale_factor = std1 / std2
        
        return scale_factor
    
    @staticmethod
    def apply_dc_shift(grid: Grid, shift: float) -> Grid:
        """
        Apply DC shift to a grid.
        
        Args:
            grid: Input grid
            shift: DC shift value to add
            
        Returns:
            New grid with DC shift applied
        """
        result = grid.copy()
        valid_mask = result.get_valid_mask()
        result.data[valid_mask] += shift
        return result
    
    @staticmethod
    def apply_scale(grid: Grid, scale: float) -> Grid:
        """
        Apply scale factor to a grid.
        
        Args:
            grid: Input grid
            scale: Scale factor to multiply
            
        Returns:
            New grid with scaling applied
        """
        result = grid.copy()
        valid_mask = result.get_valid_mask()
        result.data[valid_mask] *= scale
        return result
    
    @staticmethod
    def fit_polynomial_1d(x: np.ndarray, y: np.ndarray, degree: int = 1) -> np.ndarray:
        """
        Fit 1D polynomial to data.
        
        Args:
            x: X coordinates
            y: Y values
            degree: Polynomial degree
            
        Returns:
            Polynomial coefficients
        """
        coeffs = np.polyfit(x, y, degree)
        return coeffs
    
    @staticmethod
    def _build_design_matrix(x: np.ndarray, y: np.ndarray, degree: int) -> np.ndarray:
        """Build 2D polynomial Vandermonde design matrix for degree 0, 1, 2, or 3."""
        if degree == 0:
            return np.ones((len(x), 1), dtype=np.float64)
        if degree == 1:
            return np.column_stack([np.ones_like(x), x, y])
        if degree == 2:
            return np.column_stack([np.ones_like(x), x, y, x**2, y**2, x * y])
        if degree == 3:
            return np.column_stack([
                np.ones_like(x), x, y, x**2, y**2, x * y,
                x**3, y**3, x**2 * y, x * y**2,
            ])
        raise ValueError(f"Polynomial degree {degree} not supported")

    @staticmethod
    def fit_polynomial_2d(x: np.ndarray, y: np.ndarray, z: np.ndarray, 
                         degree: int = 1, robust: bool = False) -> np.ndarray:
        """
        Fit 2D polynomial surface to data.
        
        Args:
            x: X coordinates (1D array)
            y: Y coordinates (1D array)
            z: Z values (1D array)
            degree: Polynomial degree (1, 2, or 3)
            robust: If True, use Huber iteratively reweighted least squares (IRLS)
            
        Returns:
            Polynomial coefficients
        """
        if degree not in (1, 2, 3):
            raise ValueError(f"Polynomial degree {degree} not supported")
        n_coeffs = {1: 3, 2: 6, 3: 10}[degree]
        if len(x) < n_coeffs:
            raise ValueError(
                f"Need at least {n_coeffs} data points for degree-{degree} polynomial, "
                f"got {len(x)}"
            )

        x64 = np.asarray(x, dtype=np.float64)
        y64 = np.asarray(y, dtype=np.float64)
        z64 = np.asarray(z, dtype=np.float64)

        A = GridAdjuster._build_design_matrix(x64, y64, degree)
        
        # Least squares fit with numerical rank tolerance to avoid blow-up on collinear strips
        coeffs, _, rank, _ = np.linalg.lstsq(A, z64, rcond=1e-6)
        if rank < n_coeffs and degree >= 2:
            warnings.warn(
                f"Overlap geometry is rank-deficient (rank {rank} < {n_coeffs}) for "
                f"degree-{degree} polynomial; using minimum-norm solution."
            )

        if robust and len(z64) > n_coeffs:
            # Huber IRLS (5 iterations) for outlier resistance
            for _ in range(5):
                residuals = z64 - A @ coeffs
                mad = float(np.median(np.abs(residuals)))
                scale = 1.4826 * mad
                if scale < 1e-12:
                    break
                threshold = 1.345 * scale
                abs_r = np.abs(residuals)
                weights = np.where(abs_r <= threshold, 1.0, threshold / np.maximum(abs_r, 1e-12))
                sqrt_w = np.sqrt(weights)
                coeffs, _, _, _ = np.linalg.lstsq(A * sqrt_w[:, None], z64 * sqrt_w, rcond=1e-6)
        
        return coeffs
    
    @staticmethod
    def evaluate_polynomial_2d(x: np.ndarray, y: np.ndarray, 
                               coeffs: np.ndarray, degree: int = 1) -> np.ndarray:
        """
        Evaluate 2D polynomial surface.
        
        Args:
            x: X coordinates (can be 2D array)
            y: Y coordinates (can be 2D array)
            coeffs: Polynomial coefficients from fit_polynomial_2d
            degree: Polynomial degree
            
        Returns:
            Evaluated surface values
        """
        if degree not in (1, 2, 3):
            raise ValueError(f"Polynomial degree {degree} not supported")
        
        # Unpack normalization parameters if packed by fit_surface_in_overlap
        n_poly_coeffs = {1: 3, 2: 6, 3: 10}[degree]
        if len(coeffs) == n_poly_coeffs + 4:
            x_center, y_center, x_scale, y_scale = coeffs[n_poly_coeffs:]
            poly_coeffs = coeffs[:n_poly_coeffs]
            x = (x - x_center) / x_scale
            y = (y - y_center) / y_scale
        else:
            poly_coeffs = coeffs
        
        if degree == 1:
            # Linear: z = a + bx + cy
            z = poly_coeffs[0] + poly_coeffs[1]*x + poly_coeffs[2]*y
        elif degree == 2:
            # Quadratic: z = a + bx + cy + dx^2 + ey^2 + fxy
            z = (poly_coeffs[0] + poly_coeffs[1]*x + poly_coeffs[2]*y + 
                 poly_coeffs[3]*x**2 + poly_coeffs[4]*y**2 + poly_coeffs[5]*x*y)
        elif degree == 3:
            # Cubic
            z = (poly_coeffs[0] + poly_coeffs[1]*x + poly_coeffs[2]*y + 
                 poly_coeffs[3]*x**2 + poly_coeffs[4]*y**2 + poly_coeffs[5]*x*y +
                 poly_coeffs[6]*x**3 + poly_coeffs[7]*y**3 + 
                 poly_coeffs[8]*x**2*y + poly_coeffs[9]*x*y**2)
        
        return z
    
    @staticmethod
    def fit_surface_in_overlap(grid1: Grid, grid2: Grid, 
                               degree: int = 1,
                               robust: bool = False) -> Optional[np.ndarray]:
        """
        Fit polynomial surface to difference in overlap region.
        
        Args:
            grid1: First grid (reference)
            grid2: Second grid to adjust
            degree: Polynomial degree (1, 2, or 3)
            robust: If True, use Huber IRLS for outlier resistance
            
        Returns:
            Polynomial coefficients (with normalization parameters appended),
            or None if no valid overlap
        """
        overlap = grid1.get_overlap(grid2)
        if overlap is None:
            return None
        
        r1, c1, r2, c2 = overlap
        
        # Get overlap data
        data1 = grid1.data[r1, c1]
        data2 = grid2.data[r2, c2]
        
        # Calculate difference
        diff = data1.astype(np.float64) - data2.astype(np.float64)
        
        # Get valid data (exclude nodata values and NaN/Inf)
        mask1 = grid1.get_valid_mask()[r1, c1]
        mask2 = grid2.get_valid_mask()[r2, c2]
        valid_mask = mask1 & mask2 & np.isfinite(diff)
        
        if not np.any(valid_mask):
            return None
        
        # Check minimum number of points for the requested polynomial degree
        if degree not in (1, 2, 3):
            raise ValueError(f"Polynomial degree {degree} not supported")
        n_coeffs = {1: 3, 2: 6, 3: 10}[degree]
        n_valid = int(np.sum(valid_mask))
        if n_valid < n_coeffs:
            warnings.warn(
                f"Only {n_valid} valid overlap points for degree-{degree} polynomial "
                f"(need {n_coeffs}). Skipping polynomial correction."
            )
            return None
        
        # Get coordinates for overlap region in grid2's coordinate system
        rows, cols = np.mgrid[r2.start:r2.stop, c2.start:c2.stop]
        
        # Convert to real-world coordinates
        # Row 0 = topmost (ymax), so y decreases with increasing row index
        x = grid2.xmin + cols * grid2.cellsize
        y = grid2.ymax - rows * grid2.cellsize
        
        # Flatten and filter
        x_flat = x[valid_mask].flatten()
        y_flat = y[valid_mask].flatten()
        z_flat = diff[valid_mask].flatten()
        
        # Normalize coordinates for numerical stability with large projected
        # coordinate systems (e.g. UTM/EPSG:32754 where x~500000, y~7000000).
        x_center = float(x_flat.mean())
        y_center = float(y_flat.mean())
        x_scale = float(x_flat.std())
        y_scale = float(y_flat.std())
        if x_scale < 1e-10:
            x_scale = 1.0
        if y_scale < 1e-10:
            y_scale = 1.0
        x_norm = (x_flat - x_center) / x_scale
        y_norm = (y_flat - y_center) / y_scale
        
        # Fit polynomial on normalized coordinates
        coeffs = GridAdjuster.fit_polynomial_2d(x_norm, y_norm, z_flat, degree, robust=robust)
        
        # Pack normalization parameters alongside the polynomial coefficients so
        # apply_polynomial_correction and evaluate_polynomial_2d share the same space.
        return np.append(coeffs, [x_center, y_center, x_scale, y_scale])
    
    @staticmethod
    def apply_polynomial_correction(grid: Grid, coeffs: np.ndarray, 
                                   degree: int = 1) -> Grid:
        """
        Apply polynomial surface correction to grid.
        
        Args:
            grid: Input grid
            coeffs: Polynomial coefficients, optionally with normalization
                parameters appended (as produced by fit_surface_in_overlap)
            degree: Polynomial degree
            
        Returns:
            New grid with polynomial correction applied
        """
        result = grid.copy()
        
        # Detect whether normalization parameters are packed at the end of
        # the coefficient array (appended by fit_surface_in_overlap).
        # Layout: [poly_coeffs..., x_center, y_center, x_scale, y_scale]
        # The `degree` argument determines the expected polynomial coefficient
        # count, so the detection is unambiguous.
        n_poly_coeffs = {1: 3, 2: 6, 3: 10}.get(degree, 3)
        if len(coeffs) == n_poly_coeffs + 4:
            x_center, y_center, x_scale, y_scale = coeffs[n_poly_coeffs:]
            poly_coeffs = coeffs[:n_poly_coeffs]
        else:
            # Legacy / direct call path: no normalization
            x_center, y_center, x_scale, y_scale = 0.0, 0.0, 1.0, 1.0
            poly_coeffs = coeffs
        
        # Create coordinate arrays
        # Row 0 = topmost (ymax), so y decreases with increasing row index
        rows, cols = np.mgrid[0:grid.nrows, 0:grid.ncols]
        x = grid.xmin + cols * grid.cellsize
        y = grid.ymax - rows * grid.cellsize
        
        # Apply the same normalization used during fitting
        x_norm = (x - x_center) / x_scale
        y_norm = (y - y_center) / y_scale
        
        # Evaluate polynomial
        correction = GridAdjuster.evaluate_polynomial_2d(x_norm, y_norm, poly_coeffs, degree)
        
        # Apply correction to valid data
        valid_mask = result.get_valid_mask()
        result.data[valid_mask] += correction[valid_mask]
        
        return result
    
    @staticmethod
    def level_to_reference(grid_to_adjust: Grid, reference_grid: Grid,
                          use_dc_shift: bool = True,
                          use_scale: bool = False,
                          polynomial_degree: Optional[int] = None,
                          robust: bool = False) -> Grid:
        """
        Level one grid to match a reference grid.
        
        Args:
            grid_to_adjust: Grid to be adjusted
            reference_grid: Reference grid
            use_dc_shift: Whether to apply DC shift correction
            use_scale: Whether to apply scale correction
            polynomial_degree: Polynomial degree for surface fitting (None to skip)
            robust: If True, use outlier-resistant median / Huber IRLS estimators
            
        Returns:
            Adjusted grid
        """
        result = grid_to_adjust.copy()
        
        # Apply scale correction first
        if use_scale:
            scale = GridAdjuster.calculate_scale_factor(reference_grid, result)
            if scale is not None:
                result = GridAdjuster.apply_scale(result, scale)
        
        # Apply DC shift
        if use_dc_shift:
            dc_shift = GridAdjuster.calculate_dc_shift(reference_grid, result, robust=robust)
            if dc_shift is not None:
                result = GridAdjuster.apply_dc_shift(result, dc_shift)
        
        # Apply polynomial correction
        if polynomial_degree is not None:
            coeffs = GridAdjuster.fit_surface_in_overlap(
                reference_grid, result, polynomial_degree, robust=robust
            )
            if coeffs is not None:
                result = GridAdjuster.apply_polynomial_correction(
                    result, coeffs, polynomial_degree
                )
        
        return result

    @staticmethod
    def _build_overlap_graph(grids: List[Grid]) -> Dict[int, List[Tuple[int, int]]]:
        """
        Build an undirected overlap graph among grids where edge weights are
        the number of mutually valid overlapping cells.
        """
        n = len(grids)
        graph: Dict[int, List[Tuple[int, int]]] = {i: [] for i in range(n)}
        valid_masks = [g.get_valid_mask() for g in grids]

        for i in range(n):
            for j in range(i + 1, n):
                try:
                    ov = grids[i].get_overlap(grids[j])
                except ValueError:
                    continue
                if ov is None:
                    continue
                r1, c1, r2, c2 = ov
                n_valid = int(np.sum(valid_masks[i][r1, c1] & valid_masks[j][r2, c2]))
                if n_valid > 0:
                    graph[i].append((j, n_valid))
                    graph[j].append((i, n_valid))

        return graph

    @staticmethod
    def level_grids_chain(
        grids: List[Grid],
        reference_index: int = 0,
        use_dc_shift: bool = True,
        use_scale: bool = False,
        polynomial_degree: Optional[int] = 1,
        robust: bool = False,
    ) -> List[Grid]:
        """
        Level a collection of grids using maximum-overlap spanning tree (chain)
        traversal starting from ``reference_index``.

        Each grid is leveled to the already-leveled neighbor with which it
        shares the largest number of valid overlapping cells. Disconnected
        components (grids with no path of overlaps to the reference) are leveled
        internally with a warning.

        Args:
            grids: List of Grid objects
            reference_index: Index of the reference grid (held fixed)
            use_dc_shift: Apply DC shift correction
            use_scale: Apply scale correction
            polynomial_degree: Polynomial degree (1, 2, 3, or None)
            robust: Use median / Huber IRLS estimators

        Returns:
            List of leveled Grid objects in the original input order
        """
        n = len(grids)
        if n == 0:
            return []
        if not (0 <= reference_index < n):
            raise ValueError(f"reference_index {reference_index} out of range for {n} grids")

        graph = GridAdjuster._build_overlap_graph(grids)
        leveled: Dict[int, Grid] = {}
        disconnected_roots: List[int] = []

        def _level_component(root: int):
            leveled[root] = grids[root].copy()
            while True:
                best_target = None
                best_parent = None
                best_weight = -1
                for u in leveled:
                    for v, weight in graph[u]:
                        if v not in leveled and weight > best_weight:
                            best_weight = weight
                            best_target = v
                            best_parent = u
                if best_target is None:
                    break
                leveled[best_target] = GridAdjuster.level_to_reference(
                    grids[best_target],
                    leveled[best_parent],
                    use_dc_shift=use_dc_shift,
                    use_scale=use_scale,
                    polynomial_degree=polynomial_degree,
                    robust=robust,
                )

        _level_component(reference_index)

        # Level any disconnected overlap components internally
        for idx in range(n):
            if idx not in leveled:
                disconnected_roots.append(idx)
                _level_component(idx)

        if disconnected_roots:
            warnings.warn(
                f"Grids starting at indices {disconnected_roots} do not connect via overlaps "
                f"to reference grid {reference_index}; leveled internally within their own "
                f"connected component(s)."
            )

        return [leveled[i] for i in range(n)]

    @staticmethod
    def level_grids_global(
        grids: List[Grid],
        reference_index: int = 0,
        polynomial_degree: int = 0,
        robust: bool = False,
        max_samples_per_overlap: int = 2000,
        regularization: float = 1e-4,
    ) -> List[Grid]:
        """
        Simultaneously level all grids via global least squares across every
        overlapping grid pair (Minty GridMerge style).

        Unlike sequential chain leveling, global leveling minimizes misfits
        across all pairwise overlaps simultaneously, eliminating cumulative
        drift along long survey chains.

        Args:
            grids: List of Grid objects
            reference_index: Index of the reference grid (adjustment fixed to 0)
            polynomial_degree: Degree of per-grid adjustment surface:
                0 = DC shift only (exact global optimum),
                1 = DC shift + planar tilt (a + bx + cy),
                2 = quadratic surface (6 parameters per grid)
            robust: If True, use median overlap differences (degree 0) or
                residual clipping (degree >= 1)
            max_samples_per_overlap: Maximum overlap points sampled per pair
                when polynomial_degree >= 1
            regularization: Small ridge penalty applied to non-constant
                polynomial slope terms (prevents extrapolation blow-up on
                narrow overlaps)

        Returns:
            List of leveled Grid objects in the original input order
        """
        n = len(grids)
        if n == 0:
            return []
        if n == 1:
            return [grids[0].copy()]
        if not (0 <= reference_index < n):
            raise ValueError(f"reference_index {reference_index} out of range for {n} grids")
        if polynomial_degree not in (0, 1, 2):
            raise ValueError(
                f"Global leveling supports polynomial_degree 0, 1, or 2; got {polynomial_degree}"
            )

        graph = GridAdjuster._build_overlap_graph(grids)

        # Find connected components (BFS)
        visited = set()
        components: List[List[int]] = []
        for start in [reference_index] + [i for i in range(n) if i != reference_index]:
            if start in visited:
                continue
            comp = []
            queue = [start]
            visited.add(start)
            while queue:
                curr = queue.pop(0)
                comp.append(curr)
                for nxt, _ in graph[curr]:
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append(nxt)
            components.append(comp)

        if len(components) > 1:
            disconnected = [c[0] for c in components[1:]]
            warnings.warn(
                f"Found {len(components)} disconnected overlap components (roots {disconnected} "
                f"not connected to reference grid {reference_index}); each component will be "
                f"globally leveled independently."
            )

        n_params = {0: 1, 1: 3, 2: 6}[polynomial_degree]
        results: List[Optional[Grid]] = [None] * n
        valid_masks = [g.get_valid_mask() for g in grids]

        # Precompute per-grid coordinate normalization (center & half-extent)
        norm_params = []
        for g in grids:
            xc = 0.5 * (g.xmin + g.xmax)
            yc = 0.5 * (g.ymin + g.ymax)
            xs = max(0.5 * (g.xmax - g.xmin), g.cellsize, 1e-10)
            ys = max(0.5 * (g.ymax - g.ymin), g.cellsize, 1e-10)
            norm_params.append((xc, yc, xs, ys))

        for comp in components:
            if len(comp) == 1:
                idx = comp[0]
                results[idx] = grids[idx].copy()
                continue

            pin_grid = reference_index if reference_index in comp else comp[0]
            free_grids = [idx for idx in comp if idx != pin_grid]
            local_col = {idx: k for k, idx in enumerate(free_grids)}
            n_vars = len(free_grids) * n_params

            # Accumulate normal equations (AtA x = Atb) directly for O(n_vars^2) memory
            AtA = np.zeros((n_vars, n_vars), dtype=np.float64)
            Atb = np.zeros(n_vars, dtype=np.float64)

            comp_set = set(comp)
            for i in comp:
                for j, _ in graph[i]:
                    if j <= i or j not in comp_set:
                        continue
                    ov = grids[i].get_overlap(grids[j])
                    if ov is None:
                        continue
                    r1, c1, r2, c2 = ov
                    vm = valid_masks[i][r1, c1] & valid_masks[j][r2, c2]
                    if not np.any(vm):
                        continue

                    d1 = grids[i].data[r1, c1][vm].astype(np.float64)
                    d2 = grids[j].data[r2, c2][vm].astype(np.float64)
                    diff = d1 - d2  # Want f_j - f_i ≈ d1 - d2

                    if polynomial_degree == 0:
                        val = float(np.median(diff)) if robust else float(np.mean(diff))
                        weight = float(len(diff))
                        ci = local_col.get(i)
                        cj = local_col.get(j)
                        # Equation: f_j - f_i = val, weighted by n_valid
                        if ci is not None:
                            AtA[ci, ci] += weight
                            Atb[ci] -= weight * val
                        if cj is not None:
                            AtA[cj, cj] += weight
                            Atb[cj] += weight * val
                        if ci is not None and cj is not None:
                            AtA[ci, cj] -= weight
                            AtA[cj, ci] -= weight
                    else:
                        rows, cols = np.mgrid[r1.start:r1.stop, c1.start:c1.stop]
                        x_pts = (grids[i].xmin + cols[vm] * grids[i].cellsize).astype(np.float64)
                        y_pts = (grids[i].ymax - rows[vm] * grids[i].cellsize).astype(np.float64)

                        n_pts = len(diff)
                        if robust and n_pts >= 5:
                            med = np.median(diff)
                            mad = np.median(np.abs(diff - med))
                            if mad > 1e-12:
                                keep = np.abs(diff - med) <= 3.5 * 1.4826 * mad
                                if np.sum(keep) >= n_params:
                                    x_pts = x_pts[keep]
                                    y_pts = y_pts[keep]
                                    diff = diff[keep]
                                    n_pts = len(diff)

                        # Uniformly subsample very large overlaps while preserving weight
                        pair_weight = 1.0
                        if n_pts > max_samples_per_overlap:
                            stride = max(1, n_pts // max_samples_per_overlap)
                            x_pts = x_pts[::stride]
                            y_pts = y_pts[::stride]
                            diff = diff[::stride]
                            pair_weight = float(n_pts) / float(len(diff))

                        xci, yci, xsi, ysi = norm_params[i]
                        xcj, ycj, xsj, ysj = norm_params[j]
                        Bi = GridAdjuster._build_design_matrix(
                            (x_pts - xci) / xsi, (y_pts - yci) / ysi, polynomial_degree
                        )
                        Bj = GridAdjuster._build_design_matrix(
                            (x_pts - xcj) / xsj, (y_pts - ycj) / ysj, polynomial_degree
                        )

                        ci = local_col.get(i)
                        cj = local_col.get(j)
                        if ci is not None:
                            si = slice(ci * n_params, (ci + 1) * n_params)
                            AtA[si, si] += pair_weight * (Bi.T @ Bi)
                            Atb[si] -= pair_weight * (Bi.T @ diff)
                        if cj is not None:
                            sj = slice(cj * n_params, (cj + 1) * n_params)
                            AtA[sj, sj] += pair_weight * (Bj.T @ Bj)
                            Atb[sj] += pair_weight * (Bj.T @ diff)
                        if ci is not None and cj is not None:
                            si = slice(ci * n_params, (ci + 1) * n_params)
                            sj = slice(cj * n_params, (cj + 1) * n_params)
                            cross = pair_weight * (Bi.T @ Bj)
                            AtA[si, sj] -= cross
                            AtA[sj, si] -= cross.T

            # Regularize higher-order slope/curvature terms (never the DC shift term)
            if polynomial_degree >= 1 and regularization > 0:
                for k in range(len(free_grids)):
                    base = k * n_params
                    for p_idx in range(1, n_params):
                        AtA[base + p_idx, base + p_idx] += regularization

            solution, _, _, _ = np.linalg.lstsq(AtA, Atb, rcond=1e-9)

            # Apply solved surfaces to each grid in the component
            results[pin_grid] = grids[pin_grid].copy()
            for idx in free_grids:
                k = local_col[idx]
                p_coeffs = solution[k * n_params:(k + 1) * n_params]
                if polynomial_degree == 0:
                    results[idx] = GridAdjuster.apply_dc_shift(grids[idx], float(p_coeffs[0]))
                else:
                    xc, yc, xs, ys = norm_params[idx]
                    packed = np.append(p_coeffs, [xc, yc, xs, ys])
                    results[idx] = GridAdjuster.apply_polynomial_correction(
                        grids[idx], packed, degree=polynomial_degree
                    )

        return [r for r in results if r is not None]
