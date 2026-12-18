"""Bidirectional UTF-8 positions for a single extraction source."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NewType

from quotemem.core.readability import MaskedText

RenderedByte = NewType("RenderedByte", int)
MessageByte = NewType("MessageByte", int)


@dataclass(frozen=True, slots=True)
class MessageOffsets:
    """Readable runs as pairs of rendered and message byte boundaries.

    Only the two edges of a marker have an origin. A literal marker typed
    by the user is just text, even when its width matches a hidden range.
    """

    size: int
    runs: tuple[tuple[int, int, int], ...]

    @classmethod
    def of(cls, masked: MaskedText, start: int, end: int) -> MessageOffsets:
        """Use the renderer's exact segments, never a search for marker text."""
        runs: list[tuple[int, int, int]] = [(0, 0, start)]
        char = byte = 0
        for segment in masked.segments:
            byte += len(masked.text[char:segment.rendered_char_start].encode())
            size = segment.msg_byte_end - segment.msg_byte_start
            runs.append((byte, byte + size, segment.msg_byte_start))
            byte += size
            char = segment.rendered_char_end
        length = byte + len(masked.text[char:].encode())
        runs.append((length, length, end))
        return cls(end, tuple(runs))

    def message(self, position: RenderedByte) -> MessageByte:
        """Translate an extraction boundary to the original stored message."""
        for low, high, source in self.runs:
            if low <= position <= high:
                return MessageByte(source + position - low)
        raise ValueError("A request boundary lies inside a withheld marker")

    def rendered(self, position: MessageByte) -> RenderedByte:
        """Locate a recorded position on this extraction retry."""
        for low, high, source in self.runs:
            if source <= position <= source + high - low:
                return RenderedByte(low + position - source)
        raise ValueError("A stored boundary is outside the readable rendering")
