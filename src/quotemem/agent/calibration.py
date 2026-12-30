"""Calibrate through the same routed HTTP or command provider used by the store."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, Field

from quotemem.agent.local_embedding import LocalModel
from quotemem.agent.routing import ProviderRoutes
from quotemem.agent.settings import CANONICAL_EMBEDDING_BASE_URL
from quotemem.core.calibration import REFERENCE, Calibration, CalibrationError, fit, samples
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file
from quotemem.core.vector_score import UnitVector, cosine, unit_vector
from quotemem.providers.config import EMBEDDING_MODEL


class _Row(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    index: int = Field(ge=0)
    embedding: list[float]


class _Reply(BaseModel):
    model_config = ConfigDict(strict=True)

    model: str
    data: list[_Row]


class _Profile(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, extra="forbid")

    binding: str
    scores: list[float]
    fingerprint: str


def _measure(client: httpx.Client, routes: ProviderRoutes) -> list[float]:
    texts = list(dict.fromkeys(text for _, _, a, b, _ in samples() for text in (a, b)))
    vectors: dict[str, UnitVector] = {}
    command = routes.embedding.command
    width = 32 if command else 10
    for start in range(0, len(texts), width):
        batch = texts[start : start + width]
        response = client.post(
            CANONICAL_EMBEDDING_BASE_URL + "/embeddings",
            json={
                "model": EMBEDDING_MODEL,
                "input": batch,
                "dimensions": routes.dimensions,
                "encoding_format": "float",
            },
            timeout=command.timeout if command else 60,
        )
        response.raise_for_status()
        try:
            reply = _Reply.model_validate_json(response.content)
            rows = sorted(reply.data, key=lambda row: row.index)
            if reply.model != EMBEDDING_MODEL or len(rows) != len(batch):
                raise ValueError
            for i, row in enumerate(rows):
                if row.index != i or len(row.embedding) != routes.dimensions:
                    raise ValueError
                vectors[batch[i]] = unit_vector(row.embedding)
        except (ValueError, QuoteMemError, OverflowError):
            raise CalibrationError("Invalid model, vector or row order in calibration") from None
    return [cosine(vectors[a], vectors[b]) for _, _, a, b, _ in samples()]


def _save(path: Path, profile: _Profile) -> None:
    staged = path.with_suffix("." + secrets.token_hex(8))
    descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(profile.model_dump_json() + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def calibrate(client: httpx.Client, routes: ProviderRoutes) -> Calibration:
    """Reuse only a validated profile for this wire model, size and reference set.

    A read-only check may read a cache but never creates a store. The first start
    writes only cosines and digests. The store independently pins the fingerprint.
    """
    endpoint = routes.embedding
    if endpoint.model == EMBEDDING_MODEL and routes.dimensions == 1024 and not endpoint.command:
        return REFERENCE
    identity = [endpoint.model, routes.dimensions, samples()]
    binding = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    if isinstance(endpoint.command, LocalModel) and endpoint.command.files.cache is not None:
        from quotemem.store.sample_vectors import CALIBRATION_BINDING, sample_scores

        if binding != CALIBRATION_BINDING:
            raise CalibrationError("The demo calibration belongs to a different model")
        return fit(binding, sample_scores())
    directory = routes.calibration_dir
    path = directory / "calibration.json" if directory is not None else None
    if path is not None and path.exists():
        try:
            with os.fdopen(open_private_file(path, os.O_RDONLY), "rb") as stream:
                saved = _Profile.model_validate_json(stream.read())
            if binding == saved.binding:
                profile = fit(binding, saved.scores)
                if profile.fingerprint != saved.fingerprint:
                    raise ValueError
                return profile
        except ValueError:
            raise CalibrationError("Invalid cached calibration.json") from None
    scores = _measure(client, routes)
    profile = fit(binding, scores)
    if path is not None and routes.cache_calibration:
        _save(path, _Profile(binding=binding, scores=scores, fingerprint=profile.fingerprint))
    return profile
