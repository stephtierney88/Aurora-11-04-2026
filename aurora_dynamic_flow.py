"""Named session preset; all changes use the shared versioned settings authority."""

DYNAMIC_PRESET_ID = "dynamic_bounded_v1"
DYNAMIC_PRESET_DESCRIPTION = (
    "Dynamic bounded: requested screenshots, batch-end capture, reviewed readbacks, "
    "retained operator objective and one quiet recheck. Next task: 120 model turns / "
    "900 seconds / 256 command admissions. Existing token limits remain. "
    "Does not start inference or change models, billing, execution permissions or queued work. "
    "Apply while paused, cancel an old task if needed, then send a complete objective."
)


def dynamic_preset_changes():
    """Return a fresh typed change list for Preview/Apply and exact-session Undo.

    No direct mutation, runtime import, saved-default write or implicit activation.
    Keep the original five-setting Command-driven preset available separately.
    """
    return [{"key": key, "value": value} for key, value in (
        ("capture.mode", "request_only"), ("capture.demand_enabled", True),
        ("capture.command_policy", "batch_end"), ("capture.provenance_policy", "verified"),
        ("scheduler.mode", "per_capture"), ("scheduler.heartbeat_seconds", 0.0),
        ("scheduler.readback_wake_enabled", True), ("scheduler.readback_scope", "reviewed"),
        ("runtime.assistant_policy", "task_flow"), ("context.init_delivery", "system_once"),
        ("task.continuation_mode", "bounded"), ("task.max_model_turns", 120),
        ("task.max_seconds", 900.0), ("task.max_commands", 256),
        ("task.outcome_reporting", True), ("task.objective_mode", "operator"),
        ("task.quiet_recovery", "once"),
    )]
