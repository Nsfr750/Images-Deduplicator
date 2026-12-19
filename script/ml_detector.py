"""
Machine-learning based image similarity detection.

Uses a pre-trained ResNet-18 (torchvision) as a feature extractor and
cosine similarity over the resulting embeddings to detect duplicate and
near-duplicate images that perceptual hashing can miss.

``torch`` and ``torchvision`` are optional dependencies: every public
entry point degrades gracefully when they are not installed, and the rest
of the application keeps working with the classic hash-based pipeline.
"""
import io
import json
import math
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from wand.image import Image as WandImage

from script.logger import logger

# Constants
ML_CACHE_FILE = Path("cache/ml_embeddings.json")
CACHE_EXPIRY_DAYS = 7  # Number of days to keep embedding cache entries
DEFAULT_ML_THRESHOLD = 95.0  # Cosine similarity threshold, in percent
MAX_ML_FILES = 3000  # Max files for ML clustering before falling back to hashes

# Lazily resolved at first use; None means "not checked yet"
_ml_available: Optional[bool] = None


def is_ml_available() -> bool:
    """Check whether the ML dependencies (torch and torchvision) are installed.

    The result is cached for the lifetime of the process.

    Returns:
        bool: True if both packages can be imported, False otherwise
    """
    global _ml_available
    if _ml_available is None:
        try:
            import torch  # noqa: F401
            import torchvision  # noqa: F401
            _ml_available = True
        except Exception:
            _ml_available = False
    return _ml_available


