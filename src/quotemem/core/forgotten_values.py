"""The forgotten values a store that kept secrets checks in every commit of user text.

In a store that keeps or kept secrets (``QUOTEMEM_PRIVACY_DATA``), a forget of a kept value
marks it (``agent.secret_registry``) and its sweep removes what was said before the mark
(``agent.value_sweeps``). What the store writes after the mark is checked here, inside the
Writer's critical section of the commit that writes it, against the marks as they stand
then:

- the ordering commit of an Add (``Writer.commit_add``) withholds, in the Evidence it
  writes, each occurrence of a marked value said before the mark: the Add was received
  before it, or the message's own time is before it;
- a fact's commit (``store.component_commit``) refuses a fact (``denied_by_forget``) that
  holds a marked value said before the mark, in its statement, keywords, naming or quotes,
  and withholds that value in the Evidence its quotes cite.

A sweep publishes its mark under the Writer mutex before it reads what to remove, so every
commit either finished before the sweep read the store (the sweep removes what it wrote)
or checks the mark itself. A part ordered after a mark was checked when it was ordered, so
an occurrence it still shows was said after the mark.

The same rules say where a value stands in the person's own words that a forget may not
leave (`ForgottenValues.left_marks`, ``ForgetOwner._as_left``).

Withheld bytes are filled and sealed in the same commit (``store.withheld_bytes``) with the
reason ``forgotten_value``. A store whose folder never kept secrets has no port and takes
none of these steps. A store that kept secrets needs its port to store an Add
(`require_port`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Protocol

from quotemem.core.errors import QuoteMemError

PORT_MARKER: Final = "kept-values.json"
"""Written in a store's directory once its folder keeps secrets: the store then needs its
port (`require_port`) to store an Add."""


class ForgottenValues(Protocol):
    """A store's forgotten values, as its commits check them."""

    def active(self, scope_id: str) -> bool:
        """Whether the scope has a value marked (the checks below find nothing otherwise)."""
        ...

    def evidence(self, scope_id: str, received_at: int | None,
                 rows: Sequence[Mapping[str, Any]]) -> dict[str, list[tuple[int, int]]]:
        """The byte ranges (message coordinates) of each part to withhold in the Evidence
        one Add is ordering: every part of every message of the Add, with the time the Add
        was received (None: unknown, read as before every mark)."""
        ...

    def fact(self, scope_id: str, texts: Sequence[str],
             quotes: Sequence[tuple[Mapping[str, Any], int, int]],
             parts: Sequence[Mapping[str, Any]],
             ) -> tuple[bool, dict[str, list[tuple[int, int]]]]:
        """Whether a fact holds a marked value said before its mark, and the byte ranges of
        the Evidence its quotes cite to withhold: ``texts`` are its statement, keywords and
        names, ``quotes`` each quoted part with the quote's byte range, ``parts`` every part
        of the messages its quotes cite."""
        ...

    def left_marks(self, scope_id: str, text: str) -> Sequence[Mark]:
        """Where a value stands in ``text``, the person's words, that the store may not keep
        for good: apart and in order."""
        ...


type Mark = tuple[int, int, str]
"""The characters of a text where a value stands, and the mark that takes its place."""


def marked(text: str, marks: Iterable[Mark]) -> str:
    """``text`` with each of ``marks`` in its place."""
    out, cursor = list[str](), 0
    for start, end, mark in marks:
        out.extend((text[cursor:start], mark))
        cursor = end
    return "".join((*out, text[cursor:]))


def require_port(directory: Path | None, port: ForgottenValues | None) -> None:
    """Refuse to store an Add in a store that kept secrets without its port.

    Raises:
        QuoteMemError: ``service_unhealthy`` when ``directory`` holds `PORT_MARKER` and
            ``port`` is None.
    """
    if port is None and directory is not None and (directory / PORT_MARKER).exists():
        raise QuoteMemError("service_unhealthy",
                            "This store kept secrets; open it with the agent service")
