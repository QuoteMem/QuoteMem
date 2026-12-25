"""Read what a GGUF model file says about itself, without loading the model.

The header is a list of named values (github.com/ggml-org/ggml, docs/gguf.md). Only the
few that decide whether and how a model embeds text are kept.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import BinaryIO, Final

_SCALARS: Final = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?",
                   10: "Q", 11: "q", 12: "d"}
_TEXT: Final = 8
_LIST: Final = 9


class Pooling(IntEnum):
    """How a model turns its tokens' vectors into one (llama.cpp's ``llama_pooling_type``)."""

    NONE = 0
    MEAN = 1
    CLS = 2
    LAST = 3
    RANK = 4


@dataclass(frozen=True, slots=True)
class Header:
    """The model's own name, how many tokens it reads at once, and its pooling.

    A value the file does not state is None.
    """

    name: str | None
    context: int | None
    pooling: int | None


class _Reader:
    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream
        self.size = os.fstat(stream.fileno()).st_size

    def number(self, code: str) -> int | float | bool:
        layout = "<" + code
        data = self.stream.read(struct.calcsize(layout))
        return struct.unpack(layout, data)[0]

    def skip(self, size: int) -> None:
        if size > self.size - self.stream.tell():
            raise ValueError("A length runs past the end of the file")
        self.stream.seek(size, os.SEEK_CUR)

    def text(self) -> bytes:
        size = int(self.number("Q"))
        if size > self.size - self.stream.tell():
            raise ValueError("A length runs past the end of the file")
        return self.stream.read(size)

    def value(self, kind: int) -> object:
        """A number or a text; a list is passed over."""
        if kind == _TEXT:
            return self.text().decode("utf-8", "replace")
        if kind != _LIST:
            return self.number(_SCALARS[kind])
        kind, count = int(self.number("I")), int(self.number("Q"))
        if kind == _TEXT:
            for _ in range(count):
                self.skip(int(self.number("Q")))
        else:
            self.skip(count * struct.calcsize("<" + _SCALARS[kind]))
        return None


def read_header(path: Path) -> Header:
    """The header of ``path``.

    Raises:
        ValueError: When it is not a GGUF file, or a damaged one.
        OSError: When it cannot be read.
    """
    values: dict[str, object] = {}
    with open(path, "rb") as stream:
        reader = _Reader(stream)
        try:
            if stream.read(4) != b"GGUF" or int(reader.number("I")) < 2:
                raise ValueError("Not a GGUF file")
            reader.number("Q")
            for _ in range(int(reader.number("Q"))):
                name = reader.text().decode("utf-8", "replace")
                values[name] = reader.value(int(reader.number("I")))
        except (struct.error, KeyError) as error:
            raise ValueError("A damaged GGUF file") from error
    kind = values.get("general.architecture")

    def number(name: str) -> int | None:
        value = values.get(f"{kind}.{name}")
        return value if isinstance(value, int) else None

    called = values.get("general.name")
    return Header(called if isinstance(called, str) else None, number("context_length"),
                  number("pooling_type"))
