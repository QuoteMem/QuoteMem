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
        "reason.cloud": "the cloud copy needs attention",
        "state.syncing": "copying",
        "cloud.sync": "Sync now",
        "cloud.open": "Cloud copy settings…",
        "cloud.setup": "Set up cloud copy…",
        "cloud.ok": "Cloud copy: {ago}",
        "cloud.syncing": "Cloud copy: copying {percent}%",
        "cloud.copying": "Cloud copy: copying",
        "cloud.waiting": "Cloud copy: waiting",
        "cloud.paused": "Cloud copy: paused",
        "cloud.attention": "Cloud copy: needs attention",
        "cloud.replaced": "Cloud copy: no longer copied",
        "cloud.none": "Cloud copy: no copy yet",
        "cloud.notify_title": "QuoteMem cloud copy",
        "cloud.why.cloud_folder_unavailable": "the folder is not available",
        "cloud.why.cloud_folder_full": "the folder's disk is full",
        "cloud.why.storage_full": "this computer's disk is full",
        "cloud.why.cloud_copy_missing": "the copy is no longer in the folder",
        "cloud.why.cloud_copy_damaged": "part of the copy is damaged",
        "cloud.why.cloud_copy_incomplete": "part of the copy is missing",
        "cloud.why.cloud_folder_foreign": "the folder holds another copy",
        "cloud.why.cloud_takeover_conflict": "another computer still copies to the folder",
        "cloud.why.cloud_run_failed": "copying failed",
        "cloud.why.cloud_waiting_long": "a forget has not finished for an hour",
        "cloud.why.cloud_folder_not_writable": "QuoteMem cannot write in the folder",
        "time.just_now": "just now",
        "time.minutes": "{n} min ago",
        "time.hours": "{n} h ago",
        "time.days": "{n} d ago",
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
        "reason.cloud": "云端副本需要处理",
        "state.syncing": "正在复制",
        "cloud.sync": "立即同步",
        "cloud.open": "云端副本设置…",
        "cloud.setup": "设置云端副本…",
        "cloud.ok": "云端副本：{ago}",
        "cloud.syncing": "云端副本：正在复制 {percent}%",
        "cloud.copying": "云端副本：正在复制",
        "cloud.waiting": "云端副本：等待中",
        "cloud.paused": "云端副本：已暂停",
        "cloud.attention": "云端副本：需要处理",
        "cloud.replaced": "云端副本：已不再复制",
        "cloud.none": "云端副本：尚无副本",
        "cloud.notify_title": "QuoteMem 云端副本",
        "cloud.why.cloud_folder_unavailable": "文件夹不可用",
        "cloud.why.cloud_folder_full": "文件夹所在磁盘已满",
        "cloud.why.storage_full": "本机磁盘已满",
        "cloud.why.cloud_copy_missing": "副本已不在文件夹中",
        "cloud.why.cloud_copy_damaged": "副本有部分已损坏",
        "cloud.why.cloud_copy_incomplete": "副本有部分缺失",
        "cloud.why.cloud_folder_foreign": "文件夹中是另一份副本",
        "cloud.why.cloud_takeover_conflict": "另一台电脑仍在向此文件夹复制",
        "cloud.why.cloud_run_failed": "复制失败",
        "cloud.why.cloud_waiting_long": "一次遗忘一小时仍未完成",
        "cloud.why.cloud_folder_not_writable": "QuoteMem 无法写入此文件夹",
        "time.just_now": "刚刚",
        "time.minutes": "{n} 分钟前",
        "time.hours": "{n} 小时前",
        "time.days": "{n} 天前",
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
