"""Who a memory from an AI agent's conversation may rest on (``agent-provenance-v1``).

A plugin and a past-history import name an Add's session ``<host>:<host session>``
(``integrations/core/hooks.mjs`` ``sessionId``, ``agent/history_import.py``), with ``<host>``
one of `quotemem.core.tool_names.KNOWN_AGENTS`. A script that saves a chat with an AI names it
``qm-ai-chat:<id>`` (`quotemem.core.tool_names.AI_CHAT_HOST`). In such a session the assistant
is an AI, never a second person, so ``extraction_admission`` applies two rules there:

1. The agent's words, and a tool's output, support a memory only as the question that the
   user's words answer. What the agent reports it did or found (a login that worked, tests
   that pass, a commit it made, a command's output) never makes a memory.
2. In a coding host's session (`CODING_HOSTS`) the talk is about the work: a memory needs
   the user's own statement about themselves or their world (`self_statement`: a
   first-person clause that is no question and no request to the agent), and a statement
   about the agent or the host (`about_agent`) is none. "I'm moving to Berlin" said in a
   coding chat stays a memory; "check the server again", "这次很快" or "The assistant still
   cannot connect" does not.

An Add without an agent namespace (the HTTP API, a benchmark whose second speaker sits in
the assistant slot) is left as it was: there the assistant slot may be a person.
"""

from __future__ import annotations

import re
from typing import Final

from quotemem.core.tool_names import AI_CHAT_HOST, KNOWN_AGENTS, after_reserved

CODING_HOSTS: Final = frozenset({
    "claude-code", "codex", "cursor", "gemini-cli", "cline", "opencode", "continue",
    "devin", "goose"})
"""The coding agents among `KNOWN_AGENTS`: their chats are about a code base and its
machines. ``openclaw`` (a personal assistant), ``dsh`` and ``qm-ai-chat`` keep rule 1 only."""

_REQUEST: Final = re.compile(
    r"^\s*(?:please|pls|can\s+you|could\s+you|would\s+you|will\s+you|let'?s|help\s+me"
    r"|(?:run|fix|check|commit|push|pull|deploy|add|remove|delete|update|install|open|show"
    r"|explain|write|create|make|test|refactor|rename|connect|look|try|use|change|build"
    r"|debug|review|merge|revert|find|search|tell|give|set|move|copy|restart|stop|start"
    r"|retry|redo|undo|implement|clean|format|generate|read|edit|save|ssh|log\s+in)\b)"
    r"|\bplease\b"
    r"|^\s*(?:请|麻烦|劳驾|帮|给我|替我|把|再|能不能|可不可以|你(?:来|去|再|帮|给|先|能|可以|看)"
    r"|看看|检查|运行|提交|推送|部署|登录|打开|安装|试试|(?!我)\w{1,2}一下)",
    re.IGNORECASE)
"""A clause that asks the agent to do something: English that opens with a request or an
imperative verb of coding work, or says "please"; Chinese that opens with 请, 帮, 把, 再,
能不能, a verb of coding work (检查, 运行, 提交 ...) or a verb and 一下 ("帮我连一下服务器",
"再帮我看一下", "修一下"). A clause whose subject comes first ("咪咪帮我做季度报告")
asks nothing."""

_AGENT_NAMED: Final = re.compile(
    r"\b(?:(?:the\s+)?(?:ai\s+)?assistant|codex|claude(?:\s+code)?|opencode|cline|copilot"
    r"|gemini\s+cli)\b", re.IGNORECASE)
"""A statement that names the agent or the host: "The user asked the assistant to check
the server again.", "The assistant could not reach the server."."""


def session_host(session_id: str) -> str | None:
    """The host of a session whose assistant is an AI, or None.

    Args:
        session_id (str): An Add's session id.

    Returns:
        str | None: ``<host>`` of ``<host>:<rest>`` when it is one of `KNOWN_AGENTS`, which
        programs write; `AI_CHAT_HOST`, which people write, in any spelling
        (`after_reserved`), also with nothing after the colon.
    """
    host, _, rest = session_id.partition(":")
    if rest and host in KNOWN_AGENTS:
        return host
    return None if after_reserved(session_id, AI_CHAT_HOST) is None else AI_CHAT_HOST


def coding_host(host: str | None) -> bool:
    """Whether an agent is a coding host (`CODING_HOSTS`)."""
    return host in CODING_HOSTS


def requests_agent(clause: str) -> bool:
    """Whether a clause asks the agent to do something (`_REQUEST`)."""
    return _REQUEST.search(clause) is not None


def about_agent(statement: str) -> bool:
    """Whether a statement names the agent or its host (`_AGENT_NAMED`)."""
    return _AGENT_NAMED.search(statement) is not None
