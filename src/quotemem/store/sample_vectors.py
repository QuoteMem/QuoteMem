"""Ready vectors for the demo's local model, bound to its exact inputs and prompt form."""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Final

from quotemem.core.calibration import samples
from quotemem.core.errors import QuoteMemError
from quotemem.providers.canary import CANARY_TEXTS
from quotemem.store.finished import load_sample

MODEL: Final = "quotemem-qwen3-0.6b-q8-v1"
DIMENSIONS: Final = 1024
WEIGHTS: Final = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"
CALIBRATION_BINDING: Final = hashlib.sha256(
    json.dumps([MODEL, DIMENSIONS, samples()]).encode()).hexdigest()
VECTOR_PATH: Final = Path(__file__).with_name("sample.f16")
VECTOR: Final = struct.Struct(f"<{DIMENSIONS}e")
SCORES: Final = struct.Struct(f"<{len(samples())}d")


def inputs() -> list[str]:
    """Statements and readable sources, the startup probe, then all canaries."""
    return [*load_sample().texts(), "QuoteMem provider probe", *CANARY_TEXTS]


def header(texts: list[str], payload: bytes) -> bytes:
    """A readable line before the little-endian half vectors and calibration scores."""
    return json.dumps({
        "version": 1, "model": MODEL, "weights_sha256": WEIGHTS, "dimensions": DIMENSIONS,
        "server": "llama.cpp b13304", "prompt": "plain", "pooling": "last",
        "count": len(texts), "texts_sha256": hashlib.sha256(json.dumps(texts).encode()).hexdigest(),
        "calibration": CALIBRATION_BINDING, "payload_sha256": hashlib.sha256(payload).hexdigest(),
    }, sort_keys=True).encode() + b"\n"


def decode(raw: bytes, texts: Sequence[str], *,
           payload_bytes: int | None = None, label: str = "sample") -> bytes:
    """Refuse stale inputs, a mismatched model or a damaged bundle before using any row."""
    items = list(texts)
    length = len(items) * VECTOR.size + SCORES.size if payload_bytes is None else payload_bytes
    body = raw[-length:] if length else b""
    if len(body) != length or raw[:len(raw) - length] != header(items, body):
        raise QuoteMemError("binding_mismatch", f"Invalid {label} vectors. Reinstall QuoteMem.")
    return body


@cache
def _read() -> tuple[list[str], bytes]:
    texts = inputs()
    return texts, decode(VECTOR_PATH.read_bytes(), texts)


def sample_vectors() -> dict[str, list[float]]:
    """The exact plain strings accepted by the local embedding route."""
    texts, body = _read()
    return {text: list(VECTOR.unpack_from(body, i * VECTOR.size)) for i, text in enumerate(texts)}


def sample_scores() -> list[float]:
    """The calibration needs only cosines, so its input vectors stay out."""
    return list(SCORES.unpack_from(_read()[1], -SCORES.size))
