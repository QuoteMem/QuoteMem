"""Explicit, resumable acquisition of revision-and-hash-pinned public benchmark files."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from pathlib import Path
from urllib.parse import urlsplit

from quotemem.agent import downloads
from quotemem.agent.downloads import Download, DownloadError, Problem, Source
from quotemem.bench.bundle import DatasetBundleSource, DatasetPart, bundle_part_path
from quotemem.bench.datasets import BenchmarkSource, DatasetSource
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import lock_exclusive, open_regular_file


def _regular_size(path: Path) -> int | None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or (
        getattr(metadata, "st_file_attributes", 0) & 0x400
    ):
        raise QuoteMemError("dataset_hash_mismatch",
                            "Dataset paths must be singly linked regular files")
    return metadata.st_size


def _verified(path: Path, source: DatasetSource | DatasetPart) -> bool:
    if _regular_size(path) != source.size_bytes:
        return False
    descriptor = open_regular_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != source.size_bytes:
            return False
        return hashlib.file_digest(stream, "sha256").hexdigest() == source.sha256


def download_dataset(source: BenchmarkSource, path: Path) -> None:
    """Acquire one exact public file, preserving partial bytes and rejecting changed artifacts.

    The transfer is the shared one (``agent/downloads.py``): it resumes, retries and checks.

    Args:
        source (DatasetSource): Explicit HTTPS publisher URL with its immutable revision,
            expected size, and SHA256 from the checked source manifest.
        path (Path): Task-owned regular output file. Partial state uses the adjacent
            `.part` file; an existing verified regular final file is reused without
            network access. Symlinks and special files are rejected.

    Returns:
        None: Verified bytes are atomically published without replacing a destination.

    Raises:
        QuoteMemError: If the destination is occupied by different bytes, another downloader
            owns it, disk space is insufficient, or transfer or checksum verification fails.
            A destination created during transfer and the verified partial are both preserved
            on conflict, including when their bytes match. Partial bytes remain available for
            a later explicit resume, unless they are not the publisher's.
    """
    if isinstance(source, DatasetBundleSource):
        source = DatasetBundleSource.model_validate(source.model_dump())
        for part in source.parts:
            _download_file(part, bundle_part_path(path, part), revision=source.revision)
    else:
        _download_file(source, path, revision=source.revision)


def _download_file(source: DatasetSource | DatasetPart, path: Path, *, revision: str) -> None:
    parts = urlsplit(source.url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or revision not in parts.path
    ):
        raise QuoteMemError("dataset_source_invalid",
                            "Dataset acquisition requires a pinned HTTPS URL")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = downloads.partial(path)
    item = Download(path.name, source.size_bytes, source.sha256,
                    (Source(parts.hostname, source.url, None),))
    lock_path = path.with_name(path.name + ".download.lock")
    try:
        descriptor = open_regular_file(lock_path, os.O_RDWR | os.O_CREAT)
        with os.fdopen(descriptor, "a+b") as lock:
            if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
                raise QuoteMemError("dataset_download_failed",
                                    "Dataset lock must be a regular file")
            try:
                lock_exclusive(lock.fileno())
            except BlockingIOError:
                raise QuoteMemError(
                    "dataset_download_busy", "Another downloader owns this destination"
                ) from None
            if _regular_size(path) is not None:
                if _verified(path, source):
                    return
                raise QuoteMemError(
                    "dataset_hash_mismatch", "Existing dataset differs from its manifest"
                )
            _regular_size(partial)
            if shutil.disk_usage(path.parent).free < (
                    downloads.missing(path, item) + 64 * 1024 * 1024):
                raise QuoteMemError(
                    "dataset_disk_insufficient", "Dataset download lacks a safety reserve"
                )
            descriptor = open_regular_file(partial, os.O_RDWR | os.O_CREAT)
            with os.fdopen(descriptor, "r+b") as output:
                downloads.fill(item, output)
                os.fsync(output.fileno())
            try:
                os.link(partial, path, follow_symlinks=False)
            except FileExistsError:
                raise QuoteMemError(
                    "dataset_hash_mismatch", "Dataset destination appeared during acquisition"
                ) from None
            partial.unlink()
    except QuoteMemError:
        raise
    except DownloadError as error:
        if error.problem is Problem.CHECKSUM:
            raise QuoteMemError(
                "dataset_hash_mismatch", "Downloaded dataset differs from its manifest"
            ) from None
        raise QuoteMemError(
            "dataset_download_failed", "Dataset transfer failed; partial bytes retained"
        ) from None
    except OSError:
        raise QuoteMemError(
            "dataset_download_failed", "Dataset transfer failed; partial bytes retained"
        ) from None
