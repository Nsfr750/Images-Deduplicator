"""
Worker classes for background tasks in Image Deduplicator.
"""
import os
import concurrent.futures
import errno
import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Set, Any, Union
from datetime import datetime, timedelta
import tempfile
import io
import pickle
from dataclasses import dataclass, field
from enum import Enum, auto

class ProgressState(Enum):
    NOT_STARTED = auto()
    SCANNING = auto()
    PROCESSING = auto()
    COMPLETED = auto()
    PAUSED = auto()
    ERROR = auto()

@dataclass
class ProgressData:
    """Class to hold progress data for saving and resuming operations."""
    state: ProgressState = ProgressState.NOT_STARTED
    folder: str = ""
    recursive: bool = True
    processed_files: List[str] = field(default_factory=list)
    remaining_files: List[str] = field(default_factory=list)
    duplicates: Dict[str, List[str]] = field(default_factory=dict)
    current_batch: List[str] = field(default_factory=list)
    hashes: Dict[str, List[str]] = field(default_factory=dict)
    total_files: int = 0
    processed_count: int = 0
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    error_message: Optional[str] = None

class ProgressManager:
    """Manages saving and loading progress for long-running operations."""
    
    def __init__(self, progress_file: Union[str, Path] = "progress.bin"):
        """Initialize the progress manager.
        
        Args:
            progress_file: Path to the file where progress will be saved
        """
        self.progress_file = Path(progress_file)
        self.progress_dir = self.progress_file.parent
        self.progress_dir.mkdir(parents=True, exist_ok=True)
    
    def save_progress(self, progress_data: ProgressData) -> bool:
        """Save the current progress to disk.
        
        Args:
            progress_data: The progress data to save
            
        Returns:
            bool: True if save was successful, False otherwise
        """
        try:
            # Create a temporary file first to ensure atomic write
            temp_file = self.progress_file.with_suffix('.tmp')
            with open(temp_file, 'wb') as f:
                pickle.dump(progress_data, f)
            
            # On Windows, we need to remove the destination file first if it exists
            if self.progress_file.exists():
                self.progress_file.unlink()
                
            # Rename the temp file to the actual file
            temp_file.rename(self.progress_file)
            return True
            
        except Exception as e:
            logger.error(f"Error saving progress: {e}")
            # Clean up temp file if it exists
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except:
                    pass
            return False
    
    def load_progress(self) -> Optional[ProgressData]:
        """Load the saved progress from disk.
        
        Returns:
            Optional[ProgressData]: The loaded progress data, or None if loading failed
        """
        try:
            if not self.progress_file.exists():
                return None
                
            with open(self.progress_file, 'rb') as f:
                return pickle.load(f)
                
        except Exception as e:
            logger.error(f"Error loading progress: {e}")
            return None
    
    def clear_progress(self) -> bool:
        """Clear the saved progress.
        
        Returns:
            bool: True if deletion was successful, False otherwise
        """
        try:
            if self.progress_file.exists():
                self.progress_file.unlink()
            return True
        except Exception as e:
            logger.error(f"Error clearing progress: {e}")
            return False

@dataclass
class ComparisonMetrics:
    """Performance metrics collected during an image comparison run."""
    total_files: int = 0
    size_filtered_files: int = 0
    hashed_files: int = 0
    ml_embeddings: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    errors: int = 0
    inaccessible_dirs: int = 0
    scan_time_seconds: float = 0.0
    hash_time_seconds: float = 0.0
    total_time_seconds: float = 0.0

    @property
    def files_per_second(self) -> float:
        """Throughput in files per second over the hashing stage."""
        return self.hashed_files / self.hash_time_seconds if self.hash_time_seconds > 0 else 0.0

    def to_dict(self) -> Dict[str, Any]:
        """Return the metrics as a plain dictionary."""
        return {
            'total_files': self.total_files,
            'size_filtered_files': self.size_filtered_files,
            'hashed_files': self.hashed_files,
            'ml_embeddings': self.ml_embeddings,
            'cache_hits': self.cache_hits,
            'cache_misses': self.cache_misses,
            'errors': self.errors,
            'inaccessible_dirs': self.inaccessible_dirs,
            'scan_time_seconds': round(self.scan_time_seconds, 3),
            'hash_time_seconds': round(self.hash_time_seconds, 3),
            'total_time_seconds': round(self.total_time_seconds, 3),
            'files_per_second': round(self.files_per_second, 2),
        }

from wand.image import Image as WandImage
import imagehash
from PyQt6.QtCore import QRunnable, QObject, pyqtSignal, pyqtSlot

# Import logger from our centralized module
from script.logger import logger
from script.translations import t
from script.cache_db import SQLiteCache
from script.ml_detector import (
    DEFAULT_ML_THRESHOLD, MAX_ML_FILES, MLDuplicateDetector,
)

