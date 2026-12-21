"""Production-ready analysis cache for PyCodeR.

Features:
* Atomic cache writes (write to temp file, then rename).
* Cache schema versioning (detects and migrates/stale-invalidates old formats).
* Per-project cache isolation (cache directory is configurable).
* Corrupted-cache recovery (invalid JSON is silently ignored and rewritten).
* Concurrent execution safety (atomic rename avoids partial reads).
* Cache statistics (hits, misses, size, entry count).
* CLI subcommands: ``cache stats``, ``cache clear``.

The cache keys results by the SHA-256 hash of the file content.  A file is
considered cache-hit only if its content hash matches the stored entry.
Modification time is used as a secondary fast-check but is not the authority.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Dict, Optional, Any, List

# Cache schema version.  Increment when the cache format changes.
CACHE_SCHEMA_VERSION = 2


class CacheStats:
    """Cache usage statistics."""

    def __init__(self):
        self.hits: int = 0
        self.misses: int = 0
        self.errors: int = 0

    @property
    def total(self) -> int:
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        if self.total == 0:
            return 0.0
        return self.hits / self.total

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "errors": self.errors,
            "total": self.total,
            "hit_rate": round(self.hit_rate, 4),
        }


class AnalysisCache:
    """
    Disk-backed cache for analysis results.

    Parameters:
        cache_dir: Directory for cache files.  Defaults to ``.pycoder-cache``
            in the current working directory.
        context_hash: Hash of the analysis configuration (enabled rules,
            rule severities, schema version).  Results are only reused when the
            context matches, so config/rule changes invalidate the cache.
    """

    def __init__(self, cache_dir: str = ".pycoder-cache",
                 context_hash: Optional[str] = None):
        self.cache_dir = Path(cache_dir)
        self.metadata_file = self.cache_dir / "metadata.json"
        self.stats = CacheStats()
        self._schema_version = CACHE_SCHEMA_VERSION
        self.context_hash = context_hash
        self._ensure_dir()
        self.metadata = self._load_metadata()

    # ------------------------------------------------------------------
    # Directory / metadata
    # ------------------------------------------------------------------

    def _ensure_dir(self) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def _load_metadata(self) -> Dict[str, Any]:
        try:
            with open(self.metadata_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {}
            return data
        except (OSError, json.JSONDecodeError, ValueError):
            # Corrupted metadata: start fresh.
            return {}

    def _save_metadata(self) -> None:
        self._atomic_write_json(self.metadata_file, self.metadata)

    @staticmethod
    def _atomic_write_json(path: Path, data: Any) -> None:
        """Write JSON atomically via temp file + rename."""
        tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)  # type: ignore[attr-defined]
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Hashing
    # ------------------------------------------------------------------

    @staticmethod
    def compute_content_hash(filepath: str) -> str:
        """SHA-256 of the file contents."""
        h = hashlib.sha256()
        with open(filepath, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
        return h.hexdigest()

    def get_cache_path(self, content_hash: str) -> Path:
        """Cache file path, scoped by context hash so config changes don't
        reuse stale results computed under a different configuration."""
        if self.context_hash:
            return self.cache_dir / f"{content_hash}.{self.context_hash[:12]}.json"
        return self.cache_dir / f"{content_hash}.json"

    def _context_matches(self, entry: Dict[str, Any]) -> bool:
        """Return True if the cached entry was computed under the same context."""
        if self.context_hash is None:
            return True
        return entry.get('context_hash') == self.context_hash

    # ------------------------------------------------------------------
    # Cache operations
    # ------------------------------------------------------------------

    def is_cached(self, filepath: str) -> bool:
        """Return True if a valid, non-stale cache entry exists for ``filepath``."""
        try:
            content_hash = self.compute_content_hash(filepath)
        except OSError:
            self.stats.errors += 1
            return False

        cache_file = self.get_cache_path(content_hash)
        if not cache_file.exists():
            self.stats.misses += 1
            return False

        # If the analysis configuration changed since this entry was cached,
        # treat it as a miss (dependency-aware invalidation).
        entry = self.metadata.get(filepath, {})
        if not self._context_matches(entry):
            self.stats.misses += 1
            return False

        # Secondary check: mtime as a fast invalidation hint.
        stored_mtime = entry.get('mtime', 0)
        try:
            current_mtime = Path(filepath).stat().st_mtime
        except OSError:
            self.stats.errors += 1
            return False

        if stored_mtime and stored_mtime != current_mtime:
            self.stats.misses += 1
            return False

        # Verify the cache entry is readable and matches the current schema.
        try:
            with open(cache_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("not a dict")
            if data.get('schema_version') != self._schema_version:
                self.stats.misses += 1
                return False
        except (OSError, json.JSONDecodeError, ValueError):
            # Corrupted cache entry: ignore and treat as miss.
            self.stats.errors += 1
            try:
                cache_file.unlink(missing_ok=True)  # type: ignore[attr-defined]
            except OSError:
                pass
            self.stats.misses += 1
            return False

        self.stats.hits += 1
        return True

    def get(self, filepath: str) -> Optional[Any]:
        """Retrieve cached analysis results for ``filepath``."""
        try:
            content_hash = self.compute_content_hash(filepath)
        except OSError:
            self.stats.errors += 1
            return None

        cache_file = self.get_cache_path(content_hash)
        try:
            with open(cache_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            entry = self.metadata.get(filepath, {})
            if (isinstance(data, dict)
                    and data.get('schema_version') == self._schema_version
                    and self._context_matches(entry)):
                self.stats.hits += 1
                return data.get('results')
        except (OSError, json.JSONDecodeError, ValueError):
            self.stats.errors += 1
            try:
                cache_file.unlink(missing_ok=True)
            except OSError:
                pass
        self.stats.misses += 1
        return None

    def set(self, filepath: str, data: Any) -> None:
        """Store analysis results in the cache, keyed by content hash."""
        try:
            content_hash = self.compute_content_hash(filepath)
            mtime = Path(filepath).stat().st_mtime
        except OSError:
            return

        cache_file = self.get_cache_path(content_hash)
        payload = {
            'schema_version': self._schema_version,
            'filepath': filepath,
            'content_hash': content_hash,
            'context_hash': self.context_hash,
            'mtime': mtime,
            'cached_at': time.time(),
            'results': data,
        }

        try:
            self._atomic_write_json(cache_file, payload)
        except OSError:
            self.stats.errors += 1
            return

        self.metadata[filepath] = {
            'mtime': mtime,
            'hash': content_hash,
            'context_hash': self.context_hash,
            'schema_version': self._schema_version,
        }
        self._save_metadata()

    def clear(self) -> None:
        """Remove all cache entries and reset metadata."""
        try:
            shutil.rmtree(self.cache_dir, ignore_errors=True)
        except OSError:
            pass
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.metadata = {}
        self._save_metadata()
        self.stats = CacheStats()

    # ------------------------------------------------------------------
    # Statistics / introspection
    # ------------------------------------------------------------------

    def stats_report(self) -> Dict[str, Any]:
        """Return cache statistics plus on-disk info."""
        entry_count = 0
        total_size = 0
        try:
            for f in self.cache_dir.iterdir():
                if f.is_file() and f.suffix == '.json':
                    entry_count += 1
                    try:
                        total_size += f.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass

        return {
            "cache_dir": str(self.cache_dir),
            "schema_version": self._schema_version,
            "entries": entry_count,
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 3),
            "stats": self.stats.to_dict(),
        }

    def __repr__(self) -> str:
        return f"AnalysisCache(dir={self.cache_dir}, entries={self.stats_report()['entries']})"


def cache_stats(cache_dir: str = ".pycoder-cache") -> Dict[str, Any]:
    """Convenience: return cache statistics for a directory."""
    cache = AnalysisCache(cache_dir)
    return cache.stats_report()