class EmbeddingCache:
    """Caches per-file ML embeddings on disk for faster subsequent runs."""

    def __init__(self, cache_file: Path = ML_CACHE_FILE):
        """Initialize the embedding cache.

        Args:
            cache_file: Path to the JSON file used to persist embeddings
        """
        self.cache_file = cache_file
        self.cache_dir = cache_file.parent
        self.cache: Dict[str, Dict] = {}
        self._load_cache()

    def _load_cache(self) -> None:
        """Load the cache from disk."""
        try:
            if not self.cache_file.exists():
                self.cache = {}
                return

            with open(self.cache_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                self.cache = data.get('embeddings', {})

            self.cleanup()

        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to load embedding cache: {e}")
            self.cache = {}

    def save(self) -> None:
        """Save the cache to disk."""
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with open(self.cache_file, 'w', encoding='utf-8') as f:
                json.dump({'embeddings': self.cache}, f)
        except IOError as e:
            logger.warning(f"Failed to save embedding cache: {e}")

    def get(self, file_path: str) -> Optional[List[float]]:
        """Get the cached embedding for the given file path."""
        try:
            entry = self.cache.get(file_path)
            if not entry:
                return None

            # Check if the file has been modified since caching
            if entry.get('mtime') != os.path.getmtime(file_path):
                return None

            # Check if the entry is expired
            cache_time = datetime.fromisoformat(entry['timestamp'])
            if datetime.now() - cache_time > timedelta(days=CACHE_EXPIRY_DAYS):
                return None

            return entry.get('embedding')

        except (OSError, KeyError, ValueError) as e:
            logger.debug(f"Embedding cache miss for {file_path}: {e}")
            return None

    def set(self, file_path: str, embedding: List[float]) -> None:
        """Store the embedding for the given file path."""
        try:
            mtime = os.path.getmtime(file_path)
            self.cache[file_path] = {
                'embedding': embedding,
                'mtime': mtime,
                'timestamp': datetime.now().isoformat(),
            }
        except OSError as e:
            logger.warning(f"Failed to cache embedding for {file_path}: {e}")

    def cleanup(self) -> None:
        """Remove expired cache entries."""
        expired_time = datetime.now() - timedelta(days=CACHE_EXPIRY_DAYS)
        to_remove = []

        for path, entry in self.cache.items():
            try:
                cache_time = datetime.fromisoformat(entry['timestamp'])
                if cache_time < expired_time:
                    to_remove.append(path)
            except (KeyError, ValueError):
                to_remove.append(path)

        for path in to_remove:
            self.cache.pop(path, None)

        if to_remove:
            logger.debug(f"Cleaned up {len(to_remove)} expired embedding cache entries")


class MLDuplicateDetector:
    """Detects similar images using neural network embeddings.

    Images are decoded with Wand (so every supported format works), passed
    through a pre-trained ResNet-18 backbone and compared by cosine
    similarity of their L2-normalized embeddings.
    """

    def __init__(self, cache_file: Optional[Path] = None,
                 device: Optional[str] = None, autoload: bool = True):
        """Initialize the detector.

        Args:
            cache_file: Path of the JSON embedding cache (default:
                ``cache/ml_embeddings.json``)
            device: Torch device to run inference on (default: CUDA when
                available, else CPU)
            autoload: Load the model immediately. Tests can pass False and
                inject a model/transform manually.
        """
        self._device = device
        self._torch = None
        self._model = None
        self._transform = None
        self.cache = EmbeddingCache(cache_file or ML_CACHE_FILE)
        self.available = False
        self.init_error: Optional[Exception] = None
        if autoload:
            self._load_model()

    def _load_model(self) -> None:
        """Load the ResNet-18 backbone and its preprocessing transform."""
        try:
            import torch
            from torchvision import models

            self._torch = torch
            if self._device is None:
                self._device = 'cuda' if torch.cuda.is_available() else 'cpu'

            weights = models.ResNet18_Weights.DEFAULT
            model = models.resnet18(weights=weights)
            # Drop the classifier head — the 512-dim pooled features are
            # used as the image embedding
            model.fc = torch.nn.Identity()
            model.eval()
            model.to(self._device)

            self._model = model
            self._transform = weights.transforms()
            self.available = True
            logger.info(f"ML duplicate detection enabled (device: {self._device})")

        except Exception as e:
            self.init_error = e
            self.available = False
            logger.warning(f"ML duplicate detection unavailable: {e}")

    def _decode_image(self, img_path: str):
        """Decode an image file to a torch tensor ``[C, H, W]`` (uint8).

        Uses Wand/ImageMagick for decoding so every supported format —
        including RAW — produces a PNG byte stream that torchvision can
        turn into a tensor.

        Args:
            img_path: Path to the image file

        Returns:
            A ``torch.Tensor`` with the decoded pixels

        Raises:
            Exception: When the image cannot be decoded
        """
        import torchvision.io

        with WandImage(filename=img_path) as img:
            if img.colorspace != 'srgb':
                img.transform_colorspace('srgb')
            img.format = 'PNG'
            buffer = io.BytesIO()
            img.save(file=buffer)

        data = buffer.getvalue()
        encoded = self._torch.frombuffer(bytearray(data), dtype=self._torch.uint8)
        return torchvision.io.decode_image(encoded)

    def _compute_embedding(self, img_path: str) -> Optional[List[float]]:
        """Compute the L2-normalized ResNet-18 embedding for one image.

        Args:
            img_path: Path to the image file

        Returns:
            The embedding as a list of floats, or None on errors
        """
        if not self.available:
            return None

        try:
            tensor = self._decode_image(img_path)

            # Normalize channel count to RGB
            if tensor.shape[0] == 1:
                tensor = tensor.repeat(3, 1, 1)
            elif tensor.shape[0] > 3:
                tensor = tensor[:3]

            batch = self._transform(tensor).unsqueeze(0).to(self._device)
            with self._torch.no_grad():
                features = self._model(batch)
                embedding = self._torch.nn.functional.normalize(
                    features, p=2, dim=1
                )
            return embedding[0].tolist()

        except Exception as e:
            logger.warning(f"ML embedding failed for {img_path}: {e}")
            return None

    def embedding_for(self, img_path: str) -> Optional[List[float]]:
        """Return the embedding for an image, using the cache when possible."""
        cached = self.cache.get(img_path)
        if cached is not None:
            return cached

        embedding = self._compute_embedding(img_path)
        if embedding is not None:
            self.cache.set(img_path, embedding)
        return embedding

    def compute_embeddings(
        self,
        paths: List[str],
        progress: Optional[Callable[[int, int], None]] = None,
        is_stopped: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, List[float]]:
        """Compute embeddings for a list of image files.

        Args:
            paths: Files to embed
            progress: Optional ``(done, total)`` callback
            is_stopped: Optional callback — return True to abort early

        Returns:
            Mapping of file path to embedding for every file that could
            be processed
        """
        embeddings: Dict[str, List[float]] = {}
        total = len(paths)

        for index, path in enumerate(paths):
            if is_stopped and is_stopped():
                break

            embedding = self.embedding_for(path)
            if embedding is not None:
                embeddings[path] = embedding

            if progress and (index % 10 == 0 or index == total - 1):
                progress(index + 1, total)

        self.cache.save()
        return embeddings

    @staticmethod
    def cosine_similarity(a: List[float], b: List[float]) -> float:
        """Cosine similarity between two embedding vectors (0.0–1.0)."""
        dot = norm_a = norm_b = 0.0
        for x, y in zip(a, b):
            dot += x * y
            norm_a += x * x
            norm_b += y * y
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return max(0.0, dot / math.sqrt(norm_a * norm_b))

    def similar_pairs(self, embeddings: Dict[str, List[float]],
                      threshold_pct: float) -> List[Tuple[str, str]]:
        """Find all file pairs whose embedding similarity meets the threshold.

        Uses a single tensor matmul when torch is loaded; falls back to a
        pure-Python loop otherwise (useful for tests and degraded setups).

        Args:
            embeddings: Mapping of file path to embedding
            threshold_pct: Similarity threshold as a percentage (0–100)

        Returns:
            List of ``(file_a, file_b)`` pairs above the threshold
        """
        files = list(embeddings.keys())
        if len(files) < 2:
            return []

        limit = threshold_pct / 100.0

        if self._torch is not None:
            matrix = self._torch.tensor(
                [embeddings[f] for f in files], device=self._device
            )
            similarity = matrix @ matrix.T
            indexes = (similarity >= limit).triu(diagonal=1).nonzero().tolist()
            return [(files[i], files[j]) for i, j in indexes]

        pairs = []
        for i, file_a in enumerate(files):
            for file_b in files[i + 1:]:
                if self.cosine_similarity(
                        embeddings[file_a], embeddings[file_b]) >= limit:
                    pairs.append((file_a, file_b))
        return pairs

    def cluster_files(self, embeddings: Dict[str, List[float]],
                      threshold_pct: float) -> List[List[str]]:
        """Cluster files into similarity groups via union-find.

        Args:
            embeddings: Mapping of file path to embedding
            threshold_pct: Similarity threshold as a percentage (0–100)

        Returns:
            List of file-path groups containing at least two files
        """
        parent = {f: f for f in embeddings}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for file_a, file_b in self.similar_pairs(embeddings, threshold_pct):
            parent[find(file_b)] = find(file_a)

        clusters: Dict[str, List[str]] = {}
        for file_path in embeddings:
            clusters.setdefault(find(file_path), []).append(file_path)
        return [files for files in clusters.values() if len(files) > 1]
