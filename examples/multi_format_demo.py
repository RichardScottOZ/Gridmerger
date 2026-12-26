"""
Example: Working with multiple grid formats.

This example demonstrates GridMerge's ability to work with different grid formats
without requiring conversion.
"""

import os
import tempfile
import numpy as np
from gridmerge import Grid, GridMerger


def create_sample_grids():
    """Create sample grids in different formats."""
    print("Creating sample grids in different formats...")
    
    # Grid 1: Magnetic survey data
    mag_data = np.random.rand(50, 50) * 100 + 200
    mag_grid = Grid(mag_data.astype(np.float32), xmin=0, ymin=0, cellsize=10)
    mag_grid.metadata['survey_type'] = 'magnetic'
    
    # Grid 2: Radiometric survey data (overlaps with grid 1)
    rad_data = np.random.rand(50, 50) * 80 + 190
    rad_grid = Grid(rad_data.astype(np.float32), xmin=300, ymin=0, cellsize=10)
    rad_grid.metadata['survey_type'] = 'radiometric'
    
    # Grid 3: Legacy survey data (overlaps with both)
    legacy_data = np.random.rand(40, 60) * 90 + 195
    legacy_grid = Grid(legacy_data.astype(np.float32), xmin=150, ymin=200, cellsize=10)
    legacy_grid.metadata['survey_type'] = 'legacy'
    
    # Save in different formats (fallback if GeoTIFF not available)
    out_dir = tempfile.gettempdir()
    files = []
    
    try:
        print("  Saving magnetic survey as GeoTIFF...")
        tif_path = os.path.join(out_dir, "magnetic_survey.tif")
        mag_grid.write(tif_path)
        files.append(tif_path)
    except ImportError:
        print("  ⚠ GeoTIFF not available, using ASCII instead...")
        asc_path = os.path.join(out_dir, "magnetic_survey.asc")
        mag_grid.write(asc_path)
        files.append(asc_path)
    
    print("  Saving radiometric survey as ASCII Grid...")
    rad_path = os.path.join(out_dir, "radiometric_survey.asc")
    rad_grid.write(rad_path)
    files.append(rad_path)
    
    print("  Saving legacy survey as ER Mapper...")
    ers_path = os.path.join(out_dir, "legacy_survey.ers")
    legacy_grid.write(ers_path)
    files.append(ers_path)
    
    return files


def demonstrate_format_conversion():
    """Demonstrate format conversion."""
    print("\n" + "=" * 60)
    print("Format Conversion Demo")
    print("=" * 60)
    
    out_dir = tempfile.gettempdir()
    demo_asc = os.path.join(out_dir, "demo.asc")
    demo_tif = os.path.join(out_dir, "demo.tif")
    demo_ers = os.path.join(out_dir, "demo.ers")
    demo_conv_ers = os.path.join(out_dir, "demo_converted.ers")
    
    # Create a test grid
    data = np.random.rand(30, 30) * 50 + 100
    grid = Grid(data.astype(np.float32), xmin=0, ymin=0, cellsize=5)
    
    print("\n1. Original grid created in memory")
    print(f"   Size: {grid.nrows}x{grid.ncols}")
    
    # Save as ASCII
    print("\n2. Saving as ASCII Grid (.asc)...")
    grid.write(demo_asc)
    
    # Read ASCII and save as GeoTIFF (requires rasterio)
    print("3. Reading ASCII and converting to GeoTIFF...")
    grid2 = Grid.read(demo_asc)
    try:
        grid2.write(demo_tif)
        print("   ✓ Converted to GeoTIFF")
    except ImportError:
        print("   ⚠ GeoTIFF support not available (install rasterio)")
        print("   Falling back to ERS format...")
        grid2.write(demo_ers)
    
    # Read back and save as ER Mapper
    print("4. Converting to ER Mapper format...")
    grid3 = Grid.read(demo_asc)
    grid3.write(demo_conv_ers)
    print("   ✓ Converted to ERS")


def demonstrate_mixed_format_merge():
    """Demonstrate merging grids from different formats."""
    print("\n" + "=" * 60)
    print("Mixed-Format Merge Demo")
    print("=" * 60)
    
    # Create sample grids
    files = create_sample_grids()
    
    # Load grids (different formats)
    print("\nLoading grids...")
    grids = []
    for filepath in files:
        grid = Grid.read(filepath)
        format_type = Grid.detect_format(filepath)
        print(f"  Loaded {filepath}")
        print(f"    Format: {format_type.upper()}")
        print(f"    Size: {grid.nrows}x{grid.ncols}")
        print(f"    Bounds: {grid.bounds}")
        grids.append(grid)
    
    # Merge with automatic leveling
    print("\nMerging grids with automatic leveling...")
    merged = GridMerger.merge_with_auto_leveling(
        grids,
        polynomial_degree=1,
        feather=True
    )
    
    print(f"  Merged grid size: {merged.nrows}x{merged.ncols}")
    print(f"  Merged bounds: {merged.bounds}")
    
    # Save merged result in different formats
    print("\nSaving merged result in multiple formats...")
    out_dir = tempfile.gettempdir()
    
    # Save as ASCII
    out_asc = os.path.join(out_dir, "merged_result.asc")
    merged.write(out_asc)
    print(f"  ✓ Saved as ASCII Grid: {out_asc}")
    
    # Save as ERS
    out_ers = os.path.join(out_dir, "merged_result.ers")
    merged.write(out_ers)
    print(f"  ✓ Saved as ER Mapper: {out_ers}")
    
    # Save as GeoTIFF (if available)
    try:
        out_tif = os.path.join(out_dir, "merged_result.tif")
        merged.write(out_tif)
        print(f"  ✓ Saved as GeoTIFF: {out_tif}")
    except ImportError:
        print("  ⚠ GeoTIFF support not available (install rasterio)")
    
    # Display statistics
    valid_data = merged.get_valid_data()
    print(f"\nMerged grid statistics:")
    print(f"  Valid cells: {len(valid_data)} ({100*len(valid_data)/(merged.nrows*merged.ncols):.1f}%)")
    print(f"  Value range: {valid_data.min():.2f} to {valid_data.max():.2f}")
    print(f"  Mean: {valid_data.mean():.2f}")
    print(f"  Std dev: {valid_data.std():.2f}")


def main():
    """Main example function."""
    print("=" * 60)
    print("GridMerge Multi-Format Support Example")
    print("=" * 60)
    
    # Demonstrate format conversion
    demonstrate_format_conversion()
    
    # Demonstrate mixed-format merging
    demonstrate_mixed_format_merge()
    
    print("\n" + "=" * 60)
    print("Example completed successfully!")
    print("=" * 60)
    print("\nKey takeaways:")
    print("1. GridMerge supports multiple formats: ERS, GeoTIFF, ASCII Grid")
    print("2. Format is auto-detected from file extension")
    print("3. You can merge grids from different formats")
    print("4. Easy conversion between formats")
    print("5. No need to pre-convert all data to the same format!")


if __name__ == "__main__":
    main()
