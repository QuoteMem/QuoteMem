"""Memory-version structure: records (`records`), readers (`read`), the builder (`build`) and
its ``commit_fields`` hook (`commit`).

`install` registers the hook while the forget switch ``structure`` is on; off (the shipped
setting) it registers nothing, and no commit reads or writes a structure.
"""

from __future__ import annotations

from typing import cast


def install(hooks: object) -> None:
    """Register the structure field's ``commit_fields`` builder when the switch is on.

    Args:
        hooks: The service's hook registry (``service/forget_hooks.ForgetHooks``).
    """
    from quotemem.service.forget_hooks import ForgetHooks
    from quotemem.service.forget_switches import switches
    from quotemem.structure.commit import build_fields

    if not switches().structure:
        return
    registered = cast(ForgetHooks, hooks).commit_fields
    if build_fields not in registered:
        registered.append(build_fields)
