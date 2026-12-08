"""The one switch per part of the forget path that the hooks read (``ForgetSwitchesV1``).

Each switch defaults to the shipped setting: every part on, except the planner over ids and
the writing of structure fields, which ship off. The runtime sets them once from the service's
settings (`use`); tests may set ``QUOTEMEM_FORGET_switches`` (a JSON object of switch names to
booleans). Nothing else turns a part on or off.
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

    kernel_verdict: bool = True
    """The verification kernel's verdict on every verified or swept answer."""
    fence: bool = True
    """The fence and ledger of what was stored between a prepare and its apply."""
    protect: bool = True
    """The protected set: a fact the plan keeps is never taken."""
    armed: bool = True
    """Forgotten secrets and long values kept from being stored or sent again."""
    structure: bool = False
    """The structure fields of a memory version: written from the extraction call, read by the
    forget path."""
    planner: bool = False
    """The planner over ids in place of the old one."""
    structure_reword: bool = False
    """Rewordings by span substitution from confirmed structure bindings, beside the old planner."""
    parse: bool = True
    """The request parse in place of the old readers."""
    parse_add: bool = True
    """The request parse on the Add side: a sentence the parse settles as a request stores no
    fact, and one it cannot settle stores its facts hidden from recall."""
    adjudicate: bool = False
    """The masked judgment of what the delta still shows. Off in 0.5.2: its transport is not
    frozen, so what it would judge stays a remain."""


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
