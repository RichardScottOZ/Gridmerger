"""
Grid data structure and I/O operations.

This module provides the Grid class for representing gridded geophysical data,
along with readers and writers for multiple formats:
- ER Mapper (.ers)
- GeoTIFF (.tif, .tiff) - requires rasterio or GDAL
- ASCII Grid (.asc, .grd)
"""

import numpy as np
import os
from typing import Optional, Tuple, Dict, Any
import warnings


class Grid:
    """
    Represents a gridded geophysical dataset.
    
    Attributes:
        data (np.ndarray): 2D array of grid values
        nrows (int): Number of rows
        ncols (int): Number of columns
        xmin (float): Minimum X coordinate
        ymin (float): Minimum Y coordinate
        cellsize (float): Cell size (assumes square cells)
        nodata_value (float): Value representing no data/null
        metadata (dict): Additional metadata (projection, datum, etc.)
    """
    
    def __init__(self, data: np.ndarray, xmin: float, ymin: float, 
                 cellsize: float, nodata_value: float = -99999.0,
                 metadata: Optional[Dict[str, Any]] = None):
        """
        Initialize a Grid object.
        
        Args:
            data: 2D numpy array of grid values
            xmin: Minimum X coordinate (left edge)
            ymin: Minimum Y coordinate (bottom edge)
            cellsize: Size of each cell
            nodata_value: Value representing no data
            metadata: Additional metadata dictionary
        """
        self.data = np.asarray(data, dtype=np.float32)
        if self.data.ndim != 2:
            raise ValueError(f"Grid data must be a 2D array, got {self.data.ndim}D array with shape {self.data.shape}")
        if cellsize <= 0:
            raise ValueError(f"cellsize must be positive, got {cellsize}")
        self.nrows, self.ncols = self.data.shape
        self.xmin = float(xmin)
        self.ymin = float(ymin)
        self.cellsize = float(cellsize)
        self.nodata_value = float(nodata_value)
        self.metadata = metadata.copy() if metadata is not None else {}
        
    @property
    def xmax(self) -> float:
        """Maximum X coordinate (right edge)."""
        return self.xmin + self.ncols * self.cellsize
    
    @property
    def ymax(self) -> float:
        """Maximum Y coordinate (top edge)."""
        return self.ymin + self.nrows * self.cellsize
    
    @property
    def bounds(self) -> Tuple[float, float, float, float]:
        """Grid bounds as (xmin, ymin, xmax, ymax)."""
        return (self.xmin, self.ymin, self.xmax, self.ymax)
    
    @property
    def shape(self) -> Tuple[int, int]:
        """Grid shape as (nrows, ncols)."""
        return (self.nrows, self.ncols)
    
    def get_valid_data(self) -> np.ndarray:
        """
        Get valid (non-nodata) grid values.
        
        Returns:
            1D array of valid grid values
        """
        return self.data[self.get_valid_mask()]
    
    def get_valid_mask(self) -> np.ndarray:
        """
        Get boolean mask of valid data.
        
        Returns:
            2D boolean array (True for valid data, False for nodata)
        """
        if np.isnan(self.nodata_value):
            return np.isfinite(self.data)
        nodata_f32 = np.float32(self.nodata_value)
        return (self.data != nodata_f32) & np.isfinite(self.data)
    
    def copy(self) -> 'Grid':
        """
        Create a deep copy of the grid.
        
        Returns:
            New Grid object with copied data
        """
        return Grid(
            data=self.data.copy(),
            xmin=self.xmin,
            ymin=self.ymin,
            cellsize=self.cellsize,
            nodata_value=self.nodata_value,
            metadata=self.metadata.copy()
        )
    
    def get_overlap(self, other: 'Grid') -> Optional[Tuple[slice, slice, slice, slice]]:
        """
        Find overlap region with another grid.
        
        Args:
            other: Another Grid object
            
        Returns:
            Tuple of (self_row_slice, self_col_slice, other_row_slice, other_col_slice)
            or None if no overlap
        """
        # Check if grids have compatible cell sizes
        if not np.isclose(self.cellsize, other.cellsize, rtol=1e-5):
            raise ValueError("Grids must have the same cell size for overlap detection")
        
        # Find overlap bounds
        overlap_xmin = max(self.xmin, other.xmin)
        overlap_ymin = max(self.ymin, other.ymin)
        overlap_xmax = min(self.xmax, other.xmax)
        overlap_ymax = min(self.ymax, other.ymax)
        
        # Check if there's actual overlap
        if overlap_xmin >= overlap_xmax or overlap_ymin >= overlap_ymax:
            return None
        
        # Convert to pixel coordinates for self
        # Note: row 0 = topmost (ymax), so we measure rows from the top
        self_col_start = max(0, min(self.ncols, int(np.round((overlap_xmin - self.xmin) / self.cellsize))))
        self_col_end = max(0, min(self.ncols, int(np.round((overlap_xmax - self.xmin) / self.cellsize))))
        self_row_start = max(0, min(self.nrows, int(np.round((self.ymax - overlap_ymax) / self.cellsize))))
        self_row_end = max(0, min(self.nrows, int(np.round((self.ymax - overlap_ymin) / self.cellsize))))
        
        # Convert to pixel coordinates for other
        other_col_start = max(0, min(other.ncols, int(np.round((overlap_xmin - other.xmin) / other.cellsize))))
        other_col_end = max(0, min(other.ncols, int(np.round((overlap_xmax - other.xmin) / other.cellsize))))
        other_row_start = max(0, min(other.nrows, int(np.round((other.ymax - overlap_ymax) / other.cellsize))))
        other_row_end = max(0, min(other.nrows, int(np.round((other.ymax - overlap_ymin) / other.cellsize))))
        
        # Ensure identical slice shapes even when grid origins have sub-pixel offsets
        overlap_nrows = min(self_row_end - self_row_start, other_row_end - other_row_start)
        overlap_ncols = min(self_col_end - self_col_start, other_col_end - other_col_start)
        
        if overlap_nrows <= 0 or overlap_ncols <= 0:
            return None
        
        return (
            slice(self_row_start, self_row_start + overlap_nrows),
            slice(self_col_start, self_col_start + overlap_ncols),
            slice(other_row_start, other_row_start + overlap_nrows),
            slice(other_col_start, other_col_start + overlap_ncols)
        )
    
    @staticmethod
    def _parse_ers_header(filepath: str) -> Tuple[Dict[str, str], Dict[str, str]]:
        """
        Parse an ER Mapper (.ers) header file supporting both nested blocks and
        legacy flat key=value headers.

        Returns:
            Tuple of (dotted_header, flat_header) dictionaries with quotes stripped.
        """
        dotted: Dict[str, str] = {}
        flat: Dict[str, str] = {}
        block_stack = []

        with open(filepath, 'r') as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' in line:
                    key, value = line.split('=', 1)
                    key = key.strip()
                    value = value.strip()
                    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                        value = value[1:-1]
                    full_key = '.'.join(block_stack + [key]) if block_stack else key
                    dotted[full_key] = value
                    # Strip leading DatasetHeader. prefix for convenience
                    if full_key.startswith('DatasetHeader.'):
                        dotted[full_key[len('DatasetHeader.'):]] = value
                    flat[key] = value
                else:
                    parts = line.split()
                    if len(parts) == 2 and parts[1].lower() == 'begin':
                        block_stack.append(parts[0])
                    elif len(parts) == 2 and parts[1].lower() == 'end':
                        if block_stack and block_stack[-1] == parts[0]:
                            block_stack.pop()
                        elif block_stack:
                            block_stack.pop()

        return dotted, flat

    @staticmethod
    def _ers_get(dotted: Dict[str, str], flat: Dict[str, str],
                 keys: Tuple[str, ...], default: Any = None) -> Any:
        """Look up the first matching key from dotted or flat ERS header dicts."""
        for k in keys:
            if k in dotted:
                return dotted[k]
            if k in flat:
                return flat[k]
        return default

    @staticmethod
    def read_ers(filepath: str) -> 'Grid':
        """
        Read an ER Mapper (.ers) format grid.
        
        Supports both standard nested ER Mapper headers (with CellInfo,
        RegistrationCoord, CoordinateSpace blocks and MSB/LSB byte order) and
        legacy flat headers.
        
        Args:
            filepath: Path to .ers header file
            
        Returns:
            Grid object
        """
        dotted, flat = Grid._parse_ers_header(filepath)

        # Parse essential parameters
        nrows = int(Grid._ers_get(dotted, flat, ('RasterInfo.NrOfLines', 'NrOfLines'), 0))
        ncols = int(Grid._ers_get(dotted, flat, ('RasterInfo.NrOfCellsPerLine', 'NrOfCellsPerLine'), 0))
        cellsize_x = float(Grid._ers_get(
            dotted, flat,
            ('RasterInfo.CellInfo.Xdimension', 'CellInfo.Xdimension', 'Xdimension', 'RasterInfo.CellSize', 'CellSize'),
            1.0
        ))
        cellsize_y = float(Grid._ers_get(
            dotted, flat,
            ('RasterInfo.CellInfo.Ydimension', 'CellInfo.Ydimension', 'Ydimension', 'RasterInfo.CellSize', 'CellSize'),
            cellsize_x
        ))
        if not np.isclose(cellsize_x, cellsize_y, rtol=1e-3):
            warnings.warn(
                f"ERS grid has non-square cells (Xdimension={cellsize_x}, Ydimension={cellsize_y}). "
                f"Using Xdimension={cellsize_x}."
            )
        cellsize = cellsize_x

        # Registration coordinates (top-left corner in ER Mapper)
        reg_x = float(Grid._ers_get(
            dotted, flat,
            ('RasterInfo.RegistrationCell.X', 'RegistrationCell.X', 'RasterInfo.RegistrationCellX', 'RegistrationCellX'),
            0.0
        ))
        reg_y = float(Grid._ers_get(
            dotted, flat,
            ('RasterInfo.RegistrationCell.Y', 'RegistrationCell.Y', 'RasterInfo.RegistrationCellY', 'RegistrationCellY'),
            0.0
        ))
        reg_coord_x = float(Grid._ers_get(
            dotted, flat,
            ('RasterInfo.RegistrationCoord.Eastings', 'RegistrationCoord.Eastings', 'Eastings',
             'RasterInfo.RegistrationCoord.Longitude', 'RasterInfo.RegistrationCoordX', 'RegistrationCoordX'),
            0.0
        ))
        reg_coord_y = float(Grid._ers_get(
            dotted, flat,
            ('RasterInfo.RegistrationCoord.Northings', 'RegistrationCoord.Northings', 'Northings',
             'RasterInfo.RegistrationCoord.Latitude', 'RasterInfo.RegistrationCoordY', 'RegistrationCoordY'),
            0.0
        ))

        # Calculate xmin, ymin (bottom-left corner)
        # RegistrationCellY counts downward from row 0 (ymax), so row 0 is at reg_coord_y + reg_y * cellsize
        xmin = reg_coord_x - reg_x * cellsize
        ymax = reg_coord_y + reg_y * cellsize
        ymin = ymax - nrows * cellsize

        # Null value
        nodata_raw = Grid._ers_get(dotted, flat, ('RasterInfo.NullCellValue', 'NullCellValue'), -99999.0)
        nodata_value = float(nodata_raw)

        # Data/Cell type and byte order
        cell_type = Grid._ers_get(dotted, flat, ('RasterInfo.CellType', 'CellType', 'DataType'), 'IEEE4ByteReal')
        byte_order = Grid._ers_get(dotted, flat, ('ByteOrder',), 'LSBFirst')
        endian = '>' if byte_order.lower() == 'msbfirst' else '<'

        cell_type_map = {
            'IEEE4ByteReal': 'f4',
            'IEEE8ByteReal': 'f8',
            'Unsigned8BitInteger': 'u1',
            'Signed8BitInteger': 'i1',
            'Unsigned16BitInteger': 'u2',
            'Signed16BitInteger': 'i2',
            'Unsigned32BitInteger': 'u4',
            'Signed32BitInteger': 'i4',
        }
        base_dtype = cell_type_map.get(cell_type, 'f4')
        dtype = np.dtype((endian + base_dtype) if base_dtype[1] != '1' else base_dtype)

        # Binary data file (strip only the trailing extension)
        base_path, _ = os.path.splitext(filepath)
        data_file = base_path
        if not os.path.exists(data_file):
            for ext in ['', '.raw', '.bil', '.dat']:
                candidate = base_path + ext
                if os.path.exists(candidate):
                    data_file = candidate
                    break

        data = np.fromfile(data_file, dtype=dtype)
        expected_size = nrows * ncols
        if data.size != expected_size:
            raise ValueError(
                f"ERS binary data size ({data.size}) does not match header dimensions "
                f"({nrows}x{ncols} = {expected_size}) for {data_file}"
            )
        data = data.reshape((nrows, ncols)).astype(np.float32)

        # Store metadata
        metadata: Dict[str, Any] = {
            'projection': Grid._ers_get(dotted, flat, ('CoordinateSpace.Projection', 'Projection'), 'GEODETIC'),
            'datum': Grid._ers_get(dotted, flat, ('CoordinateSpace.Datum', 'Datum'), 'WGS84'),
            'units': Grid._ers_get(dotted, flat, ('CoordinateSpace.CoordinateType', 'CoordinateType'), 'EN'),
            'header': flat
        }

        # Preserve CRS if stored in header
        crs_value = Grid._ers_get(dotted, flat, ('CoordinateSpace.CRS', 'CRS'), None)
        if crs_value:
            metadata['crs'] = crs_value

        return Grid(data, xmin, ymin, cellsize, nodata_value, metadata)
    
    def write_ers(self, filepath: str):
        """
        Write grid to ER Mapper (.ers) format.
        
        Writes a standards-compliant nested ER Mapper header readable by GDAL,
        QGIS, Oasis montaj, and GridMerge.
        
        Args:
            filepath: Path for output .ers header file
        """
        # Ensure .ers extension (case-insensitive check)
        if os.path.splitext(filepath)[1].lower() != '.ers':
            filepath += '.ers'
        
        # Binary data file (same path without .ers extension)
        data_file = os.path.splitext(filepath)[0]
        
        # Write binary data in little-endian IEEE 4-byte float (matching ByteOrder = LSBFirst)
        self.data.astype('<f4').tofile(data_file)
        
        # Top-left corner registration point (cell 0, 0)
        reg_coord_x = self.xmin
        reg_coord_y = self.ymax
        
        datum = self.metadata.get('datum', 'WGS84')
        projection = self.metadata.get('projection', 'GEODETIC')
        units = self.metadata.get('units', 'EN')
        crs_value = self.metadata.get('crs', None)
        
        # Write standard ER Mapper nested header file
        with open(filepath, 'w') as f:
            f.write("DatasetHeader Begin\n")
            f.write("\tVersion\t\t= \"6.0\"\n")
            f.write(f"\tName\t\t= \"{os.path.basename(filepath)}\"\n")
            f.write("\tDatasetType\t= ERStorage\n")
            f.write("\tDataType\t= Raster\n")
            f.write("\tByteOrder\t= LSBFirst\n")
            f.write("\tCoordinateSpace Begin\n")
            f.write(f"\t\tDatum\t\t= \"{datum}\"\n")
            f.write(f"\t\tProjection\t= \"{projection}\"\n")
            f.write(f"\t\tCoordinateType\t= {units}\n")
            f.write("\t\tRotation\t= 0:0:0.0\n")
            if crs_value:
                f.write(f"\t\tCRS\t\t= \"{crs_value}\"\n")
            f.write("\tCoordinateSpace End\n")
            f.write("\tRasterInfo Begin\n")
            f.write("\t\tCellType\t= IEEE4ByteReal\n")
            f.write(f"\t\tNullCellValue\t= {self.nodata_value}\n")
            f.write("\t\tCellInfo Begin\n")
            f.write(f"\t\t\tXdimension\t= {self.cellsize}\n")
            f.write(f"\t\t\tYdimension\t= {self.cellsize}\n")
            f.write("\t\tCellInfo End\n")
            f.write(f"\t\tNrOfLines\t= {self.nrows}\n")
            f.write(f"\t\tNrOfCellsPerLine = {self.ncols}\n")
            f.write("\t\tRegistrationCoord Begin\n")
            f.write(f"\t\t\tEastings\t= {reg_coord_x}\n")
            f.write(f"\t\t\tNorthings\t= {reg_coord_y}\n")
            f.write("\t\tRegistrationCoord End\n")
            f.write("\t\tNrOfBands\t= 1\n")
            f.write("\tRasterInfo End\n")
            f.write("DatasetHeader End\n")
    
    @staticmethod
    def read_ascii(filepath: str) -> 'Grid':
        """
        Read an ASCII Grid (.asc, .grd) format grid.
        
        Args:
            filepath: Path to ASCII grid file
            
        Returns:
            Grid object
        """
        header = {}
        skip_lines = 0
        
        # Read header (track physical lines so blank/comment lines don't desync skiprows)
        with open(filepath, 'r') as f:
            for line_idx, raw_line in enumerate(f):
                line = raw_line.strip()
                if not line or line.startswith('#'):
                    skip_lines = line_idx + 1
                    continue
                parts = line.split()
                if len(parts) == 2:
                    key = parts[0].lower()
                    if key in ['ncols', 'nrows', 'xllcorner', 'yllcorner', 
                              'xllcenter', 'yllcenter', 'cellsize', 'nodata_value']:
                        try:
                            header[key] = int(parts[1])
                        except ValueError:
                            try:
                                header[key] = float(parts[1])
                            except ValueError:
                                break
                        skip_lines = line_idx + 1
                    else:
                        break
                else:
                    break
        
        # Parse header
        ncols = int(header.get('ncols', 0))
        nrows = int(header.get('nrows', 0))
        cellsize = float(header.get('cellsize', 1.0))
        nodata_value = float(header.get('nodata_value', -9999.0))
        
        # Determine lower-left corner (can be corner or center)
        if 'xllcorner' in header:
            xmin = float(header['xllcorner'])
            ymin = float(header['yllcorner'])
        elif 'xllcenter' in header:
            xmin = float(header['xllcenter']) - cellsize / 2
            ymin = float(header['yllcenter']) - cellsize / 2
        else:
            xmin = 0.0
            ymin = 0.0
        
        # Read data (ndmin=2 handles single-row or single-column grids)
        data = np.loadtxt(filepath, skiprows=skip_lines, dtype=np.float32, ndmin=2)
        if data.shape == (ncols, nrows) and (nrows == 1 or ncols == 1):
            data = data.reshape((nrows, ncols))
        
        if data.shape != (nrows, ncols):
            raise ValueError(f"Data shape {data.shape} does not match header ({nrows}, {ncols})")
        
        metadata: Dict[str, Any] = {}
        prj_path = os.path.splitext(filepath)[0] + '.prj'
        if os.path.exists(prj_path):
            with open(prj_path, 'r') as prj_f:
                wkt = prj_f.read().strip()
                if wkt:
                    metadata['crs'] = wkt
                    metadata['projection'] = wkt
        
        return Grid(data, xmin, ymin, cellsize, nodata_value, metadata)
    
    def write_ascii(self, filepath: str):
        """
        Write grid to ASCII Grid (.asc) format.
        
        Args:
            filepath: Path for output ASCII grid file
        """
        with open(filepath, 'w') as f:
            f.write(f"ncols {self.ncols}\n")
            f.write(f"nrows {self.nrows}\n")
            f.write(f"xllcorner {self.xmin}\n")
            f.write(f"yllcorner {self.ymin}\n")
            f.write(f"cellsize {self.cellsize}\n")
            f.write(f"NODATA_value {self.nodata_value}\n")
            
            # Write data with 7 significant digits (full float32 precision across scales)
            np.savetxt(f, self.data, fmt='%.7g')
    
    @staticmethod
    def read_geotiff(filepath: str) -> 'Grid':
        """
        Read a GeoTIFF (.tif, .tiff) format grid.
        
        Requires rasterio or GDAL to be installed.
        
        Args:
            filepath: Path to GeoTIFF file
            
        Returns:
            Grid object
        """
        try:
            import rasterio
            
            with rasterio.open(filepath) as src:
                data = src.read(1).astype(np.float32)
                transform = src.transform
                nodata_value = src.nodata if src.nodata is not None else -99999.0
                
                if transform.b != 0 or transform.d != 0:
                    warnings.warn(
                        f"GeoTIFF {filepath} has a rotated affine transform; "
                        "Grid represents axis-aligned rasters only."
                    )
                
                cellsize_x = abs(float(transform.a))
                cellsize_y = abs(float(transform.e))
                if not np.isclose(cellsize_x, cellsize_y, rtol=1e-3):
                    warnings.warn(
                        f"GeoTIFF {filepath} has non-square pixels "
                        f"({cellsize_x} x {cellsize_y}). Using x pixel size ({cellsize_x})."
                    )
                cellsize = cellsize_x
                
                nrows, ncols = data.shape
                xmin = float(transform.c)
                if transform.e > 0:
                    # South-up raster: flip to north-up (row 0 = ymax)
                    ymin = float(transform.f)
                    data = data[::-1, :].copy()
                else:
                    ymax = float(transform.f)
                    ymin = ymax - nrows * cellsize
                
                crs_str = src.crs.to_string() if src.crs else None
                metadata: Dict[str, Any] = {
                    'projection': crs_str if crs_str else 'GEODETIC',
                    'datum': 'WGS84',
                }
                if crs_str:
                    metadata['crs'] = crs_str
                
                return Grid(data, xmin, ymin, cellsize, nodata_value, metadata)
                
        except ImportError:
            # Try GDAL as fallback
            try:
                from osgeo import gdal
                
                ds = gdal.Open(filepath)
                if ds is None:
                    raise ValueError(f"Could not open {filepath}")
                
                band = ds.GetRasterBand(1)
                data = band.ReadAsArray().astype(np.float32)
                nodata_value = band.GetNoDataValue()
                if nodata_value is None:
                    nodata_value = -99999.0
                
                geotransform = ds.GetGeoTransform()
                if geotransform[2] != 0 or geotransform[4] != 0:
                    warnings.warn(
                        f"GeoTIFF {filepath} has a rotated geotransform; "
                        "Grid represents axis-aligned rasters only."
                    )
                cellsize_x = abs(float(geotransform[1]))
                cellsize_y = abs(float(geotransform[5]))
                if not np.isclose(cellsize_x, cellsize_y, rtol=1e-3):
                    warnings.warn(
                        f"GeoTIFF {filepath} has non-square pixels "
                        f"({cellsize_x} x {cellsize_y}). Using x pixel size ({cellsize_x})."
                    )
                cellsize = cellsize_x
                
                nrows, ncols = data.shape
                xmin = float(geotransform[0])
                if geotransform[5] > 0:
                    ymin = float(geotransform[3])
                    data = data[::-1, :].copy()
                else:
                    ymax = float(geotransform[3])
                    ymin = ymax - nrows * cellsize
                
                # Get projection
                proj = ds.GetProjection()
                metadata = {
                    'projection': proj if proj else 'GEODETIC',
                    'datum': 'WGS84'
                }
                if proj:
                    metadata['crs'] = proj
                
                ds = None  # Close dataset
                
                return Grid(data, xmin, ymin, cellsize, nodata_value, metadata)
                
            except ImportError:
                raise ImportError(
                    "GeoTIFF support requires either 'rasterio' or 'gdal' package. "
                    "Install with: pip install rasterio"
                )
    
    def write_geotiff(self, filepath: str, compress: Optional[str] = 'deflate'):
        """
        Write grid to GeoTIFF (.tif) format.
        
        Requires rasterio or GDAL to be installed.
        
        Args:
            filepath: Path for output GeoTIFF file
            compress: Optional GeoTIFF compression ('deflate', 'lzw', or None)
        """
        try:
            import rasterio
            from rasterio.transform import Affine
            from rasterio.crs import CRS
            
            # Create transform
            transform = Affine.translation(self.xmin, self.ymax) * Affine.scale(self.cellsize, -self.cellsize)
            
            # Determine CRS
            crs = None
            raw_crs = self.metadata.get('crs', None)
            if raw_crs is not None:
                crs = raw_crs if isinstance(raw_crs, CRS) else CRS.from_user_input(raw_crs)
            elif 'projection' in self.metadata and self.metadata['projection'] not in (None, '', 'GEODETIC'):
                try:
                    crs = CRS.from_user_input(self.metadata['projection'])
                except Exception:
                    crs = CRS.from_epsg(4326)
            else:
                crs = CRS.from_epsg(4326)
            
            profile = dict(
                driver='GTiff',
                height=self.nrows,
                width=self.ncols,
                count=1,
                dtype=self.data.dtype,
                crs=crs,
                transform=transform,
                nodata=self.nodata_value,
            )
            if compress:
                profile['compress'] = compress
            
            # Write file
            with rasterio.open(filepath, 'w', **profile) as dst:
                dst.write(self.data, 1)
                
        except ImportError:
            # Try GDAL as fallback
            try:
                from osgeo import gdal, osr
                
                driver = gdal.GetDriverByName('GTiff')
                options = [f'COMPRESS={compress.upper()}'] if compress else []
                ds = driver.Create(filepath, self.ncols, self.nrows, 1, gdal.GDT_Float32, options)
                
                # Set geotransform
                geotransform = (self.xmin, self.cellsize, 0, self.ymax, 0, -self.cellsize)
                ds.SetGeoTransform(geotransform)
                
                # Set projection
                srs = osr.SpatialReference()
                raw_crs = self.metadata.get('crs') or self.metadata.get('projection')
                if raw_crs and raw_crs != 'GEODETIC':
                    err = srs.SetFromUserInput(str(raw_crs))
                    if err != 0:
                        srs.ImportFromEPSG(4326)
                else:
                    srs.ImportFromEPSG(4326)
                ds.SetProjection(srs.ExportToWkt())
                
                # Write data
                band = ds.GetRasterBand(1)
                band.WriteArray(self.data)
                band.SetNoDataValue(self.nodata_value)
                
                ds.FlushCache()
                ds = None
                
            except ImportError:
                raise ImportError(
                    "GeoTIFF support requires either 'rasterio' or 'gdal' package. "
                    "Install with: pip install rasterio"
                )
    
    def to_xarray(self, crs: Optional[str] = None):
        """
        Convert Grid to xarray DataArray with rioxarray spatial extensions.
        
        Requires: xarray, rioxarray
        
        Args:
            crs: Coordinate reference system (e.g., 'EPSG:4326', 'EPSG:32755')
                 If None, uses metadata['crs'] if available
        
        Returns:
            xarray.DataArray with spatial metadata
        """
        try:
            import xarray as xr
            import rioxarray  # noqa: F401
        except ImportError:
            raise ImportError(
                "xarray and rioxarray are required for this functionality. "
                "Install with: pip install xarray rioxarray"
            )
        
        # Use provided CRS or metadata CRS
        if crs is None:
            crs = self.metadata.get('crs', None)
        
        # Create exact-length coordinate arrays (cell centers)
        x_coords = self.xmin + (np.arange(self.ncols, dtype=np.float64) + 0.5) * self.cellsize
        y_coords = self.ymax - (np.arange(self.nrows, dtype=np.float64) + 0.5) * self.cellsize
        
        # Create DataArray
        da = xr.DataArray(
            self.data,
            coords={
                'y': y_coords,
                'x': x_coords
            },
            dims=['y', 'x'],
            attrs={
                'nodata': self.nodata_value,
                **self.metadata
            }
        )
        
        # Always write nodata; add CRS if provided
        da = da.rio.write_nodata(self.nodata_value)
        if crs:
            da = da.rio.write_crs(crs)
        
        return da
    
    @staticmethod
    def from_xarray(da, nodata_value: Optional[float] = None, 
                   metadata: Optional[Dict[str, Any]] = None):
        """
        Create Grid from xarray DataArray.
        
        Args:
            da: xarray.DataArray with x, y coordinates
            nodata_value: Override nodata value (uses da.rio.nodata if None)
            metadata: Additional metadata (merged with CRS from da)
        
        Returns:
            Grid object
        """
        try:
            import rioxarray  # noqa: F401
        except ImportError:
            raise ImportError(
                "rioxarray is required for this functionality. "
                "Install with: pip install rioxarray"
            )
        
        # Extract data and ensure north-up orientation (row 0 = ymax)
        data = np.asarray(da.values)
        
        # Extract coordinates
        y = da.y.values
        x = da.x.values
        
        # Calculate cellsize and bounds
        if len(x) < 2 or len(y) < 2:
            raise ValueError(
                "DataArray must have at least 2 pixels in each dimension. "
                "Single-pixel grids are not supported for geophysical data."
            )
        
        if y[0] < y[-1]:
            # South-up DataArray: flip vertically so row 0 corresponds to ymax
            data = data[::-1, :].copy()
        if x[0] > x[-1]:
            data = data[:, ::-1].copy()
        
        cellsize_x = abs(float(x[1] - x[0]))
        cellsize_y = abs(float(y[1] - y[0]))
        if not np.isclose(cellsize_x, cellsize_y, rtol=1e-3):
            warnings.warn(
                f"DataArray has non-square pixels (dx={cellsize_x}, dy={cellsize_y}). "
                "Using average cellsize; bounds may be approximate."
            )
        cellsize = (cellsize_x + cellsize_y) / 2  # Average if slightly different
        
        xmin = float(x.min() - cellsize_x / 2)
        ymin = float(y.min() - cellsize_y / 2)
        
        # Get nodata value
        if nodata_value is None:
            try:
                nodata_value = float(da.rio.nodata)
            except (AttributeError, TypeError):
                nodata_value = da.attrs.get('nodata', -99999.0)
        
        # Extract CRS and metadata
        grid_metadata = metadata.copy() if metadata else {}
        try:
            crs = da.rio.crs
            if crs:
                grid_metadata['crs'] = str(crs)
        except AttributeError:
            pass
        
        # Merge any existing attributes
        for key, value in da.attrs.items():
            if key not in grid_metadata and key != 'nodata':
                grid_metadata[key] = value
        
        return Grid(
            data=data,
            xmin=xmin,
            ymin=ymin,
            cellsize=cellsize,
            nodata_value=nodata_value,
            metadata=grid_metadata
        )
    
    def resample(self, target_cellsize: float, method: str = 'bilinear') -> 'Grid':
        """
        Resample grid to a different resolution using rioxarray.
        
        Requires: xarray, rioxarray
        
        Args:
            target_cellsize: Target cell size (resolution)
            method: Resampling method ('bilinear', 'cubic', 'nearest', 'average')
        
        Returns:
            New Grid object at target resolution
        """
        try:
            import rioxarray  # noqa: F401
        except ImportError:
            raise ImportError(
                "xarray and rioxarray are required for resampling. "
                "Install with: pip install xarray rioxarray"
            )
        
        # Convert to xarray
        da = self.to_xarray()
        
        # Check if CRS is available for resampling
        if not da.rio.crs:
            warnings.warn(
                "Grid does not have a CRS defined. Assuming EPSG:4326 for resampling. "
                "Set metadata['crs'] for accurate results.",
                UserWarning
            )
        
        # Calculate new dimensions
        new_width = int(np.round((self.xmax - self.xmin) / target_cellsize))
        new_height = int(np.round((self.ymax - self.ymin) / target_cellsize))
        
        # Resample using rioxarray
        da_resampled = da.rio.reproject(
            da.rio.crs if da.rio.crs else 'EPSG:4326',
            shape=(new_height, new_width),
            resampling=self._get_rasterio_resampling(method),
            nodata=self.nodata_value
        )
        
        # Convert back to Grid
        return Grid.from_xarray(da_resampled, nodata_value=self.nodata_value)
    
    def reproject(self, target_crs: str, method: str = 'bilinear',
                  target_cellsize: Optional[float] = None) -> 'Grid':
        """
        Reproject grid to a different coordinate reference system using rioxarray.
        
        Preserves this grid's full spatial extent in the target CRS.
        
        Requires: xarray, rioxarray
        
        Args:
            target_crs: Target CRS (e.g., 'EPSG:4326', 'EPSG:32755')
            method: Resampling method ('bilinear', 'cubic', 'nearest', 'average')
            target_cellsize: Optional target resolution in target CRS units
        
        Returns:
            New Grid object in target CRS
        """
        try:
            import rioxarray  # noqa: F401
        except ImportError:
            raise ImportError(
                "xarray and rioxarray are required for reprojection. "
                "Install with: pip install xarray rioxarray"
            )
        
        # Convert to xarray
        da = self.to_xarray()
        
        if not da.rio.crs:
            raise ValueError(
                "Grid must have a CRS defined for reprojection. "
                "Set metadata['crs'] or use to_xarray(crs='EPSG:XXXX')"
            )
        
        reproj_kwargs: Dict[str, Any] = {
            'resampling': self._get_rasterio_resampling(method),
            'nodata': self.nodata_value,
        }
        if target_cellsize is not None:
            reproj_kwargs['resolution'] = target_cellsize
        
        # Reproject using rioxarray
        da_reprojected = da.rio.reproject(target_crs, **reproj_kwargs)
        
        # Convert back to Grid
        return Grid.from_xarray(da_reprojected, nodata_value=self.nodata_value)
    
    def align_to(self, reference: 'Grid', method: str = 'bilinear') -> 'Grid':
        """
        Reproject and resample this grid to match a reference grid's CRS,
        resolution, and pixel-grid alignment while PRESERVING this grid's own
        spatial extent (unlike ``match_grid``, which clips to the reference
        grid's bounding box).
        
        Use this method when preparing multiple surveys for mosaicking/merging.
        
        Requires: xarray, rioxarray, rasterio
        
        Args:
            reference: Reference Grid defining target CRS, cellsize, and pixel alignment
            method: Resampling method ('bilinear', 'cubic', 'nearest', 'average')
            
        Returns:
            New Grid aligned to ``reference``'s CRS/resolution/pixel grid while
            retaining this grid's full coverage.
        """
        try:
            import rioxarray  # noqa: F401
            from rasterio.transform import Affine
            from rasterio.warp import transform_bounds
        except ImportError:
            raise ImportError(
                "xarray, rioxarray, and rasterio are required for grid alignment. "
                "Install with: pip install xarray rioxarray rasterio"
            )
        
        da_source = self.to_xarray()
        da_reference = reference.to_xarray()
        
        src_crs = da_source.rio.crs
        dst_crs = da_reference.rio.crs
        
        if not src_crs and dst_crs:
            da_source = da_source.rio.write_crs(dst_crs)
            src_crs = dst_crs
        elif not dst_crs and src_crs:
            dst_crs = src_crs
        elif not src_crs and not dst_crs:
            # Neither grid has a CRS; use a dummy CRS for resolution/alignment resampling
            da_source = da_source.rio.write_crs('EPSG:3857')
            src_crs = da_source.rio.crs
            dst_crs = src_crs
        
        # Compute this grid's bounding box in the target CRS
        if src_crs != dst_crs:
            b_xmin, b_ymin, b_xmax, b_ymax = transform_bounds(
                src_crs, dst_crs, self.xmin, self.ymin, self.xmax, self.ymax
            )
        else:
            b_xmin, b_ymin, b_xmax, b_ymax = self.bounds
        
        # Snap bounding box to reference grid's pixel lattice so there are zero sub-pixel offsets
        cs = reference.cellsize
        snapped_xmin = reference.xmin + np.floor((b_xmin - reference.xmin) / cs + 1e-9) * cs
        snapped_xmax = reference.xmin + np.ceil((b_xmax - reference.xmin) / cs - 1e-9) * cs
        snapped_ymin = reference.ymin + np.floor((b_ymin - reference.ymin) / cs + 1e-9) * cs
        snapped_ymax = reference.ymin + np.ceil((b_ymax - reference.ymin) / cs - 1e-9) * cs
        
        ncols = max(2, int(np.round((snapped_xmax - snapped_xmin) / cs)))
        nrows = max(2, int(np.round((snapped_ymax - snapped_ymin) / cs)))
        
        dst_transform = Affine.translation(snapped_xmin, snapped_ymax) * Affine.scale(cs, -cs)
        
        da_aligned = da_source.rio.reproject(
            dst_crs,
            shape=(nrows, ncols),
            transform=dst_transform,
            resampling=self._get_rasterio_resampling(method),
            nodata=self.nodata_value
        )
        
        result = Grid.from_xarray(da_aligned, nodata_value=self.nodata_value)
        if not reference.metadata.get('crs') and not self.metadata.get('crs'):
            result.metadata.pop('crs', None)
        return result
    
    def match_grid(self, reference: 'Grid', method: str = 'bilinear') -> 'Grid':
        """
        Resample, reproject, and clip this grid to match a reference grid's
        exact resolution, CRS, and bounding box.
        
        Note:
            This clips the grid to ``reference``'s bounding box. To align grids
            for mosaicking without cropping data outside the reference extent,
            use :meth:`align_to` instead.
        
        Requires: xarray, rioxarray
        
        Args:
            reference: Reference Grid to match
            method: Resampling method ('bilinear', 'cubic', 'nearest', 'average')
        
        Returns:
            New Grid object matching reference grid's spatial properties and extent
        """
        try:
            import rioxarray  # noqa: F401
        except ImportError:
            raise ImportError(
                "xarray and rioxarray are required for grid matching. "
                "Install with: pip install xarray rioxarray"
            )
        
        # Convert both grids to xarray
        da_source = self.to_xarray()
        da_reference = reference.to_xarray()
        
        # Check if source has CRS
        if not da_source.rio.crs:
            # Assume same CRS as reference if not specified
            if da_reference.rio.crs:
                da_source = da_source.rio.write_crs(da_reference.rio.crs)
        
        # Reproject to match reference
        da_matched = da_source.rio.reproject_match(
            da_reference,
            resampling=self._get_rasterio_resampling(method),
            nodata=self.nodata_value
        )
        
        # Convert back to Grid
        return Grid.from_xarray(da_matched, nodata_value=self.nodata_value)
    
    @staticmethod
    def _get_rasterio_resampling(method: str):
        """
        Convert method string to rasterio Resampling enum.
        
        Args:
            method: Method name string
        
        Returns:
            rasterio.enums.Resampling value
        """
        try:
            from rasterio.enums import Resampling
        except ImportError:
            raise ImportError(
                "rasterio is required for resampling. "
                "Install with: pip install rasterio"
            )
        
        method_map = {
            'nearest': Resampling.nearest,
            'bilinear': Resampling.bilinear,
            'cubic': Resampling.cubic,
            'cubic_spline': Resampling.cubic_spline,
            'lanczos': Resampling.lanczos,
            'average': Resampling.average,
            'mode': Resampling.mode,
            'max': Resampling.max,
            'min': Resampling.min,
            'med': Resampling.med,
            'q1': Resampling.q1,
            'q3': Resampling.q3,
        }
        
        if method not in method_map:
            raise ValueError(
                f"Unknown resampling method: {method}. "
                f"Available methods: {list(method_map.keys())}"
            )
        
        return method_map[method]
    
    @staticmethod
    def detect_format(filepath: str) -> str:
        """
        Detect grid format from file extension.
        
        Args:
            filepath: Path to grid file
            
        Returns:
            Format string: 'ers', 'geotiff', or 'ascii'
        """
        ext = os.path.splitext(filepath)[1].lower()
        
        if ext == '.ers':
            return 'ers'
        elif ext in ['.tif', '.tiff']:
            return 'geotiff'
        elif ext in ['.asc', '.grd']:
            return 'ascii'
        else:
            # Try to guess from content
            if os.path.exists(filepath):
                with open(filepath, 'rb') as f:
                    magic = f.read(4)
                    if magic[:2] == b'II' or magic[:2] == b'MM':
                        return 'geotiff'
            
            # Default to ASCII if text file
            return 'ascii'
    
    @staticmethod
    def read_header(filepath: str, format: Optional[str] = None) -> Dict[str, Any]:
        """
        Read lightweight metadata from a grid file without loading pixel data
        into memory (where supported by the format).
        
        Args:
            filepath: Path to grid file
            format: Format string ('ers', 'geotiff', 'ascii') or None for auto-detect
            
        Returns:
            Dictionary with keys: format, nrows, ncols, cellsize, bounds,
            nodata, crs, size_mb (estimated uncompressed float32 array size).
        """
        if format is None:
            format = Grid.detect_format(filepath)
        format = format.lower()

        if format == 'ers':
            dotted, flat = Grid._parse_ers_header(filepath)
            nrows = int(Grid._ers_get(dotted, flat, ('RasterInfo.NrOfLines', 'NrOfLines'), 0))
            ncols = int(Grid._ers_get(dotted, flat, ('RasterInfo.NrOfCellsPerLine', 'NrOfCellsPerLine'), 0))
            cellsize = float(Grid._ers_get(
                dotted, flat,
                ('RasterInfo.CellInfo.Xdimension', 'CellInfo.Xdimension', 'Xdimension', 'RasterInfo.CellSize', 'CellSize'),
                1.0
            ))
            reg_x = float(Grid._ers_get(
                dotted, flat,
                ('RasterInfo.RegistrationCell.X', 'RegistrationCell.X', 'RasterInfo.RegistrationCellX', 'RegistrationCellX'),
                0.0
            ))
            reg_y = float(Grid._ers_get(
                dotted, flat,
                ('RasterInfo.RegistrationCell.Y', 'RegistrationCell.Y', 'RasterInfo.RegistrationCellY', 'RegistrationCellY'),
                0.0
            ))
            reg_coord_x = float(Grid._ers_get(
                dotted, flat,
                ('RasterInfo.RegistrationCoord.Eastings', 'RegistrationCoord.Eastings', 'Eastings',
                 'RasterInfo.RegistrationCoord.Longitude', 'RasterInfo.RegistrationCoordX', 'RegistrationCoordX'),
                0.0
            ))
            reg_coord_y = float(Grid._ers_get(
                dotted, flat,
                ('RasterInfo.RegistrationCoord.Northings', 'RegistrationCoord.Northings', 'Northings',
                 'RasterInfo.RegistrationCoord.Latitude', 'RasterInfo.RegistrationCoordY', 'RegistrationCoordY'),
                0.0
            ))
            xmin = reg_coord_x - reg_x * cellsize
            ymax = reg_coord_y + reg_y * cellsize
            ymin = ymax - nrows * cellsize
            xmax = xmin + ncols * cellsize
            nodata = float(Grid._ers_get(dotted, flat, ('RasterInfo.NullCellValue', 'NullCellValue'), -99999.0))
            crs = Grid._ers_get(dotted, flat, ('CoordinateSpace.CRS', 'CRS'), None)
        elif format == 'ascii':
            header: Dict[str, Any] = {}
            with open(filepath, 'r') as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith('#'):
                        continue
                    parts = line.split()
                    if len(parts) == 2 and parts[0].lower() in (
                        'ncols', 'nrows', 'xllcorner', 'yllcorner',
                        'xllcenter', 'yllcenter', 'cellsize', 'nodata_value'
                    ):
                        key = parts[0].lower()
                        try:
                            header[key] = int(parts[1])
                        except ValueError:
                            header[key] = float(parts[1])
                    else:
                        break
            ncols = int(header.get('ncols', 0))
            nrows = int(header.get('nrows', 0))
            cellsize = float(header.get('cellsize', 1.0))
            nodata = float(header.get('nodata_value', -9999.0))
            if 'xllcorner' in header:
                xmin = float(header['xllcorner'])
                ymin = float(header['yllcorner'])
            elif 'xllcenter' in header:
                xmin = float(header['xllcenter']) - cellsize / 2
                ymin = float(header['yllcenter']) - cellsize / 2
            else:
                xmin, ymin = 0.0, 0.0
            xmax = xmin + ncols * cellsize
            ymax = ymin + nrows * cellsize
            crs = None
            prj_path = os.path.splitext(filepath)[0] + '.prj'
            if os.path.exists(prj_path):
                with open(prj_path, 'r') as prj_f:
                    crs = prj_f.read().strip() or None
        elif format == 'geotiff':
            try:
                import rasterio
                with rasterio.open(filepath) as src:
                    nrows, ncols = src.height, src.width
                    transform = src.transform
                    cellsize = abs(float(transform.a))
                    xmin = float(transform.c)
                    if transform.e > 0:
                        ymin = float(transform.f)
                        ymax = ymin + nrows * cellsize
                    else:
                        ymax = float(transform.f)
                        ymin = ymax - nrows * cellsize
                    xmax = xmin + ncols * cellsize
                    nodata = float(src.nodata) if src.nodata is not None else -99999.0
                    crs = src.crs.to_string() if src.crs else None
            except ImportError:
                grid = Grid.read_geotiff(filepath)
                nrows, ncols = grid.shape
                cellsize = grid.cellsize
                xmin, ymin, xmax, ymax = grid.bounds
                nodata = grid.nodata_value
                crs = grid.metadata.get('crs', None)
        else:
            raise ValueError(f"Unsupported format: {format}")

        return {
            'format': format,
            'nrows': nrows,
            'ncols': ncols,
            'shape': (nrows, ncols),
            'cellsize': cellsize,
            'bounds': (xmin, ymin, xmax, ymax),
            'nodata': nodata,
            'crs': crs,
            'size_mb': (nrows * ncols * 4) / (1024 * 1024),
        }

    @staticmethod
    def read(filepath: str, format: Optional[str] = None) -> 'Grid':
        """
        Read a grid from file, auto-detecting format if not specified.
        
        Args:
            filepath: Path to grid file
            format: Format string ('ers', 'geotiff', 'ascii') or None for auto-detect
            
        Returns:
            Grid object
        """
        if format is None:
            format = Grid.detect_format(filepath)
        
        format = format.lower()
        
        if format == 'ers':
            return Grid.read_ers(filepath)
        elif format == 'geotiff':
            return Grid.read_geotiff(filepath)
        elif format == 'ascii':
            return Grid.read_ascii(filepath)
        else:
            raise ValueError(f"Unsupported format: {format}")
    
    def write(self, filepath: str, format: Optional[str] = None):
        """
        Write grid to file, auto-detecting format if not specified.
        
        Args:
            filepath: Path for output file
            format: Format string ('ers', 'geotiff', 'ascii') or None for auto-detect
        """
        if format is None:
            format = Grid.detect_format(filepath)
        
        format = format.lower()
        
        if format == 'ers':
            self.write_ers(filepath)
        elif format == 'geotiff':
            self.write_geotiff(filepath)
        elif format == 'ascii':
            self.write_ascii(filepath)
        else:
            raise ValueError(f"Unsupported format: {format}")
