"""Incremental symbol and repository metadata indexer."""

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path

from velune.cognition.firewall import CognitiveFirewall
from velune.core.background import raise_if_stopping
from velune.core.pyast import parse_or_none
from velune.repository.file_scan import sha256_file as _sha256_file
from velune.repository.parser import RepositorySnapshotParser
from velune.repository.scanner import FilesystemScanner
from velune.repository.schemas import (
    MAX_STRUCTURAL_PARSE_BYTES,
    PARSER_VERSION,
    RepositoryFile,
    RepositoryLanguage,
    RepositorySnapshot,
    RepositorySymbol,
    is_generated_content,
)

logger = logging.getLogger("velune.repository.indexer")


class SecretFileDetector:
    """Detects files that are likely to contain credentials or private keys.

    Checks are layered: filename patterns first (fast, no I/O), then file
    extension, then an optional shallow content scan of the first 500 chars.
    The content scan is only used by callers that have already read the file
    for another purpose — the indexer never reads a file solely to check it.
    """

    SECRET_PATTERNS = [
        ".env",
        ".env.local",
        ".env.production",
        ".env.staging",
        ".env.development",
        "id_rsa",
        "id_dsa",
        "id_ed25519",
        "id_ecdsa",
        ".netrc",
        ".aws/credentials",
        "credentials.json",
        "master.key",
        "master.passphrase",
        "service-account.json",
        "gcp-credentials.json",
    ]
    SECRET_EXTENSIONS = [".pem", ".key", ".p12", ".pfx", ".crt", ".cer"]
    SECRET_CONTENT_PATTERNS = [
        "PRIVATE KEY",
        "BEGIN RSA PRIVATE",
        "BEGIN EC PRIVATE",
        "AWS_SECRET_ACCESS_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
    ]

    def is_likely_secret(self, file_path: str, content: str | None = None) -> bool:
        """Return True if the file looks like a secrets/credentials file.

        Args:
            file_path: Relative or absolute path string (forward-slashes preferred).
            content: Optional file content — only first 500 chars are scanned.
        """
        normalised = file_path.replace("\\", "/")
        name = normalised.split("/")[-1]
        suffix = ("." + name.rsplit(".", 1)[-1]).lower() if "." in name else ""

        # 1. Filename / path suffix match
        for pattern in self.SECRET_PATTERNS:
            if "/" in pattern:
                # Path-component pattern (e.g. ".aws/credentials")
                if normalised.endswith(pattern):
                    return True
            elif name == pattern:
                return True

        # 2. Extension match
        if suffix in self.SECRET_EXTENSIONS:
            return True

        # 3. Shallow content scan
        if content is not None:
            excerpt = content[:500]
            for marker in self.SECRET_CONTENT_PATTERNS:
                if marker in excerpt:
                    return True

        return False

    def get_warning(self, file_path: str) -> str:
        return f"SECURITY: '{file_path}' looks like a secrets file and was not indexed."


