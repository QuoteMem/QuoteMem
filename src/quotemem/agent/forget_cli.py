"""Direct forget through the authenticated listener, with one interactive preview."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import cast

import httpx

from quotemem.agent.client import (
    ListenerClient,
    head_revision,
    service_refusal,
    service_token,
    service_url,
    unreachable,
    verify_listener,
)
from quotemem.agent.forget_mentions import UNREAD
from quotemem.agent.settings import default_data_dir
from quotemem.api.memory_forget import CHOOSE
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_outcome import VERIFIED
from quotemem.core.terminal import notice, say

_CONFIRM = "yes"


def _say(answer: dict[str, object]) -> None:
    """The service's own words for the outcome, beside the JSON answer on standard output."""
    account = answer.get("account")
    if isinstance(account, dict) and isinstance(
            message := cast(dict[str, object], account).get("message"), str):
        say(message, error=True)


def run_forget(options: argparse.Namespace, user_id: str) -> int:
    """Resolve current revisions, show the entire plan and submit only on explicit consent."""
    ids = cast(list[str] | None, options.memory_ids)
    if ids is not None and (not 1 <= len(ids) <= 100 or len(set(ids)) != len(ids)):
        raise QuoteMemError("invalid_request", "Name 1 to 100 distinct memories")
    directory = (cast(Path | None, options.data_dir) or default_data_dir(os.environ)).expanduser()
    url = service_url(cast(str | None, options.url), os.environ, directory)
    token = service_token(url, directory, os.environ)
    seconds = cast(float, options.timeout_seconds)

    def post(path: str, body: dict[str, object]) -> dict[str, object]:
        with ListenerClient(timeout_seconds=seconds) as client:
            target = verify_listener(url, token, folder=directory, timeout_seconds=seconds,
                                     client=client)
            response = client.post(target + path, json=body,
                                   headers={"Authorization": f"Bearer {token}"})
        try:
            document = response.json()
        except ValueError:
            document = None
        if not isinstance(document, dict):
            raise QuoteMemError("service_unhealthy", "The service sent an unreadable answer")
        fields = cast(dict[str, object], document)
        if response.status_code != 200:
            if fields.get("code") == "revision_changed":
                notice(fields, error=True)
            raise service_refusal(fields, response.status_code)
        return fields

    request: dict[str, object] = {
        "schema_version": 1, "user_id": user_id, "client_session_id": "quotemem-cli",
        "request_id": f"forget-{secrets.token_hex(16)}"}
    try:
        if options.statement is not None:
            request["statement"] = options.statement
        elif ids is None:
            request["conversation"] = options.conversation
        else:
            entries: list[dict[str, str]] = []
            for memory in ids:
                history = post("/memory/history", {
                    "schema_version": 3, "user_id": user_id, "memory_id": memory})
                revision = head_revision(history, memory)
                if revision is None:
                    raise QuoteMemError("operation_conflict", "No readable current version")
                entries.append({"memory_id": memory, "expected_revision_id": revision})
            request["memory_ids"] = entries
        preview = post("/memory/forget/prepare", request)
        if preview.get("status") == CHOOSE:
            before = {key: preview[key] for key in ("forgotten", "withheld_spans", "message")
                      if preview.get(key)}
            if before:
                notice(before)
            notice(preview.get("choices"))
            print("Select numbers, all or none", file=sys.stderr, flush=True)
            reply = sys.stdin.readline().strip()
            if not reply:
                return 1
            request.update(choose_ref=preview.get("choose_ref"), statement=reply,
                           request_id=f"forget-{secrets.token_hex(16)}")
            preview = post("/memory/forget/prepare", request)
        confirmation = preview.pop("confirmation", None)
        notice(preview)
        _say(preview)
        if not isinstance(confirmation, dict):
            return 1
        print(f"Type {_CONFIRM} to forget this selection: ", end="", file=sys.stderr,
              flush=True)
        if sys.stdin.readline().strip() != _CONFIRM:
            print("Cancelled", file=sys.stderr)
            return 1
        try:
            result = post("/memory/forget/confirm", cast(dict[str, object], confirmation))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise
        except httpx.HTTPError:
            raise QuoteMemError("service_unhealthy", UNREAD) from None
        notice(result)
        _say(result)
        return 0 if result.get("status") == VERIFIED else 1
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise unreachable(url, directory) from None
    except httpx.HTTPError:
        raise QuoteMemError("service_unhealthy", "The service did not finish answering") from None
