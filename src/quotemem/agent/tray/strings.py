"""The words of the tray icon, in English and Chinese, and the language to use.

The language is ``QUOTEMEM_LANG`` (``en`` or ``zh``; ``zh-CN`` and the like count as
``zh``), else the language of the operating system's interface, else English.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping
from typing import Final, Literal

type Language = Literal["en", "zh"]

STRINGS: Final[Mapping[Language, Mapping[str, str]]] = {
    "en": {
        "open": "Open QuoteMem",
        "folder": "Open data folder",
        "stop": "Stop memory service",
        "hide": "Hide this icon",
        "state.starting": "starting",
        "state.running": "running",
        "state.attention": "needs attention",
        "state.stopping": "stopping",
        "agents.one": "1 agent active",
        "agents.many": "{n} agents active",
        "welcome.title": "QuoteMem",
        "welcome.double": "QuoteMem is running in the background. Click this notice or "
                          "double-click the QuoteMem icon to see your memories. If the icon "
                          "is not on the taskbar, it is under the ^ arrow.",
        "welcome.click": "QuoteMem is running in the background. Click the icon to see your "
                         "memories.",
        "reason.chat_failing": "the chat model is failing",
        "reason.embedding_failing": "the embedding model is failing",
        "reason.spend_cap": "today's spend cap is reached",
        "reason.quarantined": "a user's memory needs repair",
        "reason.forget_attention": "a forget needs repair",
        "reason.store_unavailable": "the store cannot be read",
    },
    "zh": {
        "open": "打开 QuoteMem",
        "folder": "打开数据文件夹",
        "stop": "停止记忆服务",
        "hide": "隐藏此图标",
        "state.starting": "正在启动",
        "state.running": "运行中",
        "state.attention": "需要处理",
        "state.stopping": "正在停止",
        "agents.one": "1 个 Agent 正在使用",
        "agents.many": "{n} 个 Agent 正在使用",
        "welcome.title": "QuoteMem",
        "welcome.double": "QuoteMem 正在后台运行。点击此通知或双击 QuoteMem 图标查看你的记忆；"
                          "任务栏上没有图标时，它在 ^ 箭头里。",
        "welcome.click": "QuoteMem 正在后台运行，点击图标查看你的记忆。",
        "reason.chat_failing": "对话模型调用失败",
        "reason.embedding_failing": "向量模型调用失败",
        "reason.spend_cap": "今日花费已达上限",
        "reason.quarantined": "有用户的记忆需要修复",
        "reason.forget_attention": "有遗忘操作需要修复",
        "reason.store_unavailable": "无法读取记忆存储",
    },
}

SEPARATOR: Final = " · "


def text(language: Language, key: str, **values: object) -> str:
    """One string in ``language``, with ``{name}`` fields filled from ``values``."""
    template = STRINGS[language].get(key) or STRINGS["en"][key]
    return template.format(**values) if values else template


def _language_of(tag: str | None) -> Language | None:
    """``zh`` for a Chinese language tag, ``en`` for any other real one, else None."""
    value = (tag or "").strip().lower().replace("_", "-")
    if not value or value in {"c", "posix"} or value.startswith("c."):
        return None
    return "zh" if value.startswith("zh") else "en"


def _windows_ui_language() -> int | None:
    """The language id of the Windows user interface (``GetUserDefaultUILanguage``)."""
    if sys.platform != "win32":
        return None
    import ctypes

    try:
        return int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except (OSError, AttributeError):
        return None


def _macos_languages() -> str | None:
    """The first preferred language of the macOS user (``AppleLanguages``), else None."""
    try:
        done = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                              capture_output=True, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        entry = line.strip().strip(",").strip().strip('"')
        if entry and entry not in "()":
            return entry
    return None


def ui_language(environ: Mapping[str, str], *, platform: str | None = None) -> Language:
    """``QUOTEMEM_LANG``, else the operating system's interface language, else English."""
    chosen = environ.get("QUOTEMEM_LANG", "").strip().lower()
    if chosen.startswith("zh"):
        return "zh"
    if chosen.startswith("en"):
        return "en"
    platform = platform or sys.platform
    if platform == "win32":
        identifier = _windows_ui_language()
        if identifier is not None:
            return "zh" if identifier & 0x3FF == 0x04 else "en"  # LANG_CHINESE
    elif platform == "darwin":
        found = _language_of(_macos_languages())
        if found is not None:
            return found
    for name in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        found = _language_of(environ.get(name, "").split(":")[0])
        if found is not None:
            return found
    return "en"
