# Wand / ImageMagick Integration

This document describes the Wand (ImageMagick) specific features used by
Images-Deduplicator, how the image processing pipeline works, and the known
limitations.

## Why Wand

The project uses [Wand](https://docs.wand-py.org/) — a Python binding for
ImageMagick — instead of Pillow for all image decoding, preview and metadata
operations. Wand provides:

- Native support for a wide range of formats (JPEG, PNG, TIFF, WEBP, PSD, GIF,
  BMP and others supported by the installed ImageMagick build).
- Reliable handling of large and complex image files.
- Consistent EXIF/metadata access through `img.metadata`.

## Prerequisites

Wand requires **ImageMagick** to be installed on the system. Wand is only the
binding — all decoding is done by the ImageMagick shared libraries.

| OS | Installation |
| --- | --- |
| Windows | [imagemagick.org installer][im-win] |
| macOS | `brew install imagemagick` |
| Linux | `sudo apt-get install libmagickwand-dev` (Debian/Ubuntu) |

[im-win]: https://imagemagick.org/script/download.php#windows

If the shared library is not found, Wand raises
`ImportError: MagickWand shared library not found` on import.

## Supported formats

The scanner collects files with these extensions
(`SUPPORTED_IMAGE_EXTENSIONS` in `script/workers.py`):

```text
.jpg .jpeg .png .gif .bmp .tiff .tif .webp .psd .ico .tga .dds .pcx
.heic .heif .avif .jxl .jp2 .j2k .jxr
.exr .hdr
.cr2 .cr3 .nef .arw .dng .orf .rw2 .pef .raf .srw
.svg .eps .wmf .emf
```

Format notes:

- **PSD** — ImageMagick reads the flattened composite layer; a PSD whose
  layers differ from the flattened preview may hash differently than expected.
- **GIF** — only the first frame is used for hashing and previews; animated
  GIFs are compared by their first frame.
- **TIFF / PSD** — multi-page/multi-image files are read via the first image
  in the sequence.
- **HEIC/HEIF, AVIF, JPEG XL, JPEG 2000, JXR** — require the corresponding
  ImageMagick delegates; whether a file decodes depends on the local
  ImageMagick build.
- **Camera RAW (CR2, NEF, ARW, DNG, …)** — ImageMagick decodes these through
  its raw delegates; decoding can be slow and typically renders the embedded
  or developed preview.
- **Vector formats (SVG, EPS, WMF, EMF)** — rasterized by ImageMagick before
  hashing; EPS additionally requires a Ghostscript delegate.
- Files whose format cannot be decoded fail soft: they are logged, counted
  in the error metrics and skipped by the comparison.

## Comparison pipeline

The duplicate detection pipeline (`ImageComparisonWorker` in
`script/workers.py`) works in stages:

1. **Folder scan** — files with supported extensions are collected
   (optionally recursive). Inaccessible directories are counted and skipped
   with a warning instead of aborting the scan.
2. **File size comparison** *(optional detection method)* — files are grouped
   by byte size. Only size groups with 2+ files become candidates for hashing,
   which skips most of the work for large collections. Can be disabled in the
   UI ("Compare file sizes") to hash every file; in that case files with equal
   hashes are reported as duplicates regardless of size.
3. **Hashing** — for each candidate file:
   `WandImage → sRGB colorspace → 256px downscale → raw RGB pixels →
   PIL.Image.frombytes → imagehash`. The PNG encode/decode round-trip is
   kept as a fallback for images that cannot export raw pixels.
   Two hashes are combined into a key: `phash:ahash` (perceptual + average).
   Results are stored in `cache/image_hashes.db` (SQLite, 7-day expiry,
   keyed by file path + mtime; the legacy `image_hashes.json` is migrated
   automatically).
4. **Batch processing** — candidates are processed in sequential batches
   (`batch_size`, 1–200, default 50). Each batch is hashed in a thread pool
   (`MAX_WORKERS = os.cpu_count()`), and progress is checkpointed between
   batches to `cache/scan_progress.bin`.
5. **Grouping** — combined-hash keys are clustered into **similarity
   groups**: keys whose mutual Hamming distance stays within the configured
   `similarity_threshold` (percent similarity of phash+ahash) are merged, so
   near-identical images group together even when they are not bit-identical.
   A threshold of 100 restores strict exact-match behavior. Files in each
   group are additionally validated by file size when size comparison is
   enabled. With "Keep better quality" enabled, each group is sorted by a
   composite quality score — pixel count, then the encoder quality estimate
   (e.g. JPEG quality), then file size — so the best copy leads the group;
   its metadata can optionally be copied from the duplicates it replaces.

## Progress saving and resuming

Long scans checkpoint progress to `cache/scan_progress.bin` after every
batch. If the app is closed mid-scan (or the worker is stopped), the next
scan of the same folder resumes from the saved state: already-hashed files
are skipped and the collected hash map is restored. The progress file is
removed automatically when a scan completes.

## Performance metrics

Each run collects metrics (`ComparisonMetrics`): total/hashed file counts,
cache hits/misses, errors, skipped directories, scan/hash/total time and
throughput (files/s). The summary is written to the log and emitted via the
`metrics_ready` signal.

## Metadata handling

- Extraction: `ImageMetadata.get_metadata()` reads format, dimensions,
  resolution, EXIF entries and format-specific fields via `img.metadata`.
- Preservation: `ImageMetadata.apply_metadata()` writes metadata back with
  ImageMagick (`img.save`) — only fields supported by the target format
  survive the round-trip.

## Examples

### Read an image and its metadata

```python
from wand.image import Image as WandImage
from script.workers import ImageMetadata

with WandImage(filename='photo.jpg') as img:
    print(img.format, img.width, img.height)
    print(img.metadata.get('exif:Make'))

# Or via the project helper (returns {} on failure)
meta = ImageMetadata.get_metadata('photo.jpg')
print(meta.get('exif', {}))
```

### Normalize colorspace before hashing

```python
with WandImage(filename='scan.tiff') as img:
    if img.colorspace != 'srgb':
        img.transform_colorspace('srgb')
    img.format = 'png'
    img.save(file=buffer)  # buffer: io.BytesIO for imagehash input
```

### Read a PSD or a GIF

```python
# PSD -> flattened composite; GIF -> first frame
with WandImage(filename='design.psd') as img:
    preview_png = img.make_blob('png')
```

### Preserve metadata on the best copy

```python
from script.workers import ImageMetadata

meta = ImageMetadata.get_metadata('original.jpg')
ImageMetadata.apply_metadata('best.jpg', meta)
```

### Hash two files the worker way

```python
from script.workers import ImageComparisonWorker

worker = ImageComparisonWorker(folder='/photos')
phash, ahash = worker._get_image_hashes('a.jpg')
```

## Known limitations

- **ImageMagick delegate coverage** — the readable format list depends on
  the delegates compiled into the local ImageMagick build.
- **Memory** — very large images are fully decoded into memory; multiple
  worker threads can multiply peak usage.
- **Vector formats** — SVG is not scanned (rasterization delegates vary).
- **Hashing needs a PNG re-encode** — every uncached file is re-encoded to
  PNG in memory for the hash library; this dominates hashing time for large
  files.
- **Metadata writes** — `apply_metadata()` does not guarantee lossless EXIF
  round-trips for every format; verify preserved fields for critical files.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `MagickWand library not found` | Install ImageMagick or set `MAGICK_HOME` |
| Crash on first `WandImage` use | 32/64-bit Python/ImageMagick mismatch |
| PSD/GIF hashing looks wrong | First frame compared — expected |
| "Network drive is not accessible" | UNC offline — reconnect the drive |
| "directories skipped" | Restricted folders excluded |

## Related documentation

- `PREREQUISITES.md` — installation instructions
- `api.md` — module-level API reference
- `STRUCTURE.md` — project layout
