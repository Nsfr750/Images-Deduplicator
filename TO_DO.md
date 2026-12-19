# TO DO List

## Version 1.9.0 (2026-12-19)

- [x] Added machine learning for better duplicate detection (PyTorch)
- [x] Added ML similarity option in the UI with graceful hash fallback
- [x] Added embedding cache for faster subsequent ML scans
- [x] Added support for more image formats (RAW, HEIC, AVIF, JXL, vectors)
- [x] Optimized Wand image loading (raw pixel export, no PNG round-trip)
- [x] Added support for GPU acceleration (CUDA, batched ML inference)
- [x] Migrated caches to SQLite for large datasets (indexed lookups)
- [x] Fixed double-recorded undo operations when deleting files
- [x] Added tests for ML detection, SQLite cache and extended formats
- [x] Fixed untranslated/missing UI strings (en/it audit + sponsor dialog)
- [x] Added Exit button at the bottom right of the main window
- [x] Improved error messages with actionable hints
- [x] Added detailed stage-level logging for troubleshooting
- [x] Added performance benchmarks (tests/test_benchmarks.py)
- [x] Added test coverage reporting (pytest.ini + .coveragerc)
- [x] Implemented automated UI testing (tests/test_ui.py)
- [x] Bumped version to 1.9.0

## Version 1.8.0 (2026-11-27)

- [x] Added file size comparison as an additional duplicate detection method
- [x] Implemented batch processing for large image collections
- [x] Added progress saving and resuming for long operations
- [x] Improved error handling for network drives and special folders
- [x] Added performance metrics for image comparison
- [x] Added comprehensive tests for Wand image processing
- [x] Documented Wand-specific features and limitations (docs/WAND.md)
- [x] Fixed EXIF metadata extraction and compare-button crash
- [x] Bumped version to 1.8.0

## Version 1.7.0 (2025-11-18)

- [x] Fixed PyQt6 signal handling in workers.py
- [x] Updated WorkerSignals to use pyqtSignal consistently
- [x] Improved thread safety in signal handling
- [x] Updated project documentation
- [x] Bumped version to 1.7.0

## High Priority

- [x] Add support for image metadata comparison (Basic support added with Wand)
- [x] Implement automated tests for the update checker

## User Interface

- [x] Complete PyQt6 migration with modern UI components
- [x] Implement dark mode theme support
- [x] Add drag and drop support for folder selection
- [x] Add keyboard shortcuts for common actions
- [x] Add visual feedback for long-running operations
- [x] Add language selection menu
- [x] Enhance About dialog with version information
- [x] Improve status bar with better feedback
- [x] Add log viewer with filtering capabilities
- [x] Enhance Help Dialog
  - [x] Add search functionality
  - [x] Implement dark theme
  - [x] Add language support
  - [x] Fix layout issues
  - [x] Improve content organization
- [x] Add Wand/ImageMagick version info in About dialog

## Features

- [x] Add image organization by similarity groups
- [x] Implement image quality comparison
- [x] Add support for more image formats (PSD, GIF, BMP via Wand)
- [x] Improve error handling and user feedback
- [x] Add logging system with log viewer
- [x] Implement undo/redo functionality for file operations
- [x] Migrate from Pillow to Wand for image processing
- [x] Create installers for windows platforms

## Performance

- [x] Optimize PyQt6 UI responsiveness
- [x] Optimize image comparison algorithm
- [x] Implement caching for faster duplicate detection
- [x] Implement background processing for large folders
- [x] Add image metadata preservation options (Basic support with Wand)
- [x] Optimize memory usage for large image sets
- [x] Optimize memory usage for large image collections
- [x] Add caching for faster subsequent scans
- [x] Implement parallel processing for image comparison

## Documentation

- [x] Update installation instructions for Wand/ImageMagick
- [x] Add Wand-specific examples to documentation
- [x] Document migration guide from Pillow to Wand
- [x] Update API documentation for new Wand-based functions
- [x] Improve handling of large image files
- [x] Implement background processing for better responsiveness
- [x] Update README with PyQt6 information
- [x] Update CHANGELOG with recent changes
- [x] Update README with new features
- [x] Update CHANGELOG with latest changes
- [x] Add comprehensive API documentation
- [x] Improve installation and setup instructions
- [x] Add troubleshooting section
- [x] Document the image comparison algorithm
- [x] Add user guide
- [x] Add developer documentation

## Quality of Life

- [x] Add image preview with zoom functionality
- [x] Add option to save duplicate reports
- [x] Implement undo functionality for file operations
- [x] Add confirmation dialogs for destructive actions

## Testing

- [x] Add unit tests for core functionality
- [x] Add integration tests for the GUI
- [x] Add performance benchmarks
- [x] Add test coverage reporting
- [x] Implement automated UI testing

## Bug Fixes & Improvements

- [x] Fix application crash when closing application with active threads
- [x] Resolved threading issues in update checker
- [x] Improved error handling and logging
- [x] Simplified theme selection to light/dark only
- [x] Reorganized project structure with Python package layout
- [x] Fixed infinite recursion in theme/style application
- [x] Improved language menu and translations
- [x] Fix application crash when selecting invalid images
- [x] Improve handling of temporary files
- [x] Add widget safety checks
- [x] Fix PyQt6 sip module import issue
- [x] Improve error messages for better user feedback
- [x] Add more detailed logging for troubleshooting

## Completed in v1.5.1

- [x] Fixed application crashes during image selection
- [x] Improved memory management for image processing
- [x] Added widget safety checks
- [x] Enhanced error handling and logging
- [x] Fixed PyQt6 sip module import issue

## Completed in v1.5.0

- [x] Fixed crash when closing application with active threads
- [x] Resolved threading issues in update checker
- [x] Improved error handling and logging
- [x] Simplified theme selection to light/dark only
- [x] Reorganized project structure with Python package layout
- [x] Fixed infinite recursion in theme/style application
- [x] Improved language menu and translations
- [x] Added comprehensive logging system
- [x] Implemented dark theme
- [x] Added multi-language support
- [x] Improved error handling
- [x] Enhanced help system with search

## Completed in v1.4.5

- [x] Migrated from Tkinter to PyQt6
- [x] Added dark theme support
- [x] Improved image preview functionality
- [x] Added status bar with operation feedback
- [x] Implemented automatic update checking
- [x] Added multi-language support
- [x] Improved error handling and user feedback