# Constants
CACHE_FILE = Path("cache/image_hashes.json")
PROGRESS_FILE = Path("cache/scan_progress.bin")
CACHE_EXPIRY_DAYS = 7  # Number of days to keep cache entries
MAX_WORKERS = os.cpu_count() or 4  # Number of worker threads
CHUNK_SIZE = 50  # Number of images to process in each chunk
SUPPORTED_IMAGE_EXTENSIONS = {
    # Common raster formats
    '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tiff', '.tif', '.webp',
    '.psd', '.ico', '.tga', '.dds', '.pcx',
    # Modern formats (require the corresponding ImageMagick delegates)
    '.heic', '.heif', '.avif', '.jxl', '.jp2', '.j2k', '.jxr',
    # HDR formats
    '.exr', '.hdr',
    # Camera RAW formats (require ImageMagick raw delegates)
    '.cr2', '.cr3', '.nef', '.arw', '.dng', '.orf', '.rw2', '.pef',
    '.raf', '.srw',
    # Vector formats (rasterized by ImageMagick)
    '.svg', '.eps', '.wmf', '.emf',
}
MAX_SIMILARITY_KEYS = 2000  # Max unique hash keys for pairwise similarity clustering

class WorkerSignals(QObject):
    """Defines the signals available from a running worker thread."""
    progress = pyqtSignal(int)  # Progress percentage
    progress_details = pyqtSignal(int, int, str)  # current, total, status
    finished = pyqtSignal(str, dict)  # message, duplicates
    error = pyqtSignal(str)  # Error message
    paused = pyqtSignal()  # Emitted when processing is paused
    resumed = pyqtSignal()  # Emitted when processing is resumed
    progress_saved = pyqtSignal(str)  # Path to saved progress file
    progress_loaded = pyqtSignal(bool)  # Whether progress was successfully loaded
    state_changed = pyqtSignal(str)  # Current state as string
    metrics_ready = pyqtSignal(dict)  # Performance metrics of the finished run

class HashCache:
    """Caches image hashes in an SQLite database for fast lookups.

    Indexed queries and single-transaction writes keep the cache fast on
    large datasets; a legacy ``image_hashes.json`` file is migrated to the
    database automatically on first use.
    """

    def __init__(self, cache_file: Path = CACHE_FILE):
        """Initialize the hash cache."""
        self.cache_file = cache_file
        self.cache_dir = Path(cache_file).parent
        self._store = SQLiteCache(
            cache_file, expiry_days=CACHE_EXPIRY_DAYS, legacy_key='hashes')
        # Compatibility alias: the buffered (not yet flushed) entries dict
        self.cache = self._store.pending

    def save(self) -> None:
        """Flush buffered entries to the database."""
        self._store.save()

    def get(self, file_path: str) -> Optional[dict]:
        """Get a cache entry for the given file path."""
        return self._store.get(file_path)

    def set(self, file_path: str, phash: str, ahash: str) -> None:
        """Set a cache entry for the given file path."""
        self._store.set(file_path, {'phash': phash, 'ahash': ahash})

    def cleanup(self) -> None:
        """Remove expired cache entries."""
        self._store.cleanup()

class ImageMetadata:
    """Helper class to handle image metadata operations."""
    
    @staticmethod
    def get_metadata(image_path: str) -> Dict[str, Any]:
        """Extract metadata from an image file.
        
        Args:
            image_path: Path to the image file
            
        Returns:
            Dictionary containing the image metadata
        """
        try:
            with WandImage(filename=image_path) as img:
                metadata = {}
                
                # Get basic info
                metadata['format'] = img.format
                metadata['width'] = img.width
                metadata['height'] = img.height
                metadata['resolution'] = (img.resolution[0], img.resolution[1])
                
                # Get EXIF data if available
                if hasattr(img, 'metadata') and any(
                        key.startswith('exif:') for key in img.metadata):
                    metadata['exif'] = {}
                    for key, value in img.metadata.items():
                        if key.startswith('exif:'):
                            metadata['exif'][key[5:]] = value
                
                # Get other metadata
                for key in ['dpi', 'quality', 'progressive', 'icc-profile']:
                    if key in img.metadata:
                        metadata[key] = img.metadata[key]
                
                # Format-specific metadata
                if img.format in ['JPEG', 'JPG']:
                    metadata['jfif'] = img.metadata.get('jfif', {})
                
                return metadata
                
        except Exception as e:
            logger.warning(f"Error reading metadata from {image_path}: {e}")
            return {}
    
    @staticmethod
    def apply_metadata(image_path: str, metadata: Dict[str, Any]) -> bool:
        """Apply metadata to an image file.
        
        Args:
            image_path: Path to the image file
            metadata: Dictionary containing metadata to apply
            
        Returns:
            bool: True if successful, False otherwise
        """
        if not metadata:
            return True
            
        try:
            # Create a temporary file for the output
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(image_path).suffix) as temp_file:
                temp_path = temp_file.name
            
            try:
                with WandImage(filename=image_path) as img:
                    # Apply basic metadata
                    if 'resolution' in metadata:
                        img.resolution = metadata['resolution']
                    
                    # Apply EXIF data if available
                    if 'exif' in metadata and hasattr(img, 'metadata'):
                        for key, value in metadata['exif'].items():
                            img.metadata[f'exif:{key}'] = value
                    
                    # Apply other metadata
                    for key in ['dpi', 'quality', 'progressive', 'icc-profile']:
                        if key in metadata and metadata[key] is not None:
                            img.metadata[key] = str(metadata[key])
                    
                    # Save with metadata
                    img.save(filename=temp_path)
                    
                    # Replace original with the new file
                    shutil.move(temp_path, image_path)
                    logger.debug(f"Successfully applied metadata to {image_path}")
                    return True
                    
            except Exception as save_error:
                logger.error(f"Error saving image with metadata {image_path}: {save_error}")
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
                return False
                
        except Exception as e:
            logger.error(f"Error processing {image_path} in apply_metadata: {e}", exc_info=True)
            return False

