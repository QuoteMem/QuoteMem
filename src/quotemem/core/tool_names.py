"""How a tool that used the service is shown to the user.

A tool names itself in its requests' ``x-quotemem-client`` header. The label is the tool's
own choice, and it may hold words a forget takes, which no forget rule reads in a label. So
wherever a tool is shown (the console's Activity and Agents pages, and what they keep on
disk), a known agent keeps its id, directly, through MCP (``mcp:<agent>``) or in a
past-history import (``import:<agent>``), and so does each of the service's own clients;
any other label is `OTHER_TOOL`.
"""

from __future__ import annotations

from typing import Final

KNOWN_AGENTS: Final = frozenset({
    "claude-code", "codex", "cursor", "gemini-cli", "cline", "goose", "devin", "opencode",
    "openclaw", "dsh", "continue"})
"""The agents the console names (its own list of agents)."""
DIARY_CLIENT: Final = "quotemem-diary"
DIARY_SESSION_NAMESPACE: Final = "qm-diary:"
SERVICE_CLIENTS: Final = frozenset({"mcp", "quotemem-cli", "console", DIARY_CLIENT, "unknown"})
"""The service's own clients and the client of a request that named none."""
OTHER_TOOL: Final = "other"
"""How any other tool label is shown (`shown_tool`)."""
_AGENT_PREFIXES: Final = frozenset({"", "mcp", "import"})
"""How a known agent may be reached: directly, through MCP, or in a past-history import."""


def shown_tool(client: str) -> str:
    """The id a tool is shown and kept by: ``client`` itself for a known agent (also as
    ``mcp:<agent>`` or ``import:<agent>``) or one of the service's own clients, else
    `OTHER_TOOL`."""
    prefix, _, agent = client.rpartition(":")
    known = agent in KNOWN_AGENTS and prefix in _AGENT_PREFIXES
    return client if client in SERVICE_CLIENTS or known else OTHER_TOOL
