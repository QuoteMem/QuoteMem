"""A persistent hash trie of row digests: the identity of a set of rows, kept by path copies.

A `RecallSnapshot` root names the rows it holds by one digest per projection
kind. A flat digest of every row has to read every row again whenever one of
them changes. This trie keeps a digest in every node instead, so a change
computes only the nodes between the changed row and the top, and every other
node is shared with the trie it came from.

The shape is a function of the set of keys alone, never of the order of the
changes that produced it:

- a row's position is the hexadecimal SHA-256 of its key, one digit per level;
- a subtree that holds exactly one row is that row's leaf;
- a branch therefore always holds at least two rows.

Two tries over the same rows are thus equal node for node, and so are their
digests, whether one was built from all rows at once (``built``) and the other
advanced change by change (``advanced``). The trie holds keys and digests only,
never a row or its text.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

_FANOUT: Final = 16
_ABSENT: Final = bytes(32)
_EMPTY: Final = hashlib.sha256(b"E").digest()


@dataclass(frozen=True, slots=True)
class RowLeaf:
    """One row: its key, its position and the digest of the key with the row's encoding."""

    key: str
    path: str
    digest: bytes

    @property
    def count(self) -> int:
        """A leaf is one row."""
        return 1


@dataclass(frozen=True, slots=True)
class _Branch:
    """Sixteen subtrees by the next digit of the position, with their digest and row count."""

    children: tuple[RowLeaf | _Branch | None, ...]
    digest: bytes
    count: int


RowTrie = RowLeaf | _Branch | None
"""A trie of row digests; None is the empty trie."""


def row_leaf(key: str, encoding: bytes) -> RowLeaf:
    """Return the leaf of one row.

    Args:
        key: The row's identity within its kind.
        encoding: The row's canonical encoding.

    Returns:
        The leaf; its digest binds the key and the encoding.
    """
    name = key.encode("utf-8")
    return RowLeaf(
        key, hashlib.sha256(name).hexdigest(),
        hashlib.sha256(
            b"L" + len(name).to_bytes(4, "big") + name + hashlib.sha256(encoding).digest(),
        ).digest(),
    )


def _branch(children: Sequence[RowLeaf | _Branch | None]) -> _Branch:
    return _Branch(
        tuple(children),
        hashlib.sha256(b"B" + b"".join(
            _ABSENT if child is None else child.digest for child in children
        )).digest(),
        sum(child.count for child in children if child is not None),
    )


def _digit(path: str, depth: int) -> int:
    if depth >= len(path):
        raise ValueError("Two row keys share one position")
    return int(path[depth], _FANOUT)


def built(leaves: Iterable[RowLeaf], depth: int = 0) -> RowTrie:
    """Build the trie of ``leaves`` at once.

    Args:
        leaves: One leaf per key.
        depth: The level the result stands at; callers leave it at the top.

    Returns:
        The trie, equal to the empty trie advanced by every leaf.

    Raises:
        ValueError: If two leaves have one key.
    """
    held = leaves if isinstance(leaves, list) else list(leaves)
    if not held:
        return None
    if len(held) == 1:
        return held[0]
    slots: list[list[RowLeaf]] = [[] for _ in range(_FANOUT)]
    for leaf in held:
        slots[_digit(leaf.path, depth)].append(leaf)
    return _branch([built(slot, depth + 1) for slot in slots])


def _put(node: RowTrie, leaf: RowLeaf, depth: int) -> RowLeaf | _Branch:
    if node is None:
        return leaf
    if isinstance(node, RowLeaf):
        if node.path == leaf.path:
            if node.key != leaf.key:
                raise ValueError("Two row keys share one position")
            return leaf
        children: list[RowLeaf | _Branch | None] = [None] * _FANOUT
        children[_digit(node.path, depth)] = node
        slot = _digit(leaf.path, depth)
        children[slot] = _put(children[slot], leaf, depth + 1)
        return _branch(children)
    slot = _digit(leaf.path, depth)
    children = list(node.children)
    children[slot] = _put(children[slot], leaf, depth + 1)
    return _branch(children)


def _dropped(node: RowTrie, path: str, depth: int) -> RowTrie:
    if node is None:
        return None
    if isinstance(node, RowLeaf):
        return None if node.path == path else node
    slot = _digit(path, depth)
    child = _dropped(node.children[slot], path, depth + 1)
    if child is node.children[slot]:
        return node
    children = list(node.children)
    children[slot] = child
    held = [entry for entry in children if entry is not None]
    if len(held) == 1 and isinstance(held[0], RowLeaf):
        # One row left below: the subtree is that row's leaf.
        return held[0]
    return _branch(children)


def advanced(trie: RowTrie, puts: Iterable[RowLeaf], drops: Iterable[str] = ()) -> RowTrie:
    """Return ``trie`` without the keys of ``drops`` and with ``puts`` in place.

    Only the nodes between a changed row and the top are computed; every other
    node is the argument's own. A put replaces the leaf of its key; a drop of a
    key the trie lacks changes nothing.

    Args:
        trie: The trie before the change; it is not modified.
        puts: The leaves of the rows written.
        drops: The keys of the rows removed, applied before the puts.

    Returns:
        The trie after the change.
    """
    for key in drops:
        trie = _dropped(trie, hashlib.sha256(key.encode("utf-8")).hexdigest(), 0)
    if trie is None:
        return built(puts)
    for leaf in puts:
        trie = _put(trie, leaf, 0)
    return trie


def trie_digest(trie: RowTrie) -> str:
    """Return the hexadecimal digest of every row of ``trie``, in constant time."""
    return (_EMPTY if trie is None else trie.digest).hex()


def trie_count(trie: RowTrie) -> int:
    """Return how many rows ``trie`` holds, in constant time."""
    return 0 if trie is None else trie.count


def trie_keys(trie: RowTrie) -> Iterable[str]:
    """Yield every key of ``trie``; the audit of a root reads them."""
    if trie is None:
        return
    if isinstance(trie, RowLeaf):
        yield trie.key
        return
    for child in trie.children:
        yield from trie_keys(child)
