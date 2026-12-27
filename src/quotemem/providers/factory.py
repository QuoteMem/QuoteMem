"""Explicit composition of the small supported provider set; no provider registry."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import httpx

from quotemem.core.model_identity import ChatModelProfile
from quotemem.providers.adapters import (
    ChatCompletionsInference,
    JsonTransport,
    ModelStudioEmbedding,
    extract_request_effort,
)
from quotemem.providers.config import ProviderConfig, ProviderCredentials
from quotemem.providers.contracts import EmbeddingProvider, StructuredInferenceProvider
from quotemem.providers.deadline_transport import AsyncClientFactory
from quotemem.store.writer_mutex import ProgressCancellation


@runtime_checkable
class _EmbeddingTimeout(Protocol):
    """A routed client's local process timeout for ordinary embedding calls."""

    @property
    def embedding_timeout_ms(self) -> int | None: ...


@dataclass(frozen=True)
class Providers:
    """Provider instances sharing a caller-owned HTTP client lifecycle."""

    embedding: EmbeddingProvider
    inference: StructuredInferenceProvider
    interrupt_on: Callable[[ProgressCancellation], None]


def create_providers(
    config: ProviderConfig, credentials: ProviderCredentials, client: httpx.Client,
    *, async_client_factory: AsyncClientFactory | None = None,
    environment: Mapping[str, str] | None = None,
) -> Providers:
    """Compose selected adapters after explicit credential validation.

    Args:
        config: The workspace's provider configuration.
        credentials: The validated provider keys.
        client: The caller-owned HTTP client.
        async_client_factory: Its asynchronous counterpart for bounded calls.
        environment: Where each chat call reads its model
            (``ChatModelProfile.from_environment``), at the call; a mapping whose values
            change moves the next call to the new model. None calls the default model.
    """
    chat: Mapping[str, str] = {} if environment is None else environment
    studio = JsonTransport(
        client, config.model_studio_base_url, credentials.model_studio,
        async_client_factory=async_client_factory,
    )
    gateway = JsonTransport(
        client, config.openai_base_url, credentials.openai or "",
        async_client_factory=async_client_factory,
    )

    def interrupt_on(stop: ProgressCancellation) -> None:
        """Attach this service's stop after its synchronous opening probes."""
        if async_client_factory is not None:
            studio.stop = gateway.stop = stop

    return Providers(
        interrupt_on=interrupt_on,
        embedding=ModelStudioEmbedding(
            studio, timeout_ms=client.embedding_timeout_ms if isinstance(
                client, _EmbeddingTimeout) else None,
        ),
        inference=ChatCompletionsInference(
            gateway, config.inference_provider, extract_effort=extract_request_effort(),
            profile=lambda role: ChatModelProfile.from_environment(chat, role),
        ),
    )
