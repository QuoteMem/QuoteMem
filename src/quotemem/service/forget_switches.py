"""The switches of the parts of the forget path that ship off (``ForgetSwitchesV1``).

Each switch defaults to the shipped setting, off: the planner over ids, the writing of
structure fields and the rewordings by span substitution. The runtime sets them once from
the service's settings (`use`); tests may set ``QUOTEMEM_FORGET_switches`` (a JSON object of
switch names to booleans). Nothing else turns a part on or off.
"""

from __future__ import annotations

import json
import os
from typing import Final

from pydantic import ValidationError

from quotemem.core.errors import QuoteMemError
from quotemem.store.metadata import StrictModel

SWITCHES_ENV: Final = "QUOTEMEM_FORGET_switches"
"""A JSON object overriding switches, for tests only."""


class ForgetSwitchesV1(StrictModel):
    """Whether each part of the forget path is on; the defaults are the shipped settings."""

    structure: bool = False
    """The structure fields of a memory version: written from the extraction call, read by the
    forget path."""
    planner: bool = False
    """The planner over ids in place of the old one."""
    structure_reword: bool = False
    """Rewordings by span substitution from confirmed structure bindings, beside the old planner."""


_switches: ForgetSwitchesV1 | None = None
"""The switches the runtime set (`use`)."""


def use(switches: ForgetSwitchesV1 | None) -> None:
    """Set the process's switches (the runtime, from the service's settings); None unsets them."""
    global _switches
    _switches = switches


def switches() -> ForgetSwitchesV1:
    """The process's switches: as set by `use`, else the test override, else the defaults.

    Raises:
        QuoteMemError: ``invalid_request`` when ``QUOTEMEM_FORGET_switches`` is not a valid
            object of switches.
    """
    if _switches is not None:
        return _switches
    raw = os.environ.get(SWITCHES_ENV)
    if not raw:
        return ForgetSwitchesV1()
    try:
        return ForgetSwitchesV1.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as error:
        raise QuoteMemError("invalid_request",
                            f"{SWITCHES_ENV} is not an object of forget switches") from error
