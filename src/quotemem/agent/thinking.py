"""Learn how one chat endpoint turns off thinking from the replies to real calls."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from typing import Any, Final, cast

import httpx


@dataclass(frozen=True)
class Control:
    """One request field, or the initial omission under `none`."""

    name: str
    value: object

    def rejection(self, response: httpx.Response) -> str | None:
        """Return the field refusal, an empty string if unnamed, or None for other errors."""
        if not self.name or response.status_code not in (400, 422):
            return None
        try:
            body: object = response.json()
        except (ValueError, RecursionError):
            body = response.text
        if isinstance(body, dict):
            doc = cast(dict[str, Any], body)
            if not (doc.get("param") or doc.get("field") or doc.get("loc")):
                body = doc.get("error", doc.get("detail", doc))
        if isinstance(body, list):
            errors = cast(list[object], body)
            if len(errors) != 1:
                return None if errors else ""
            body = errors[0]
        if isinstance(body, dict):
            error = cast(dict[str, Any], body)
            param = error.get("param") or error.get("field") or error.get("loc")
            if isinstance(param, list):
                path = cast(list[object], param)
                param = ".".join(str(part) for part in path if part != "body")
            if isinstance(param, str) and param:
                if re.split(r"[.\[]", param)[0] != self.name:
                    return None
                return json.dumps(error)
            body = error.get("message", error.get("msg"))
        if not isinstance(body, str):
            return ""
        mention = re.search(rf"\b{self.name}\b", body, re.IGNORECASE)
        # An error about an earlier field can mention thinking as context.
        before = (body[:mention.start()] if mention else body).lower()
        names = re.findall(r"""['"`:]\s*(\w+)""", before)
        names.extend(re.findall(r"\b\w+_\w+\b", before))
        if names:
            sent = json.loads(response.request.content)
            if any(name in sent or name in _NAMES for name in names):
                return None
        return body if mention else ""


_BARE: Final = Control("", None)
_ENABLED: Final = Control("thinking", {"type": "enabled"})
_DISABLED: Final = Control("thinking", {"type": "disabled"})
_EFFORT: Final = Control("reasoning_effort", "none")
_CONTROLS: Final = (
    _DISABLED, Control("enable_thinking", False), _EFFORT,
    Control("reasoning", {"enabled": False}),
    Control("chat_template_kwargs", {"enable_thinking": False}),
)
_NAMES: Final = frozenset(control.name for control in _CONTROLS)
_EFFORTS: Final = ("minimal", "low", "medium", "high", "xhigh", "max")


class Thinking:
    """One model's next control. Concurrent answers can only retire what they tried."""

    def __init__(self, *, bare: bool) -> None:
        self._lock = threading.Lock()
        self._remaining = [_BARE, *_CONTROLS] if bare else list(_CONTROLS)
        self._enabled = True
        self._compared: Control | None = None
        self._working: Control | None = None

    @property
    def unavailable(self) -> bool:
        with self._lock:
            return not self._remaining and self._working is None

    def compare(self, sent: Control) -> bool:
        """Reserve one bare comparison for a control that has not worked yet."""
        with self._lock:
            if (self._compared is sent or self._working is sent or not self._remaining
                    or self._remaining[0] is not sent):
                return False
            self._compared = sent
            return True

    def apply(self, payload: dict[str, Any], *, high: bool, bare: bool = False,
              refused: tuple[Control, ...] = ()) -> Control | None:
        """Write one control and remember which one this particular call tested."""
        for name in _NAMES:
            payload.pop(name, None)
        if bare:
            return None
        with self._lock:
            if high:
                payload["reasoning_effort"] = "high"
                sent = _ENABLED if self._enabled else None
            else:
                # Once the alternatives run out, keep the last control that worked.
                sent = self._remaining[0] if self._remaining else self._working
        # A recovered field can already have been refused on this request.
        if sent in refused:
            return None
        if sent is not None and sent.name:
            payload[sent.name] = sent.value
        return sent

    def advance(self, sent: Control, refusal: str | None = None) -> bool:
        """Retire a rejected or ineffective control once, even with requests in flight."""
        with self._lock:
            if sent is _ENABLED:
                if not self._enabled:
                    return False
                self._enabled = False
                if _DISABLED in self._remaining:
                    self._remaining.remove(_DISABLED)
                return True
            if not self._remaining or self._remaining[0] is not sent:
                return False
            if refusal == "" and self._working is sent:
                return False
            self._remaining.pop(0)
            if refusal is not None:
                if sent is _DISABLED:
                    self._enabled = False
                if sent is _EFFORT:
                    offered = set(re.findall(r"\w+", refusal.lower()))
                    lowest = next((value for value in _EFFORTS if value in offered), None)
                    if lowest is not None:
                        self._remaining.insert(0, Control(sent.name, lowest))
            return True

    def observe(self, sent: Control, reply: dict[str, Any], tokens: int) -> None:
        """A usable answer can still show that the provider ignored the field."""
        if sent is _ENABLED:
            return
        if tokens:
            self.advance(sent)
            return
        choices = reply.get("choices")
        if not isinstance(choices, list):
            return
        answered = False
        for choice in cast(list[Any], choices):
            if not isinstance(choice, dict):
                continue
            message = cast(dict[str, Any], choice).get("message")
            if isinstance(message, dict):
                fields = cast(dict[str, Any], message)
                answered = answered or bool(fields.get("content") or fields.get("tool_calls"))
                if fields.get("reasoning_content") or fields.get("reasoning"):
                    self.advance(sent)
                    return
        if sent.name and answered:
            with self._lock:
                # A late answer can supply a fallback but cannot displace a newer one.
                current = bool(self._remaining) and self._remaining[0] is sent
                if self._working is None or current:
                    self._working = sent