class RepositoryIndexer:
    """Orchestrates multi-file symbol indexing and caches hashes for incremental indexing."""

    def __init__(
        self,
        root_path: Path,
        cache_path: Path | None = None,
        firewall: CognitiveFirewall | None = None,
    ) -> None:
        self.root_path = root_path.resolve()
        self.cache_path = cache_path or self.root_path / ".velune" / "index_cache.json"
        self.parser = RepositorySnapshotParser()
        self.scanner = FilesystemScanner(self.root_path)
        self.firewall = firewall or CognitiveFirewall()
        self.secret_detector = SecretFileDetector()
        # Optional progress hook: called with (processed: int, total: int, rel_path: str)
        # after each file is indexed. Assign before calling index().
        self.progress_callback: Callable[[int, int, str], None] | None = None

    def index(self, force: bool = False) -> RepositorySnapshot:
        """Indexes the workspace, loading cached results incrementally for unmodified files."""
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache = {} if force else self._load_cache()
        new_cache: dict[str, dict] = {}
        files: list[RepositoryFile] = []
        excluded_paths: list[str] = []
        sanitized_paths: list[str] = []

        code_files = self.scanner.scan_code_files()
        processed = 0

        for file_path in code_files:
            # Before the cache is written, so the last complete one stays in place.
            raise_if_stopping()
            rel_path = str(file_path.relative_to(self.root_path)).replace("\\", "/")

            # SECURITY: hard gate — never index secret/credential files, even if
            # they somehow passed the scanner's .veluneignore filter.
            if self.secret_detector.is_likely_secret(rel_path):
                logger.warning(self.secret_detector.get_warning(rel_path))
                excluded_paths.append(rel_path)
                continue

            try:
                record, entry = self._index_file(
                    file_path, rel_path, cache.get(rel_path), sanitized_paths
                )
                files.append(record)
                new_cache[rel_path] = entry
            except Exception:
                # Gracefully ignore parsing failures of single files
                pass
            finally:
                processed += 1
                if self.progress_callback is not None:
                    self.progress_callback(processed, len(code_files), rel_path)

        self._save_cache(new_cache)

        if sanitized_paths:
            logger.warning(
                "%d file(s) sanitized during indexing due to suspected prompt"
                " injection patterns — run with --verbose for the file list.",
                len(sanitized_paths),
            )

        symbols = [symbol for record in files for symbol in record.symbols]
        return RepositorySnapshot(
            root_path=str(self.root_path),
            files=files,
            symbols=symbols,
            edges=[],  # Edges are derived and resolved by Grapher
            summary={
                "total_files": len(files),
                "total_symbols": len(symbols),
                "languages": self._compile_language_summary(files),
                "excluded_paths": excluded_paths,
                "sanitized_paths": sanitized_paths,
            },
        )

    def _load_cache(self) -> dict[str, dict]:
        """The last saved index, or an empty one when it is missing or unreadable."""
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_cache(self, cache: dict[str, dict]) -> None:
        """Write-then-rename, so a concurrent reader (the turn path) never sees a
        half-written cache and mistakes it for "no index"."""
        tmp_path = self.cache_path.with_suffix(".json.tmp")
        try:
            try:
                # dumps, not dump: only dumps uses the C encoder, and nobody reads this by eye.
                tmp_path.write_text(json.dumps(cache), encoding="utf-8")
                os.replace(tmp_path, self.cache_path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)  # keep the last valid cache, drop the partial
                raise
        except Exception:
            pass

    def _index_file(
        self, file_path: Path, rel_path: str, cached: dict | None, sanitized_paths: list[str]
    ) -> tuple[RepositoryFile, dict]:
        """One file's record and its cache entry, reused from *cached* when unchanged."""
        sha = self._compute_sha256(file_path)
        size_bytes = file_path.stat().st_size

        if (
            cached
            and cached.get("sha256") == sha
            and cached.get("parser_version") == PARSER_VERSION
        ):
            symbols = [RepositorySymbol(**s) for s in cached.get("symbols", [])]
            language = RepositoryLanguage(cached.get("language", "unknown"))
            metadata = cached.get("metadata", {})
            entry = cached
        else:
            language = self.parser._detect_language(file_path)
            if size_bytes > MAX_STRUCTURAL_PARSE_BYTES:
                # Recorded but never read, so one oversized vendored/generated file
                # can't dominate parse time or symbol counts.
                symbols = []
                metadata = {
                    "opaque": True,
                    "opaque_reason": "exceeds structural parse size limit",
                }
            else:
                symbols, metadata = self._parse_file(file_path, rel_path, sanitized_paths)
            entry = {
                "sha256": sha,
                "language": language.value,
                "size_bytes": size_bytes,
                "symbols": [s.model_dump() for s in symbols],
                "metadata": metadata,
                "parser_version": PARSER_VERSION,
            }

        record = RepositoryFile(
            path=rel_path,
            language=language,
            size_bytes=size_bytes,
            sha256=sha,
            symbols=symbols,
            metadata=metadata,
        )
        return record, entry

    def _parse_file(
        self, file_path: Path, rel_path: str, sanitized_paths: list[str]
    ) -> tuple[list[RepositorySymbol], dict]:
        """Read one file, neutralize suspected injection, and extract its symbols."""
        code = file_path.read_text(encoding="utf-8", errors="ignore")
        metadata: dict = {}

        # SECURITY: Scan for injection before any processing.
        # Parsed once for both the firewall and the symbol parser.
        tree = parse_or_none(code) if file_path.suffix.lower() == ".py" else None
        scan_result = self.firewall.scan_file_for_injection(str(file_path), code, tree)
        if not scan_result["is_safe"]:
            tree = None  # it describes the original text, not the sanitized one
            # DEBUG per-file, not WARNING: scanning Velune's own source (e.g. the
            # firewall's own pattern definitions) nearly always trips this as a
            # false positive. index() logs one summarized count instead.
            logger.debug(
                "Potential prompt injection in %s — using sanitized version",
                rel_path,
            )
            code = scan_result["neutralized_content"]
            metadata["injection_risk"] = True
            sanitized_paths.append(rel_path)

        if is_generated_content(code):
            # Its symbols are noise: it is meant to be regenerated, not hand-edited.
            metadata["opaque"] = True
            metadata["opaque_reason"] = "detected generated-file marker"
            return [], metadata

        symbols, _edges = self.parser.parse(file_path, code, tree)
        return symbols, metadata

    def _compute_sha256(self, file_path: Path) -> str:
        return _sha256_file(file_path)

    def _compile_language_summary(self, files: list[RepositoryFile]) -> dict[str, int]:
        """Summarizes counting of files grouped by programming language."""
        counts: dict[str, int] = {}
        for f in files:
            counts[f.language.value] = counts.get(f.language.value, 0) + 1
        return counts
