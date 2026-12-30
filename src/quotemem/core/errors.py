"""Typed application failures shared by storage and provider boundaries."""

from __future__ import annotations

from typing import Final, Literal

ERROR_CODES: Final = frozenset({
    "abandon", "all_failed", "artifact_digest_collision", "artifact_too_large",
    "assistant_no_answer", "assistant_provider_failed", "assistant_unavailable", "audit_busy",
    "audit_closed", "audit_completion_closed", "audit_completion_conflict",
    "audit_completion_invalid", "audit_inconsistent", "audit_ownership", "audit_receipt_conflict",
    "audit_receipt_invalid", "audit_schema_mismatch", "audit_storage_invalid", "audit_unavailable",
    "audit_violation_invalid", "authentication_failed", "authority_unavailable",
    "authorization_expired", "authorization_unavailable", "baseline_incomplete", "baseline_invalid",
    "benchmark_dependency_mismatch", "benchmark_dependency_missing", "benchmark_failed",
    "binding_mismatch", "budget_exceeded", "built_in", "busy", "busy_service", "calibration_failed",
    "cancelled", "capture_busy", "capture_not_found",
    "chat_check_failed", "chat_field", "chat_nobody", "chat_people", "chat_required",
    "chat_speaker", "chat_too_large",
    "chat_undated", "chat_unreadable", "checksum", "client_error", "clock_rollback", "close",
    "closure_incomplete", "cloud_already_on", "cloud_approval_busy", "cloud_approval_unavailable",
    "cloud_confirm_invalid", "cloud_confirm_required", "cloud_copy_damaged",
    "cloud_copy_incomplete", "cloud_copy_missing", "cloud_folder_busy", "cloud_folder_foreign",
    "cloud_folder_full", "cloud_folder_in_use", "cloud_folder_inside_store", "cloud_folder_invalid",
    "cloud_folder_not_writable", "cloud_folder_unavailable", "cloud_not_needed", "cloud_off",
    "cloud_paused", "cloud_recovery_invalid", "cloud_recovery_mismatch", "cloud_release_mismatch",
    "cloud_replaced", "cloud_restore_target_not_empty", "cloud_restore_unfinished",
    "cloud_run_failed", "cloud_setup_expired",
    "cloud_store_needs_repair", "cloud_sync_unfinished", "cloud_takeover_conflict",
    "cloud_waiting_long", "cloud_words_mismatch", "completion_deadline_overflow",
    "configuration_failed", "confirm_needed", "confirmation_required", "consent_exceeded",
    "consent_fenced", "consent_refused", "consent_required", "console_code_invalid", "console_csrf",
    "console_host_refused", "console_origin_refused", "console_other_user",
    "console_reopen_unavailable", "console_reopen_wait", "console_session_required",
    "context_length", "controller", "correction_target_unresolved", "dataset_disk_insufficient",
    "dataset_download_busy", "dataset_download_failed", "dataset_hash_mismatch", "dataset_invalid",
    "dataset_source_invalid", "delivery_busy", "delivery_stale", "demo_backup",
    "demo_changed", "demo_closing", "demo_other", "demo_unavailable", "denied_by_forget",
    "densify_failed", "digest_role_mismatch", "dimension_mismatch", "disk_full",
    "download_not_confirmed", "duplicate_in_add", "embedding_dimension_mismatch",
    "embedding_space_mismatch", "embedding_unavailable", "engine_busy", "engine_file_refused",
    "engine_not_ready", "erase_fenced", "erasure_in_progress", "evaluation_invalid",
    "evidence_invalidated", "execute", "extraction_busy", "extraction_refused", "finalize_pending",
    "fixture_missing", "future_completion", "helper_crashed", "helper_missing", "history_corrected",
    "identity_unresolved", "immutable_field", "import_busy", "import_expired", "import_not_found",
    "import_state", "import_timeout", "incomplete_coverage", "index_rebuilding",
    "initialization_failed", "input_required", "inspection", "insufficient_memory",
    "intent_expired", "internal_error", "interrupted", "invalid_completion_timestamp",
    "invalid_map", "invalid_overpass", "invalid_request", "invalid_response",
    "invalid_run_admission", "invalid_run_transition",
    "invalid_value", "invalid_write_mode", "job_command_failed", "job_finished", "job_not_found",
    "key_required", "keyring_invalid", "keyring_unavailable", "lease_lost", "look_expired",
    "matching_failed",
    "mechanism_quality_invalid", "memories_changed", "memories_unreadable", "memory_not_found",
    "merged_support", "mesh_failed", "method_not_allowed", "model_invalid", "model_limit_reached",
    "model_mismatch", "model_not_found", "model_refused", "model_space_full", "model_too_large",
    "multi_user_required", "network", "no_buildings", "no_clear_view",
    "not_a_switch", "not_atomic", "not_found", "nothing_running",
    "older_than_target", "operation_conflict", "operation_incomplete", "owner_cancel",
    "pair_refused", "parity_mismatch", "pause_cancel", "payload_too_large", "persistence_failed",
    "phone_unavailable", "phone_wait", "photo_changed", "photo_gone", "photo_limit_reached",
    "photo_not_found", "photo_notice_required", "photo_permission_required", "photo_size_refused",
    "photo_too_large", "photo_type_refused", "photo_unreadable", "photos_gone", "photos_settling",
    "place_gone", "place_not_found", "pooling_type", "port_in_use", "price_needed",
    "provider_error", "provider_unavailable", "purge_unconfirmed", "rate_limited", "reader_busy",
    "reception_stale",
    "reconstruction_failed", "redundant", "reference_cycle", "reference_kind_mismatch",
    "reference_missing", "refused", "registry_invalid", "relation_unclear", "removal_blocked",
    "removal_state", "removal_unfinished", "repair_required",
    "replay_invalid", "reply_shape", "report_failed", "requested", "response_too_large",
    "restatement_satisfied", "restates_retired_version", "review_capacity_exceeded",
    "revision_changed", "run_terminal", "schema_invalid", "schema_mismatch", "scope_cancel",
    "scope_denied", "scope_quarantined", "secret_rejected", "service_stopping", "service_unhealthy",
    "service_unreachable", "settings_changed", "settings_locked", "settings_not_saved",
    "shape_log_unwritable", "spend_cap_reached", "stale_evidence", "start",
    "stopping", "storage_conflict", "storage_failed", "storage_full",
    "store_file_busy", "store_unavailable",
    "subject_not_found",
    "subject_type_refused", "superseded_in_add", "supplemented", "support_budget_exceeded",
    "target_changed", "tenant_mismatch", "texture_failed", "thinking_refused", "timeout",
    "too_dense", "too_few_photos", "too_many_photos", "too_many_tries", "unknown_operator",
    "unsupported_variant", "upload_finishing", "user_deleting", "vector_invalid", "worker_failed",
    "worker_loop", "workspace_binding_mismatch", "workspace_locked", "workspace_moved",
    "workspace_not_found", "workspace_unavailable", "workspace_unsafe",
})
"""Every code an error, an answer or a result of the program names.

`quotemem.core.service_log` writes a code only when it is one of these.
"""


