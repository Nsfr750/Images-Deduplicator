# ML-based Similarity Detection

Since version 1.9.0, Images-Deduplicator can detect similar images with a
pre-trained neural network in addition to perceptual hashing. This catches
duplicates that hashing misses — resized, recompressed, cropped or lightly
edited copies of the same photo.

The feature lives in `script/ml_detector.py` and is **optional**: it only
activates when `torch` and `torchvision` are installed.

## Prerequisites

```bash
pip install torch torchvision
```

The first run downloads the ResNet-18 weights (~45 MB) from the torchvision
model hub; an internet connection is required once. CUDA builds of PyTorch
are used automatically when a compatible GPU is present, otherwise the
model runs on CPU.

If the packages are missing, the "Use ML similarity" checkbox in the main
window is disabled and every code path falls back to the classic
hash-based pipeline.

## How it works

1. The normal scan stages run first: folder scan → optional file-size
   pre-filter → perceptual hashing (`phash:ahash`).
2. When `use_ml` is enabled, every candidate file is decoded with
   Wand/ImageMagick — downscaled and exported as raw RGB pixels — so ML
   detection works with every supported format, including RAW — and
   passed through a **ResNet-18** backbone (classifier head removed) to
   obtain a 512-dim, L2-normalized embedding.
3. Inference runs in batches (32 images on GPU, 8 on CPU) on the device
   selected by the `ml_device` config key: `auto` (default) uses CUDA
   when available, `cpu` and `cuda` force a specific device.
4. Pairwise cosine similarity is computed with a single tensor matmul.
   Files whose similarity meets `ml_threshold` (default 95%, config key
   `ml_threshold`) are merged into similarity groups via union-find —
   the same clustering mechanism used for hash keys.
5. Files that could not be embedded (decode failures) still fall back to
   hash clustering, so no candidate is silently dropped.
6. Downstream processing is unchanged: quality scoring, `keep_better_quality`
   and metadata preservation work on ML groups exactly like hash groups.

## Caching

Embeddings are persisted to `cache/ml_embeddings.db` (SQLite), keyed by
file path and modification time, with a 7-day expiry — the same policy as
the hash cache. A legacy `ml_embeddings.json` is migrated automatically.
Subsequent scans of unchanged files skip the model entirely.

## Limits

- `MAX_ML_FILES` (3000) caps the number of candidates sent through the
  model; beyond that the worker logs a warning and falls back to hash
  clustering.
- Embedding inference is sequential per file and considerably slower than
  hashing, especially on CPU — enable it for collections where the extra
  accuracy matters.
- ML groups can contain images that are semantically similar but not pixel
  duplicates (e.g. burst photos); review them before deleting.

## API

```python
from script.ml_detector import (
    is_ml_available, MLDuplicateDetector, EmbeddingCache,
    DEFAULT_ML_THRESHOLD, MAX_ML_FILES,
)

if is_ml_available():
    detector = MLDuplicateDetector()
    embeddings = detector.compute_embeddings(["a.jpg", "b.jpg"])
    groups = detector.cluster_files(embeddings, threshold_pct=95.0)
```

- `is_ml_available()` — cached check for torch + torchvision.
- `MLDuplicateDetector(cache_file=None, device=None, autoload=True)` —
  loads ResNet-18; `.available` reports success, `.init_error` the cause.
- `embedding_for(path)` — cache-aware single-file embedding.
- `compute_embeddings(paths, progress=None, is_stopped=None)` — batch
  embedding with progress/stop callbacks.
- `cosine_similarity(a, b)` — pure-Python cosine similarity.
- `similar_pairs(embeddings, threshold_pct)` — all pairs above threshold.
- `cluster_files(embeddings, threshold_pct)` — union-find groups of 2+ files.
- `EmbeddingCache` — JSON cache mirroring `HashCache` semantics.

## Configuration

| Key | Default | Description |
| --- | --- | --- |
| `use_ml` | `false` | Enable ML similarity detection |
| `ml_threshold` | `95.0` | Cosine similarity threshold (percent) |
| `ml_device` | `auto` | Inference device: `auto`, `cpu`, `cuda` |
