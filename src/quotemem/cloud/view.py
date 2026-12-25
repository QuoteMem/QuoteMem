"""Approve a single read-only browser view. Never send a backup key to the browser."""

from __future__ import annotations

import json
import os
import time
from typing import TYPE_CHECKING, Any

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from quotemem.cloud.crypto import cj, hkdf, seal
from quotemem.cloud.formats import CloudError, b64u, unb64u
from quotemem.cloud.remote import RemoteTarget, digest
from quotemem.cloud.target import TargetFull, TargetUnavailable

if TYPE_CHECKING:
    from quotemem.cloud.service import CloudService

INFO = b"QuoteMem browser grant v1"
MAX_VIEW = 6 * 1024 * 1024
PENDING = "web/pending"
APPROVE = "web/approve"


def browser_code(account: str, session: str, public: str) -> str:
    """Both screens derive the code independently from the browser key and request."""
    unb64u(public, 65)
    if len(session) != 64 or bytes.fromhex(session).hex() != session:
        raise ValueError
    raw = digest(f"{account}.{session}.{public}".encode())
    return f"{int(raw[:8], 16) % 1_000_000:06d}"


def _ready(cloud: CloudService) -> tuple[RemoteTarget, str, int, int]:
    with cloud.lock:
        state = cloud.state
        if not cloud.enabled or not state or not state.head or state.replaced \
                or state.rotation or state.turning_off or state.pending_delete:
            raise CloudError("cloud_copy_missing")
        target = cloud.target()
        if not isinstance(target, RemoteTarget):
            raise CloudError("cloud_off")
        return target, state.head.sha256, state.head.epoch, state.head.counter


def pending(cloud: CloudService) -> list[dict[str, str]]:
    """Fetch requests only on an explicit local action."""
    target, head, _, _ = _ready(cloud)
    try:
        requests: list[dict[str, str]] = json.loads(target.call("pending", expected=head))
        return [{"session": item["session"], "public": item["public"],
                 "browser": item["browser"],
                 "code": browser_code(target.server.account, item["session"], item["public"])}
                for item in requests]
    except (KeyError, ValueError, TypeError, TargetUnavailable, TargetFull):
        raise CloudError("cloud_copy_missing") from None


def _memories(cloud: CloudService, user: str) -> bytes:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.memories import as_served, with_sources
    from quotemem.agent.privacy import Privacy
    from quotemem.api.memory_list import MemoryListRequestV1, MemoryListV1
    from quotemem.core.settings import OFF

    store = cloud.store
    if not isinstance(store, AgentStore):
        raise CloudError("service_unhealthy")
    # The copy's page hides privacy data, also of a service that keeps it.
    rules = Privacy.of_folder(cloud.data_dir, position=OFF)
    rows: list[dict[str, Any]] = []
    cursor = None
    while True:
        request = MemoryListRequestV1(user_id=user, cursor=cursor, limit=200)
        page = MemoryListV1.model_validate_json(store.list_memories(request))
        if page.pending_forget:
            raise CloudError("cloud_copy_missing")
        page = as_served(with_sources(page, cloud.data_dir, user, store.forget_mark(user)),
                         rules, user)
        for memory in page.memories:
            rows.append({"statement": memory.statement, "status": memory.status,
                         "created": memory.created_at_ms, "updated": memory.updated_at_ms,
                         "versions": memory.versions,
                         "source": memory.source.client if memory.source else None,
                         "quotes": [{"text": q.text, "at": q.said_at_ms} for q in memory.quotes]})
        cursor = page.next_cursor
        if not cursor:
            return cj(rows)
        if len(rows) > 20000:
            raise CloudError("cloud_folder_full")


def approve(cloud: CloudService, request: dict[str, Any]) -> dict[str, object]:
    """Bind one fresh view to the confirmed browser, local user and current signed head."""
    target, head, epoch, counter = initial = _ready(cloud)
    public, session = str(request["public"]), str(request["session"])
    try:
        browser = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64u(public, 65))
        ephemeral = ec.generate_private_key(ec.SECP256R1())
        shared = ephemeral.exchange(ec.ECDH(), browser)
        sender = b64u(ephemeral.public_key().public_bytes(Encoding.X962,
                                                         PublicFormat.UncompressedPoint))
        marks = cloud.read_marks()
        if marks is None or cloud.privacy_moved(*marks):
            raise CloudError("cloud_copy_missing")
        view = _memories(cloud, str(request["user_id"]))
        if len(view) > MAX_VIEW:
            raise CloudError("cloud_folder_full")
        expires = int(time.time()) + 3600
        binding = f"{target.server.account}.{session}.{public}.{head}.{epoch}.{counter}.{expires}"
        aad = binding.encode()
        wrap = hkdf(shared, salt=bytes.fromhex(session), info=INFO)
        key = os.urandom(32)
        nonce, wrapped = seal(wrap, key, aad)
        iv, sealed = seal(key, view, aad)
        grant = cj({"sender": sender, "nonce": b64u(nonce), "wrapped": b64u(wrapped),
                    "iv": b64u(iv), "sealed": b64u(sealed), "epoch": epoch,
                    "counter": counter, "head": head, "expires": expires})
        if cloud.read_marks() != marks or _ready(cloud) != initial:
            raise CloudError("cloud_copy_missing")
        target.call("grant", grant, expected=head, session=session, public=public)
    except (TargetUnavailable, TargetFull, ValueError, OSError):
        raise CloudError("cloud_copy_missing") from None
    return {"approved": True}
