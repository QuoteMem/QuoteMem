"""Report completed rows of an opening scan without exposing their contents."""

from collections.abc import Callable, Iterable, Iterator

type RowProgress = Callable[[int], None]


def counted[T](rows: Iterable[T], report: RowProgress | None) -> Iterator[T]:
    """Report batch sizes after the caller has processed their rows."""
    if report is None:
        yield from rows
        return
    batch = 0
    for row in rows:
        yield row
        batch += 1
        if batch == 128:
            report(batch)
            batch = 0
    if batch:
        report(batch)
