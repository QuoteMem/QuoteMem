"""The words of the tray icon, in English and Chinese, and the language to use.

The language is ``QUOTEMEM_LANG`` (``en`` or ``zh``; ``zh-CN`` and the like count as
``zh``), else the language of the operating system's interface, else English.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping
from typing import Final, Literal, cast

from quotemem.core.settings_table import start_value

type Language = Literal["en", "zh"]

OPENING_STEPS: Final = {
    "upgrade_copy": ("Copying the store for the upgrade", "正在复制记忆库以升级"),
    "upgrade_check": ("Checking the original store", "正在检查原记忆库"),
    "upgrade_rewrite": ("Rewriting the store", "正在重写记忆库"),
    "upgrade_form": ("Upgrading the store format", "正在升级记忆库格式"),
    "upgrade_verify": ("Checking the upgraded store", "正在检查升级后的记忆库"),
    "upgrade_replace": ("Switching to the upgraded store", "正在切换到升级后的记忆库"),
    "credentials": ("Checking credentials", "正在检查凭据"),
    "storage_owner": ("Taking the storage lock", "正在获取存储锁"),
    "workspace_keyring": ("Opening the keyring", "正在打开密钥环"),
    "owner_storage_probe": ("Checking storage access", "正在检查存储权限"),
    "layout_probe": ("Checking the store format", "正在检查存储格式"),
    "providers": ("Connecting to model providers", "正在连接模型服务"),
    "hb_runtime": ("Opening the database", "正在打开数据库"),
    "writer_epoch": ("Acquiring the writer lease", "正在获取写入租约"),
    "catalog_repair": ("Checking the catalog", "正在核对目录"),
    "bench_invariants": ("Checking store consistency", "正在检查数据一致性"),
    "embedding_canary": ("Checking the embedding model", "正在检查向量模型"),
    "policies": ("Loading policies", "正在加载策略"),
    "forget_recovery": ("Finishing forget requests", "正在完成遗忘请求"),
    "owner_settlement": ("Settling unfinished writes", "正在处理未完成的写入"),
    "privacy_recovery": ("Restoring privacy protections", "正在恢复隐私保护"),
    "inputless_add_recovery": ("Recovering unfinished saves", "正在恢复未完成的保存"),
    "store_scrub": ("Checking stored records", "正在检查存储记录"),
    "entity_name_audit": ("Checking names", "正在核对名称"),
    "tombstone_index_cold_build": ("Checking forgotten entries", "正在核对已遗忘的记录"),
    "armed_values_rearm": ("Restoring privacy filters", "正在恢复隐私过滤"),
    "recall_snapshot_cold_build": ("Building the search index", "正在构建搜索索引"),
    "service_start": ("Starting the service", "正在启动服务"),
    "search_warm": ("Preparing search", "正在准备搜索"),
}


def opening_text(step: str, elapsed_ms: int, count: int) -> dict[str, str]:
    """Describe the current step and total opening time for every client."""
    en, zh = OPENING_STEPS.get(step, ("Opening the store", "正在打开记忆库"))
    seconds = elapsed_ms // 1000
    if step.startswith("upgrade_"):
        return {"en": f"{en} · {seconds} s", "zh": f"{zh} · {seconds} 秒"}
    return {
        "en": f"{en} · {count:,} rows · {seconds} s" if count else f"{en} · {seconds} s",
        "zh": f"{zh} · {count:,} 行 · {seconds} 秒" if count else f"{zh} · {seconds} 秒",
    }


STRINGS: Final[Mapping[Language, Mapping[str, str]]] = {
    "en": {
        "open": "Open QuoteMem",
        "folder": "Open data folder",
        "preparing": "QuoteMem {version} is available. Update settings…",
        "updated": "QuoteMem was updated from {from} to {to}. Turn off updates in Settings…",
        "update": "Download QuoteMem {version} and see how to replace the app…",
        "stop": "Stop memory service",
        "hide": "Hide this icon",
        "state.starting": "starting",
        "state.running": "running",
        "state.attention": "needs attention",
        "state.stopping": "stopping",
        "agents.one": "1 agent active",
        "agents.many": "{n} agents active",
        "welcome.title": "QuoteMem",
        "welcome.windows_starting": "QuoteMem is starting. Click this notice or the QuoteMem "
                                    "icon to see progress. Look under ^ for hidden icons.",
        "welcome.click_starting": "QuoteMem is starting. Click the icon to see progress.",
        "welcome.windows": "QuoteMem is running in the background. Click this notice or "
                           "the QuoteMem icon to see your memories. If the icon is not on the "
                           "taskbar, it is under the ^ arrow.",
        "welcome.click": "QuoteMem is running in the background. Click the icon to see your "
                         "memories.",
        "reason.chat_failing": "the chat model is failing",
        "reason.embedding_failing": "the embedding model is failing",
        "reason.spend_cap": "today's spend cap is reached",
        "reason.quarantined": "a user's memory needs repair",
        "reason.forget_attention": "a forget needs repair",
        "reason.store_unavailable": "the store cannot be read",
        "reason.disk": "the disk takes nothing new",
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
        "cloud.why.cloud_folder_unavailable": "the folder or the server is not available",
        "cloud.why.cloud_folder_full": "there is no room left for the copy",
        "cloud.why.storage_full": "this computer's disk is full",
        "cloud.why.cloud_copy_missing": "the copy is no longer there",
        "cloud.why.cloud_copy_damaged": "part of the copy is damaged",
        "cloud.why.cloud_copy_incomplete": "part of the copy is missing",
        "cloud.why.cloud_folder_foreign": "another copy is there",
        "cloud.why.cloud_takeover_conflict": "another computer still makes this copy",
        "cloud.why.cloud_run_failed": "copying failed",
        "cloud.why.cloud_waiting_long": "a forget has not finished for an hour",
        "cloud.why.cloud_folder_not_writable":
            "the folder or the server does not let QuoteMem write",
        "time.just_now": "just now",
        "time.minutes": "{n} min ago",
        "time.hours": "{n} h ago",
        "time.days": "{n} d ago",
    },
    "zh": {
        "open": "打开 QuoteMem",
        "folder": "打开数据文件夹",
        "preparing": "有新版本 QuoteMem {version} 可用。更新设置…",
        "updated": "QuoteMem 已从 {from} 更新到 {to}。可在设置中关闭自动更新…",
        "update": "下载 QuoteMem {version} 并查看替换步骤…",
        "stop": "停止记忆服务",
        "hide": "隐藏此图标",
        "state.starting": "正在启动",
        "state.running": "运行中",
        "state.attention": "需要处理",
        "state.stopping": "正在停止",
        "agents.one": "1 个 Agent 正在使用",
        "agents.many": "{n} 个 Agent 正在使用",
        "welcome.title": "QuoteMem",
        "welcome.windows_starting": "QuoteMem 正在启动。点击此通知或 QuoteMem 图标查看进度。"
                                    "如果找不到图标，请点击任务栏上的 ^ 箭头。",
        "welcome.click_starting": "QuoteMem 正在启动。点击图标查看进度。",
        "welcome.windows": "QuoteMem 正在后台运行。点击此通知或 QuoteMem 图标查看你的记忆；"
                           "任务栏上没有图标时，它在 ^ 箭头里。",
        "welcome.click": "QuoteMem 正在后台运行，点击图标查看你的记忆。",
        "reason.chat_failing": "对话模型调用失败",
        "reason.embedding_failing": "向量模型调用失败",
        "reason.spend_cap": "今日花费已达上限",
        "reason.quarantined": "有用户的记忆需要修复",
        "reason.forget_attention": "有遗忘操作需要修复",
        "reason.store_unavailable": "无法读取记忆存储",
        "reason.disk": "磁盘无法写入",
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
        "cloud.why.cloud_folder_unavailable": "文件夹或服务器不可用",
        "cloud.why.cloud_folder_full": "存放副本的空间已满",
        "cloud.why.storage_full": "本机磁盘已满",
        "cloud.why.cloud_copy_missing": "副本已不在那里",
        "cloud.why.cloud_copy_damaged": "副本有部分已损坏",
        "cloud.why.cloud_copy_incomplete": "副本有部分缺失",
        "cloud.why.cloud_folder_foreign": "那里存放的是另一份副本",
        "cloud.why.cloud_takeover_conflict": "另一台电脑仍在制作这份副本",
        "cloud.why.cloud_run_failed": "复制失败",
        "cloud.why.cloud_waiting_long": "一次遗忘一小时仍未完成",
        "cloud.why.cloud_folder_not_writable": "文件夹或服务器不允许 QuoteMem 写入",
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
    chosen = start_value("lang", environ)
    if chosen:
        return cast(Language, chosen)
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
