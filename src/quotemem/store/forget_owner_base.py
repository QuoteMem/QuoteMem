"""What the parts of the forget owner read from one another: a type-only base."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from typing import Any

    from quotemem.core.forget_state import ForgetRewordV1
    from quotemem.store.entity_ops import Row, TxnRows
    from quotemem.store.forget_run import _Forgotten
    from quotemem.store.writer import Writer

    class ForgetOwnerBase:
        """What one part of `ForgetOwner` uses from another (type checking only)."""

        _clock: Callable[[], int]
        _writer: Writer

        @staticmethod
        def _wording_words(statement: str, wording: ForgetRewordV1,
                           forgotten: _Forgotten) -> frozenset[str] | None:
            ...

        def _pages(self, query: Any) -> Iterable[Row]:
            ...

        def _revisions(self, txn: TxnRows, memory_id: str) -> list[Row]:
            ...
else:

    class ForgetOwnerBase:
        """What one part of `ForgetOwner` uses from another (type checking only)."""