class ImageComparisonWorker(QRunnable):
    """Worker thread for image comparison with optimized performance and caching."""
    
    def __init__(self, folder: str, recursive: bool = True,
                 similarity_threshold: int = 85,
                 keep_better_quality: bool = True,
                 preserve_metadata: bool = True,
                 batch_size: int = 50,
                 use_file_size: bool = True,
                 use_ml: bool = False,
                 ml_threshold: float = DEFAULT_ML_THRESHOLD,
                 ml_device: str = 'auto',
                 lang: str = 'en',
                 progress_file: Optional[Union[str, Path]] = None):
        """Initialize the image comparison worker.

        Args:
            folder: Path to the folder containing images
            recursive: Whether to search subdirectories
            similarity_threshold: Threshold for considering images similar (0-100)
            keep_better_quality: Whether to keep the higher quality image from duplicates
            preserve_metadata: Whether to preserve metadata when keeping the best quality image
            batch_size: Number of images to process in each batch (default: 50)
            use_file_size: Use file size comparison as an additional duplicate
                detection method — pre-filters candidates by file size and only
                reports same-size groups as duplicates (default: True)
            use_ml: Use machine learning (ResNet embeddings) to cluster
                similar images; falls back to hash clustering when torch is
                not installed (default: False)
            ml_threshold: Cosine similarity threshold for ML clustering,
                in percent (default: 95.0)
            ml_device: Compute device for ML inference — 'auto' uses CUDA
                when a compatible GPU is available, otherwise CPU
                (default: 'auto')
            lang: Language code for user-facing messages (default: 'en')
            progress_file: Path to the file where scan progress is saved for
                resuming interrupted operations (default: cache/scan_progress.bin)
        """
        super().__init__()
        self.folder = os.path.abspath(folder)
        self.recursive = recursive
        self.similarity_threshold = similarity_threshold
        self.keep_better_quality = keep_better_quality
        self.preserve_metadata = preserve_metadata
        self.batch_size = max(1, min(batch_size, 200))  # Ensure batch size is between 1 and 200
        self.use_file_size = use_file_size
        self.use_ml = use_ml
        self.ml_threshold = ml_threshold
        self.ml_device = ml_device
        self.lang = lang
        self.signals = WorkerSignals()
        self.is_running = True
        self._stop_requested = False

        # ML detector state — populated lazily when use_ml is enabled
        self._ml_detector: Optional[MLDuplicateDetector] = None
        self._ml_embeddings: Dict[str, List[float]] = {}

        # Initialize hash cache, progress manager and metrics
        self.hash_cache = HashCache()
        self.progress_manager = ProgressManager(progress_file or PROGRESS_FILE)
        self.metrics = ComparisonMetrics()
        self._scan_started_at = datetime.now()

        # File size cache — avoids repeated stat calls during grouping/scoring
        self._file_sizes: Dict[str, int] = {}

        # Quality score of the leading image of each duplicate group
        self.quality_scores: Dict[str, Tuple[int, int, int]] = {}

        # Track processed files and batches
        self._processed_count = 0
        self._total_files = 0
    
    def stop(self) -> None:
        """Request the worker to stop processing."""
        self._stop_requested = True
        self.is_running = False
    
    def _describe_fs_error(self, err: OSError, path: Optional[str] = None) -> str:
        """Map filesystem errors to user-friendly messages.

        Covers common cases for network drives (UNC paths), permission
        problems and missing folders.

        Args:
            err: The caught OSError
            path: The path the error relates to (defaults to the scan folder)

        Returns:
            A human-readable error description
        """
        target = path or getattr(err, 'filename', None) or self.folder
        winerror = getattr(err, 'winerror', None)
        if isinstance(err, PermissionError) or err.errno in (errno.EACCES, errno.EPERM):
            return t('worker_error_access_denied', self.lang, target=target)
        if winerror in (53, 67, 1231) or err.errno in (
            errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN,
        ):
            return t('worker_error_network', self.lang, target=target)
        if isinstance(err, FileNotFoundError) or err.errno == errno.ENOENT:
            return t('worker_error_not_found', self.lang, target=target)
        return str(err)

    def _check_folder_access(self) -> Optional[str]:
        """Verify the scan folder is accessible.

        Probes the directory without listing it fully — catches offline
        network drives, permission problems and special folders early.

        Returns:
            A user-friendly error message, or None if the folder is accessible
        """
        try:
            with os.scandir(self.folder) as it:
                next(it, None)
            return None
        except OSError as e:
            return self._describe_fs_error(e)

    def _get_image_files(self, folder: str) -> List[str]:
        """Get a list of image files in the specified folder."""
        image_files = []

        try:
            if self.recursive:
                for root, _, files in os.walk(folder, onerror=self._on_walk_error):
                    if self._stop_requested:
                        return []

                    for f in files:
                        ext = os.path.splitext(f)[1].lower()
                        if ext in SUPPORTED_IMAGE_EXTENSIONS:
                            image_files.append(os.path.abspath(os.path.join(root, f)))
            else:
                for f in os.listdir(folder):
                    if self._stop_requested:
                        return []

                    ext = os.path.splitext(f)[1].lower()
                    if ext in SUPPORTED_IMAGE_EXTENSIONS:
                        image_files.append(os.path.abspath(os.path.join(folder, f)))

        except OSError as e:
            description = self._describe_fs_error(e, folder)
            logger.error(f"Error scanning directory: {description} ({e})")
            self.signals.error.emit(description)
            return []

        return image_files

    def _on_walk_error(self, err: OSError) -> None:
        """Collect errors for directories that cannot be walked into."""
        self.metrics.inaccessible_dirs += 1
        logger.warning(f"Skipping inaccessible directory: {self._describe_fs_error(err)} ({err})")
        
    def _get_file_size(self, file_path: str) -> Optional[int]:
        """Get a file's size in bytes, with caching to avoid repeated stat calls."""
        size = self._file_sizes.get(file_path)
        if size is None:
            try:
                size = os.path.getsize(file_path)
                self._file_sizes[file_path] = size
            except OSError:
                return None
        return size

    def _group_files_by_size(self, file_paths: List[str]) -> Dict[int, List[str]]:
        """Group files by their size in bytes.

        Args:
            file_paths: List of file paths to group

        Returns:
            Dictionary mapping file sizes to lists of file paths with that size
        """
        size_groups = {}
        for file_path in file_paths:
            size = self._get_file_size(file_path)
            if size is None:
                logger.warning(f"Could not get size for {file_path}")
                continue
            if size in size_groups:
                size_groups[size].append(file_path)
            else:
                size_groups[size] = [file_path]
        return size_groups
    
    def _get_image_hashes(self, img_path: str) -> Tuple[str, str]:
        """Get the perceptual and average hashes for an image.
        
        Args:
            img_path: Path to the image file
            
        Returns:
            Tuple of (phash, ahash) as strings
        """
        # Try to get from cache first
        cache_entry = self.hash_cache.get(img_path)
        if cache_entry:
            self.metrics.cache_hits += 1
            return cache_entry['phash'], cache_entry['ahash']

        self.metrics.cache_misses += 1
        try:
            from PIL import Image
            with WandImage(filename=img_path) as img:
                # Convert to RGB if needed (for consistent hashing)
                if img.colorspace != 'srgb':
                    img.transform_colorspace('srgb')

                try:
                    # Fast path: downscale in ImageMagick (hashing only needs
                    # a small image) and export raw RGB pixels — avoids the
                    # expensive PNG encode + PIL decode round-trip entirely
                    img.transform(resize='256x256')
                    pixels = img.export_pixels(channel_map='RGB')
                    pil_img = Image.frombytes(
                        'RGB', (img.width, img.height), bytes(pixels))
                except Exception:
                    # Fallback: PNG in-memory round-trip
                    img_buffer = io.BytesIO()
                    img.format = 'PNG'
                    img.save(file=img_buffer)
                    img_buffer.seek(0)
                    pil_img = Image.open(img_buffer)

                # Generate hashes
                phash = str(imagehash.phash(pil_img))
                ahash = str(imagehash.average_hash(pil_img))
                
                # Cache the results
                self.hash_cache.set(img_path, phash, ahash)
                
                return phash, ahash
                
        except Exception as e:
            self.metrics.errors += 1
            logger.warning(f"Error processing {img_path}: {e}")
            # Return a dummy hash to avoid breaking the processing
            return "0" * 16, "0" * 16
    
    def _get_image_quality_score(self, img_path: str) -> Tuple[int, int, int]:
        """Calculate a composite quality score for an image.

        The score is a tuple of (pixel count, ImageMagick quality estimate,
        file size in bytes) — compared lexicographically, so resolution
        dominates, then the encoder quality (e.g. JPEG quality 0-100), then
        file size.

        Args:
            img_path: Path to the image file

        Returns:
            Tuple of (resolution, quality, file_size); (0, 0, 0) on errors
        """
        try:
            with WandImage(filename=img_path) as img:
                # Resolution score (width * height)
                resolution = img.width * img.height
                # Encoder quality estimate (JPEG quality, 0 for other formats)
                im_quality = getattr(img, 'quality', None) or 0
                # File size in bytes (from the cached stat)
                file_size = self._get_file_size(img_path) or 0
                return (resolution, int(im_quality), file_size)
        except Exception as e:
            logger.warning(f"Error getting quality for {img_path}: {e}")
            return (0, 0, 0)

    @staticmethod
    def _hex_hamming(hash_a: str, hash_b: str) -> int:
        """Hamming distance between two hex-encoded hashes in bits."""
        try:
            return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()
        except ValueError:
            # Undecodable hashes are treated as maximally different
            return max(len(hash_a), len(hash_b)) * 4 or 64

    def _hash_similarity(self, key_a: str, key_b: str) -> float:
        """Similarity percentage between two combined ``phash:ahash`` keys.

        Both components contribute equally; the result is 100 for identical
        keys and degrades with the combined Hamming distance.
        """
        phash_a, _, ahash_a = key_a.partition(':')
        phash_b, _, ahash_b = key_b.partition(':')
        distance = self._hex_hamming(phash_a, phash_b) + self._hex_hamming(ahash_a, ahash_b)
        total_bits = (max(len(phash_a), len(phash_b)) + max(len(ahash_a), len(ahash_b))) * 4
        if total_bits <= 0:
            return 0.0
        return max(0.0, (total_bits - distance) / total_bits * 100)

    def _group_by_similarity(self, hashes: Dict[str, List[str]]) -> List[List[str]]:
        """Cluster files into similarity groups.

        Combined-hash keys whose mutual similarity is at least
        ``similarity_threshold`` are merged into one group (union-find over
        pairwise comparisons). With a threshold of 100 or a single key this
        degenerates to exact-hash grouping.

        Args:
            hashes: Mapping of combined hash keys to file paths

        Returns:
            List of file-path groups containing at least two files
        """
        keys = list(hashes.keys())
        if self.similarity_threshold >= 100 or len(keys) <= 1:
            return [files for files in hashes.values() if len(files) > 1]
        if len(keys) > MAX_SIMILARITY_KEYS:
            logger.warning(
                f"Too many unique hash keys ({len(keys)}), falling back to "
                "exact-match grouping"
            )
            return [files for files in hashes.values() if len(files) > 1]

        # Union-find over the unique hash keys
        parent = {k: k for k in keys}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i, key_a in enumerate(keys):
            for key_b in keys[i + 1:]:
                if self._hash_similarity(key_a, key_b) >= self.similarity_threshold:
                    parent[find(key_b)] = find(key_a)

        clusters: Dict[str, List[str]] = {}
        for key in keys:
            clusters.setdefault(find(key), []).extend(hashes[key])
        return [files for files in clusters.values() if len(files) > 1]

    def _cluster_groups(self, hashes: Dict[str, List[str]]) -> List[List[str]]:
        """Cluster files into similarity groups.

        When ML similarity is enabled and embeddings were computed, files
        with embeddings are clustered by cosine similarity of their neural
        network embeddings. Files that could not be embedded still fall
        back to the classic hash-similarity clustering.

        Args:
            hashes: Mapping of combined hash keys to file paths

        Returns:
            List of file-path groups containing at least two files
        """
        if not self._ml_embeddings or self._ml_detector is None:
            return self._group_by_similarity(hashes)

        groups = self._ml_detector.cluster_files(
            self._ml_embeddings, self.ml_threshold
        )

        embedded = set(self._ml_embeddings)
        fallback_hashes = {}
        for key, files in hashes.items():
            remaining = [f for f in files if f not in embedded]
            if remaining:
                fallback_hashes[key] = remaining
        groups.extend(self._group_by_similarity(fallback_hashes))
        return groups

    def _init_ml_detector(self) -> None:
        """Lazily create the ML detector (at most once per worker)."""
        if self._ml_detector is not None:
            return
        try:
            device = None if self.ml_device in (None, 'auto') else self.ml_device
            self._ml_detector = MLDuplicateDetector(device=device)
            if not self._ml_detector.available:
                logger.warning(
                    "ML similarity requested but unavailable: %s",
                    self._ml_detector.init_error,
                )
        except Exception as e:
            logger.warning(f"Could not initialize ML detector: {e}")
            self._ml_detector = None

    def _run_ml_embedding_stage(self, hashes: Dict[str, List[str]]) -> None:
        """Compute ML embeddings for every candidate file.

        Populates ``self._ml_embeddings``; degrades to a no-op when the ML
        dependencies are missing or too many candidates were found.

        Args:
            hashes: Combined-hash map produced by the hashing stage
        """
        self._init_ml_detector()
        detector = self._ml_detector
        if not detector or not detector.available:
            return

        files = [f for group in hashes.values() for f in group]
        if len(files) > MAX_ML_FILES:
            logger.warning(
                f"Too many candidate files for ML similarity ({len(files)}), "
                f"falling back to hash clustering (limit: {MAX_ML_FILES})"
            )
            return

        def _progress(done: int, total: int) -> None:
            self.signals.progress.emit(min(99, 95 + int(4 * done / max(1, total))))

        self._ml_embeddings = detector.compute_embeddings(
            files,
            progress=_progress,
            is_stopped=lambda: self._stop_requested,
        )
        self.metrics.ml_embeddings = len(self._ml_embeddings)
        logger.info(f"Computed {self.metrics.ml_embeddings} ML embeddings")

    def _process_image_chunk(self, chunk: List[str]) -> Dict[str, List[str]]:
        """Process a chunk of images and return their hashes.
        
        Args:
            chunk: List of image file paths to process
            
        Returns:
            Dictionary mapping combined hashes to lists of matching file paths
        """
        chunk_hashes = {}
        processed = 0
        total = len(chunk)
        
        for img_path in chunk:
            if self._stop_requested:
                return {}
                
            try:
                # Update progress for this chunk
                processed += 1
                if processed % 10 == 0:  # Update progress every 10 images
                    progress = 10 + int(80 * (self._processed_count + processed) / self._total_files)
                    self.signals.progress.emit(min(progress, 90))
                
                # Get hashes for the image
                phash, ahash = self._get_image_hashes(img_path)
                self.metrics.hashed_files += 1

                # Combine hashes for better accuracy
                combined_hash = f"{phash}:{ahash}"

                # Add to results
                if combined_hash in chunk_hashes:
                    chunk_hashes[combined_hash].append(img_path)
                else:
                    chunk_hashes[combined_hash] = [img_path]
                    
            except Exception as e:
                logger.warning(f"Error processing {img_path}: {e}")
                continue
                
        return chunk_hashes
    
    def _process_duplicates(self, hashes: Dict[str, List[str]]) -> Dict[str, List[str]]:
        """Process similarity groups and keep the best quality image if enabled."""
        result = {}
        self.quality_scores = {}

        for file_paths in self._cluster_groups(hashes):
            # When file size comparison is enabled, files with matching
            # hashes are additionally validated by file size
            if self.use_file_size:
                size_groups = self._group_files_by_size(file_paths)
            else:
                size_groups = {0: file_paths}

            for size, same_size_files in size_groups.items():
                if len(same_size_files) > 1:  # Only process groups with same size
                    if self.keep_better_quality:
                        # Sort by composite quality (resolution, encoder
                        # quality, then file size)
                        same_size_files.sort(
                            key=lambda x: self._get_image_quality_score(x),
                            reverse=True
                        )

                        # Preserve metadata from the best image if needed
                        if self.preserve_metadata and len(same_size_files) > 1:
                            best_image = same_size_files[0]
                            for duplicate in same_size_files[1:]:
                                self._preserve_metadata_for_best_image(duplicate, best_image)

                    # The first item is considered the original (best quality if enabled)
                    original = same_size_files[0]
                    result[original] = same_size_files[1:]
                    self.quality_scores[original] = self._get_image_quality_score(original)

        return result
    
    def _preserve_metadata_for_best_image(self, original_path: str, best_path: str) -> bool:
        """Preserve metadata from the original image when keeping the best quality version.
        
        Args:
            original_path: Path to the original image (with metadata)
            best_path: Path to the best quality image (to receive metadata)
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Get metadata from original image
            metadata = ImageMetadata.get_metadata(original_path)
            if not metadata:
                return False
                
            # Apply metadata to best image
            return ImageMetadata.apply_metadata(best_path, metadata)
            
        except Exception as e:
            logger.warning(f"Error preserving metadata from {original_path} to {best_path}: {e}")
            return False
    
    def _iter_batches(self, file_paths: List[str]) -> List[List[str]]:
        """Split file paths into sequential batches of ``batch_size`` images.

        Args:
            file_paths: Files to split

        Returns:
            List of batches (lists of file paths)
        """
        return [
            file_paths[i:i + self.batch_size]
            for i in range(0, len(file_paths), self.batch_size)
        ]

    def _save_progress(
        self,
        state: ProgressState,
        processed_files: List[str],
        remaining_files: List[str],
        hashes: Dict[str, List[str]],
        error_message: Optional[str] = None,
    ) -> None:
        """Persist the current scan progress so the run can be resumed.

        Args:
            state: Current progress state
            processed_files: Files already hashed in this run
            remaining_files: Files still waiting to be hashed
            hashes: Combined-hash map collected so far
            error_message: Optional error description for failed runs
        """
        data = ProgressData(
            state=state,
            folder=self.folder,
            recursive=self.recursive,
            processed_files=list(processed_files),
            remaining_files=list(remaining_files),
            hashes=hashes,
            total_files=len(processed_files) + len(remaining_files),
            processed_count=len(processed_files),
            start_time=self._scan_started_at,
            end_time=datetime.now() if state in (ProgressState.COMPLETED, ProgressState.ERROR, ProgressState.PAUSED) else None,
            error_message=error_message,
        )
        if self.progress_manager.save_progress(data):
            self.signals.progress_saved.emit(str(self.progress_manager.progress_file))
            self.signals.state_changed.emit(state.name)

    def _load_saved_progress(
        self, candidate_files: List[str]
    ) -> Tuple[Dict[str, List[str]], List[str], Set[str]]:
        """Load saved progress for the same folder and split out done files.

        Args:
            candidate_files: Files selected for hashing in this run

        Returns:
            Tuple of (saved hash map, remaining files, already processed set)
        """
        empty: Tuple[Dict[str, List[str]], List[str], Set[str]] = ({}, list(candidate_files), set())
        saved = self.progress_manager.load_progress()
        if not saved:
            return empty
        if saved.folder != self.folder or saved.recursive != self.recursive:
            self.progress_manager.clear_progress()
            return empty

        processed = set(saved.processed_files)
        remaining = [f for f in candidate_files if f not in processed]
        done = processed.intersection(candidate_files)
        hashes = getattr(saved, 'hashes', None) or {}

        self.signals.progress_loaded.emit(bool(done))
        if done:
            logger.info(
                f"Resuming scan: {len(done)} files already processed, "
                f"{len(remaining)} remaining"
            )
        return hashes, remaining, done

    def _log_metrics(self) -> None:
        """Log a summary of the collected performance metrics."""
        m = self.metrics
        logger.info(
            "Comparison finished: %d files scanned, %d hashed, %d embedded "
            "(%d cache hits, %d misses, %d errors, %d inaccessible dirs) "
            "in %.2fs (scan %.2fs, hashing %.2fs, %.1f files/s)",
            m.total_files, m.hashed_files, m.ml_embeddings, m.cache_hits,
            m.cache_misses, m.errors, m.inaccessible_dirs, m.total_time_seconds,
            m.scan_time_seconds, m.hash_time_seconds, m.files_per_second,
        )

    def run(self) -> None:
        """Main processing function that runs in a separate thread."""
        run_started = time.monotonic()
        logger.info(
            f"Starting comparison: folder={self.folder}, recursive={self.recursive}, "
            f"threshold={self.similarity_threshold}%, batch_size={self.batch_size}, "
            f"use_file_size={self.use_file_size}, use_ml={self.use_ml} "
            f"(ml_threshold={self.ml_threshold}%, ml_device={self.ml_device}), "
            f"workers={MAX_WORKERS}"
        )
        try:
            if not os.path.isdir(self.folder):
                self.signals.error.emit(
                    t('worker_dir_not_found', self.lang, path=self.folder))
                return

            # Early accessibility probe — catches offline network drives and
            # permission problems before the full scan
            access_error = self._check_folder_access()
            if access_error:
                self.signals.error.emit(access_error)
                return

            # Get all image files
            scan_started = time.monotonic()
            image_files = self._get_image_files(self.folder)
            self.metrics.scan_time_seconds = time.monotonic() - scan_started
            self.metrics.total_files = len(image_files)
            logger.info(
                f"Directory scan: {len(image_files)} image files found in "
                f"{self.metrics.scan_time_seconds:.2f}s "
                f"({self.metrics.inaccessible_dirs} inaccessible dirs)"
            )
            if not image_files:
                if self.metrics.inaccessible_dirs:
                    msg = t('worker_no_images_skipped', self.lang,
                            count=self.metrics.inaccessible_dirs)
                else:
                    msg = t('worker_no_images', self.lang)
                self.signals.finished.emit(msg, {})
                return

            total_files = len(image_files)
            self.signals.progress.emit(5)  # Initial progress

            if self.use_file_size:
                # File size comparison: only files sharing a size with at
                # least one other file can be duplicates
                size_groups = self._group_files_by_size(image_files)
                potential_duplicates = [
                    f for files in size_groups.values() if len(files) > 1 for f in files
                ]
            else:
                potential_duplicates = list(image_files)

            self.metrics.size_filtered_files = len(potential_duplicates)
            if self.use_file_size:
                logger.info(
                    f"Size pre-filter: {len(potential_duplicates)}/{total_files} "
                    f"candidates share a file size"
                )

            if not potential_duplicates:
                self.progress_manager.clear_progress()
                self.signals.finished.emit(
                    t('worker_no_size_candidates', self.lang), {})
                return

            # Update progress
            self.signals.progress.emit(10)

            # Resume previously saved progress for this folder, if any
            all_hashes, remaining_files, done = self._load_saved_progress(potential_duplicates)
            processed_files: Set[str] = set(done)
            remaining_set: Set[str] = set(remaining_files)

            logger.info(
                f"Found {total_files} image files, "
                f"{len(potential_duplicates)} candidates to process "
                f"({len(remaining_files)} remaining after resume)"
            )

            self._total_files = len(potential_duplicates)
            self._processed_count = len(done)

            # Process images in sequential batches; each batch is hashed in a
            # thread pool and progress is checkpointed between batches
            hash_started = time.monotonic()
            with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                for batch in self._iter_batches(remaining_files):
                    if self._stop_requested:
                        logger.info("Processing stopped by user")
                        self._save_progress(
                            ProgressState.PAUSED,
                            sorted(processed_files),
                            sorted(remaining_set),
                            all_hashes,
                        )
                        self.signals.paused.emit()
                        return

                    chunks = [
                        batch[i:i + CHUNK_SIZE]
                        for i in range(0, len(batch), CHUNK_SIZE)
                    ]
                    future_to_chunk = {
                        executor.submit(self._process_image_chunk, chunk): chunk
                        for chunk in chunks
                    }

                    batch_completed = True
                    for future in concurrent.futures.as_completed(future_to_chunk):
                        if self._stop_requested:
                            batch_completed = False
                            break

                        chunk = future_to_chunk[future]
                        try:
                            chunk_result = future.result()
                            for key, value in chunk_result.items():
                                if key in all_hashes:
                                    all_hashes[key].extend(value)
                                else:
                                    all_hashes[key] = value

                            processed_files.update(chunk)
                            remaining_set.difference_update(chunk)
                            self._processed_count = len(processed_files)
                            progress = min(95, 5 + int((self._processed_count / self._total_files) * 90))
                            self.signals.progress.emit(progress)

                        except Exception as e:
                            self.metrics.errors += 1
                            logger.error(f"Error processing chunk: {e}")
                            continue

                    # Checkpoint progress after every batch
                    if batch_completed:
                        self._save_progress(
                            ProgressState.PROCESSING,
                            sorted(processed_files),
                            sorted(remaining_set),
                            all_hashes,
                        )

            if self._stop_requested:
                self._save_progress(
                    ProgressState.PAUSED,
                    sorted(processed_files),
                    sorted(remaining_set),
                    all_hashes,
                )
                self.signals.paused.emit()
                return

            self.metrics.hash_time_seconds = time.monotonic() - hash_started
            logger.info(
                f"Hashing stage: {self.metrics.hashed_files} files hashed in "
                f"{self.metrics.hash_time_seconds:.2f}s "
                f"({self.metrics.cache_hits} cache hits, "
                f"{self.metrics.cache_misses} misses, "
                f"{self.metrics.errors} errors)"
            )

            # Optional ML similarity stage — computes neural network
            # embeddings for the candidate files; fails soft when the
            # torch/torchvision dependencies are not installed
            if self.use_ml:
                self._run_ml_embedding_stage(all_hashes)

            # Process duplicates
            logger.info("Processing duplicate groups...")
            cluster_started = time.monotonic()
            duplicates = self._process_duplicates(all_hashes)
            logger.info(
                f"Clustering: {len(duplicates)} duplicate groups built from "
                f"{len(all_hashes)} distinct hashes in "
                f"{time.monotonic() - cluster_started:.2f}s"
            )

            # Save cache
            self.hash_cache.save()

            # Finished — emit metrics and clear saved progress
            self.metrics.total_time_seconds = time.monotonic() - run_started
            self._log_metrics()
            self.signals.metrics_ready.emit(self.metrics.to_dict())
            self.progress_manager.clear_progress()

            # Emit finished signal
            self.signals.progress.emit(100)

            if duplicates:
                msg = t('worker_found_groups', self.lang, count=len(duplicates))
            else:
                msg = t('worker_no_duplicates', self.lang)
            if self.metrics.inaccessible_dirs:
                msg += t('worker_dirs_skipped', self.lang,
                         count=self.metrics.inaccessible_dirs)

            self.signals.finished.emit(msg, duplicates)

        except Exception as e:
            logger.error(f"Error in image comparison: {e}", exc_info=True)
            self.signals.error.emit(t('worker_error', self.lang, error=str(e)))
        finally:
            self.is_running = False