class QuoteMemError(ValueError):
    """Report a stable reason code without including sensitive payload content.

    Attributes:
        code: Machine-readable failure category.
        origin_frame: Optional content-free coordinate (file name, line,
            function) of the innermost frame a wrapper deliberately dropped
            the traceback of, so a retained failure reason can still name it.
    """

    origin_frame: tuple[str, int, str] | None

    def __init__(self, code: str, message: str) -> None:
        """Create a failure with an English, payload-free explanation."""
        self.code = code
        self.origin_frame = None
        super().__init__(f"{code}: {message}")


def in_words(error: Exception) -> str:
    """What an error says, for an answer that names its code beside the words."""
    text = str(error)
    return text.removeprefix(f"{error.code}: ") if isinstance(error, QuoteMemError) else text


class OtherRelease(QuoteMemError):
    """A store this operation cannot open."""

    message = (
        "QuoteMem does not recognize this store's format. "
        "Open it with the version that made it or restore a sound copy."
    )
    older = (
        "Start this version of QuoteMem on the folder to upgrade it before trying again."
    )
    newer = (
        "This store was made by a newer version of QuoteMem. Update QuoteMem to open it."
    )

    def __init__(self, message: str | None = None) -> None:
        super().__init__("schema_mismatch", self.message if message is None else message)


class RecoveryInProgress(QuoteMemError):
    """``delivery_busy`` while an owner's automatic resumption is starting.

    The code stays ``delivery_busy`` for every internal check. Only the HTTP
    edge reads the class: it asks for the longest honored Retry-After, because
    an attempt sent before the resumed owner holds its fresh allowance only
    spends one of the caller's bounded attempts on another immediate refusal.

    Attributes:
        pause: The least seconds before a background run of the Add tries again.
    """

    def __init__(self, message: str, *, pause: float = 0.0) -> None:
        """Create the recovery refusal with an English, payload-free explanation."""
        super().__init__("delivery_busy", message)
        self.pause = pause


class ProviderAway(RecoveryInProgress):
    """The provider does not answer what a saved Add still needs of it, so the Add waits as for
    a paused owner. Every new try asks the provider itself: the tries lie further apart."""

    def __init__(self, message: str, code: Literal[
            "delivery_busy", "provider_unavailable"] = "delivery_busy") -> None:
        """Create the refusal; ``provider_unavailable`` while the Add has no place in the order."""
        super().__init__(message)
        QuoteMemError.__init__(self, code, message)


class SettingsRefused(QuoteMemError):
    """``schema_invalid`` for the values of a start that its settings do not have.

    Attributes:
        settings: The names of these settings (``core.settings_table.TABLE``), so that a failure
            reason can say which they are without the message.
    """

    def __init__(self, settings: tuple[str, ...], message: str) -> None:
        """Create the refusal with an English message that names no value."""
        super().__init__("schema_invalid", message)
        self.settings = settings


class StoreClosed(QuoteMemError):
    """``service_unhealthy`` while the store is not open yet or closes.

    The code stays ``service_unhealthy`` for every caller. Only
    `storage_faults.refused_for_now` reads the class: the same code also says that a
    stored record is wrong, and that does not pass.
    """

    def __init__(self, message: str) -> None:
        """Create the refusal with an English, payload-free explanation."""
        super().__init__("service_unhealthy", message)


class FinalizeCovered(QuoteMemError):
    """``finalize_pending`` when an Add's completion finds nothing left to finalize.

    A released owner whose finalized prefix is the scope's whole sequence already
    covers every ordered Add, so an Add-completion admission opens no empty cycle
    after it. The code stays ``finalize_pending`` for every other check. Only the
    Add's completion loop reads the class: it rereads its result at once.
    """

    def __init__(self, message: str) -> None:
        """Create the refusal with an English, payload-free explanation."""
        super().__init__("finalize_pending", message)
