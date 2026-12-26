from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping


SETTINGS_REGISTRY_SCHEMA_VERSION = "aurora_settings_registry_v1"
SETTING_READBACK_SCHEMA_VERSION = "aurora_setting_readback_v1"
SETTINGS_SNAPSHOT_SCHEMA_VERSION = "aurora_settings_snapshot_v1"
SETTINGS_VERSION_SCHEMA_VERSION = "aurora_settings_version_v1"
DEFAULT_STATE_FRESH_SECONDS = 10.0
SETTING_WRITES_ENABLED = True
SETTING_MUTATION_STATUS = "atomic_runtime_transactions"

RUNTIME_LOCK_ALIASES = {'auth': 'auth',
 'live': 'live',
 'execution': 'execution',
 'action': 'action',
 'model': 'models',
 'models': 'models',
 'reasoning': 'reasoning',
 'thinking': 'reasoning',
 'temperature': 'temperature',
 'temp': 'temperature',
 'screenshot_interval': 'screenshot_interval',
 'screenshot-interval': 'screenshot_interval',
 'interval': 'screenshot_interval',
 'overlay': 'overlay',
 'overlays': 'overlay',
 'visuals': 'overlay',
 'display': 'overlay',
 'tile_grid': 'overlay',
 'tile-grid': 'overlay',
 'cursor_label': 'overlay',
 'cursor-label': 'overlay',
 'keypoint_grid': 'overlay',
 'keypoint-grid': 'overlay',
 'status_overlay': 'overlay',
 'status-overlay': 'overlay',
 'live_init': 'live_init',
 'live-init': 'live_init',
 'init': 'live_init',
 'sound': 'sound',
 'time_logging': 'time_logging',
 'time-logging': 'time_logging',
 'timing': 'time_logging',
 'chat_log_echo': 'chat_log_echo',
 'chat-log-echo': 'chat_log_echo',
 'chatlog': 'chat_log_echo',
 'echo': 'chat_log_echo'}
RUNTIME_LOCK_KEYS = tuple(dict.fromkeys(RUNTIME_LOCK_ALIASES.values()))


def normalize_runtime_lock_key(name):
    return RUNTIME_LOCK_ALIASES.get(str(name or "").strip().lower(), "")


_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_MISSING = object()


class SettingRegistryError(ValueError):
    pass


class InvalidSettingKeyError(SettingRegistryError):
    pass


class UnknownSettingKeyError(SettingRegistryError):
    pass


class InvalidSettingValueError(SettingRegistryError):
    pass


@dataclass(frozen=True)
class SettingDefinition:
    key: str
    title: str
    category: str
    description: str
    value_type: str
    state_path: tuple[str, ...]
    compatibility_default_path: tuple[str, ...]
    command: str
    aliases: tuple[str, ...] = ()
    command_aliases: tuple[str, ...] = ()
    value_aliases: tuple[tuple[str, Any], ...] = ()
    lock_key: str = ""
    allowed_values: tuple[str, ...] = ()
    readback_only_values: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    compatibility_default: Any = None
    allowed_scopes: tuple[str, ...] = ("runtime_session",)
    maturity: str = "stable"
    gui_tier: str = "advanced"
    risk_class: str = "advanced"
    apply_timing: str = "immediate"
    origin_state_path: tuple[str, ...] = ()
    notes: str = ""
    operator_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["state_path"] = list(self.state_path)
        payload["compatibility_default_path"] = list(self.compatibility_default_path)
        payload["aliases"] = list(self.aliases)
        payload["command_aliases"] = list(self.command_aliases)
        payload["value_aliases"] = dict(self.value_aliases)
        payload["allowed_values"] = list(self.allowed_values)
        payload["readback_only_values"] = list(self.readback_only_values)
        payload["allowed_scopes"] = list(self.allowed_scopes)
        payload["origin_state_path"] = list(self.origin_state_path)
        payload["write_enabled"] = SETTING_WRITES_ENABLED
        payload["mutation_status"] = SETTING_MUTATION_STATUS
        return payload


def _setting(
    key: str,
    title: str,
    category: str,
    description: str,
    value_type: str,
    state_path: tuple[str, ...],
    compatibility_default_path: tuple[str, ...],
    command: str,
    **kwargs: Any,
) -> SettingDefinition:
    return SettingDefinition(
        key=key,
        title=title,
        category=category,
        description=description,
        value_type=value_type,
        state_path=state_path,
        compatibility_default_path=compatibility_default_path,
        command=command,
        **kwargs,
    )


SETTING_DEFINITIONS = (
    _setting(
        'goals.horizon_extension', 'Extended horizon writes', 'memory',
        'Enable explicit near/extra-long writes and imports. Off retains data; no prompt inclusion or scheduling.',
        'enum', ('modes', 'horizon_extension'), ('defaults', 'system_profile', 'horizon_extension'),
        'SET_HORIZON_EXTENSION({value})', allowed_values=('off', 'enabled'), compatibility_default='off',
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_extension_mutation', notes='Inspect/save remain available while off. Rich bundle saves are separate from SAVE_TASKS.',
    ),
    _setting(
        'goals.near_capacity', 'Near horizon capacity', 'memory',
        'Maximum rows admitted by growth; reducing this never evicts existing rows.',
        'integer', ('modes', 'near_horizon_capacity'), ('defaults', 'system_profile', 'near_horizon_capacity'),
        'SET_NEAR_HORIZON_CAPACITY({value})', minimum=0, maximum=10000, compatibility_default=8,
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_extension_mutation', notes='Storage admission only; not a view or request cap. Zero blocks growth.',
    ),
    _setting(
        'goals.extra_long_capacity', 'Extra-long horizon capacity', 'memory',
        'Maximum rows admitted by growth; reducing this never evicts existing rows.',
        'integer', ('modes', 'extra_long_horizon_capacity'), ('defaults', 'system_profile', 'extra_long_horizon_capacity'),
        'SET_EXTRA_LONG_HORIZON_CAPACITY({value})', minimum=0, maximum=10000, compatibility_default=10,
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_extension_mutation', notes='Imported rows retain full content subject to codec safety bounds; counts can exceed this growth cap.',
    ),
    _setting(
        'goals.horizon_context', 'Horizon request context', 'memory',
        'Select original dual-source context or one bounded full/collapsed horizon section.',
        'enum', ('modes', 'horizon_context'), ('defaults', 'system_profile', 'horizon_context'),
        'SET_HORIZON_CONTEXT({value})', allowed_values=('legacy', 'full', 'collapsed'), compatibility_default='legacy',
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_model_request', notes='Full/collapsed requires full history or explicit goals.horizon_responses=fresh_chain_on_change. Exact generated-range proof required. Stored memory unchanged.',
    ),
    _setting(
        'goals.horizon_responses', 'Horizon retained Responses policy', 'memory',
        'Explicitly allow horizon replacement/removal to start a fresh retained Responses chain.',
        'enum', ('modes', 'horizon_responses'), ('defaults', 'system_profile', 'horizon_responses'),
        'SET_HORIZON_RESPONSES({value})', allowed_values=('reject', 'fresh_chain_on_change'), compatibility_default='reject',
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_model_request', notes='Frozen per request; unchanged context inherits once. No automatic retry or uncertainty reset. Legacy rejection and full-history routes remain.',
    ),
    _setting(
        'goals.horizon_context_rows', 'Horizon context rows per bucket', 'memory',
        'Request display cap, separate from stored capacity; zero omits all horizon rows.',
        'integer', ('modes', 'horizon_context_rows'), ('defaults', 'system_profile', 'horizon_context_rows'),
        'SET_HORIZON_CONTEXT_ROWS({value})', minimum=0, maximum=32, compatibility_default=5,
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_model_request', notes='Full has six buckets; collapsed shares near/short and long/extra-long quotas. No eviction.',
    ),
    _setting(
        'goals.horizon_context_chars', 'Horizon context character budget', 'memory',
        'Maximum characters in the complete generated horizon section; omitted rows stay stored.',
        'integer', ('modes', 'horizon_context_chars'), ('defaults', 'system_profile', 'horizon_context_chars'),
        'SET_HORIZON_CONTEXT_CHARS({value})', minimum=512, maximum=64000, compatibility_default=8000,
        lock_key='execution', operator_only=True, gui_tier='advanced', maturity='experimental',
        apply_timing='next_model_request', notes='Includes source/coverage envelope; complete rows only. Whole request has separate token accounting.',
    ),
    _setting(
        "context.card_projection", "Message-card request projection", "context",
        "History preset or exact Description/Summary selection; Hybrid is the new-session default; off keeps originals.",
        "string", ("modes", "card_projection"), (), "SET_CARD_PROJECTION({value})",
        compatibility_default='{"mode":"off"}', lock_key="execution", operator_only=True, apply_timing="next_model_request",
        notes="Session setting, independent of display. New unconfigured sessions use hybrid: recent6 messages and latest2 user turns stay exact; older completed summaries use references. Presets: hybrid, summary, description, preferred, original_references; each retains unverified/protected material, explicit keep_original IDs and saved Original preference. keep_recent 0..128; keep_user_turns 1..32. Presets default current_or_frozen evidence and fresh_chain_on_change; no summary model is called. Legacy off remains the compatibility value. selected still requires exact message_id/revision/view items, maximum32; its evidence and Responses defaults stay current_task/reject. Off can keep fresh_chain_on_change for restoration. Existing explicit configuration wins. Failed/in-flight uncertainty requires explicit reset; no replay or file-body reads.",
    ),
    _setting(
        "context.selected_source_reads", "Selected source read commands", "context",
        "Allow explicit bounded command reads from active operator-selected navigation sources.",
        "enum", ("modes", "selected_source_reads"), (), "SET_SELECTED_SOURCE_READS({value})",
        allowed_values=("off", "selected"), compatibility_default="off", lock_key="execution", operator_only=True,
        notes="Off preserves existing behavior. READ_SELECTED_SOURCE requires exact current source ID/version and range. No arbitrary paths, automatic attachment, retry or sibling fallback. Existing GUI/CLI readers keep their own limits.",
    ),
    _setting(
        "context.navigation", "Selected navigation context", "context",
        "Opt-in JSON selection of versioned metadata cards; off preserves all existing request behavior.",
        "string", ("modes", "context_navigation"), (), "SET_NAVIGATION_CONTEXT({value})",
        compatibility_default='{"mode":"off"}', lock_key="execution", operator_only=True, apply_timing="next_model_request",
        notes="Exact preview source/selection/options. Partial omissions reject unless explicitly allowed; empty/header-only results always reject. Optional responses_policy=fresh_chain_on_change starts a new chain from current context on replacement/removal; reject retains the old selected-card gate. No remote deletion, body reads, history mutation or uncertain-work reset. Whole-request accounting remains observational.",
    ),
    _setting(
        "conversation.transcript", "Durable transcript recording", "context",
        "Opt-in durable history mutation events; metadata omits bodies, full_text preserves redacted text and image references.",
        "enum", ("modes", "transcript"), (), "SET_TRANSCRIPT_RECORDING({value})",
        allowed_values=("legacy", "metadata", "full_text"), compatibility_default="legacy", lock_key="execution", operator_only=True,
        notes="Legacy keeps existing logs. Enabling starts a new recording boundary; never restores history. Storage failure blocks covered history mutations before application; uncertain completion is exposed. Mode changes cannot erase recorded data.",
    ),
    _setting(
        "context.message_policy", "Explicit message policies", "context",
        "Enable per-message protection, expiry, inclusion and placement overrides; legacy preserves prior behavior.",
        "enum", ("modes", "message_policy"), (), "SET_MESSAGE_POLICY_MODE({value})",
        allowed_values=("legacy", "explicit"), compatibility_default="legacy", lock_key="execution", operator_only=True,
        apply_timing="immediate", notes="Changing modes cancels stale inference and invalidates provider continuation. No replay, immediate decay sweep or stored reordering. Saved overrides remain when disabled.",
    ),
    _setting(
        "context.accounting", "Request context accounting", "context",
        "Observe frozen assembled/wire inputs and provider usage without changing requests or history.",
        "enum", ("modes", "context_accounting"), (), "SET_CONTEXT_ACCOUNTING({value})",
        allowed_values=("legacy", "request"), compatibility_default="request", lock_key="execution", operator_only=True,
        apply_timing="next_model_request", notes="Legacy keeps the old history-only estimate. No automatic trimming, compaction, retry or inference. Current request evidence keeps its original settings.",
    ),
    _setting(
        "context.model_limits", "Per-model context declarations", "context",
        "JSON mapping exact model IDs to context_tokens and optional output_reserve. Empty means unknown.",
        "string", ("modes", "context_model_limits"), (), "SET_CONTEXT_MODEL_LIMITS({value})",
        compatibility_default="{}", lock_key="execution", operator_only=True, apply_timing="next_model_request",
        notes="Operator declarations, not provider discovery. No wildcard/family inheritance. Capacity and reserve only affect accounting displays; they do not change provider limits or request settings.",
    ),
    _setting(
        "context.compaction_advisory_percent", "Compaction advisory threshold (%)", "context",
        "Optional advisory against declared capacity minus reserved output. Zero disables the advisory.",
        "integer", ("modes", "compaction_advisory_percent"), (), "SET_COMPACTION_ADVISORY_PERCENT({value})",
        minimum=0, maximum=100, compatibility_default=0, lock_key="execution", operator_only=True,
        apply_timing="next_model_request", notes="Display only; reaching the threshold never calls a model or modifies history. Automatic Aurora_Compaction remains off.",
    ),
    _setting(
        "task.provider_recovery", "Provider overload recovery", "scheduler",
        "One bounded new request after a structured overload; requires fresh verified pixels or an explicit reviewed-readback turn.",
        "enum", ("continuation", "provider_recovery"), (), "SET_TASK_PROVIDER_RECOVERY({value})",
        allowed_values=("off", "overload_once"), compatibility_default="off", lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Session-only; off stops pending recovery immediately. Rollback restores the setting, never a stopped task. Five-second wait, one attempt per task, no action replay or budget renewal. Chat Completions with explicit API-key or ChatGPT auth only; adaptive Responses/auto auth remain operator recovery. Failed usage stays charged/unknown.",
    ),
    _setting(
        "task.quiet_recovery", "Quiet-task recovery", "scheduler",
        "Once allows one text-only reassessment after a successful response goes quiet for five seconds. No action replay or task restart.",
        "enum", ("continuation", "quiet_recovery"), (), "SET_TASK_QUIET_RECOVERY({value})",
        allowed_values=("off", "once"), compatibility_default="off", lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Session-only. Off also gates pending recovery immediately. Once latches at task start; all task budgets and cancellation still apply. Waiting/approval/error outcomes and capture waits do not trigger recovery. One attempt includes failed preparation; no automatic resend.",
    ),
    _setting(
        "execution.recording", "Execution recording", "execution",
        "Request bounded metadata recording at controller boundaries. Off closes and drains the current session; errors require explicit retry.",
        "enum", ("continuation", "recording", "mode"), (), "SET_EXECUTION_RECORDING({value})",
        allowed_values=("off", "boundaries"), compatibility_default="off", lock_key="execution", operator_only=True,
        apply_timing="next_runtime_tick", notes="Session-only; default off. Read effective_mode/state for actual writer status. Setting rollback restores the requested mode only; committed records are immutable. No screenshots, automatic deletion or replay.",
    ),
    _setting(
        "context.init_delivery", "Init delivery", "context",
        "System once omits exact Init history copies only when the full text is already in the system prompt. Stored history is preserved.",
        "enum", ("modes", "init_delivery"), (), "SET_INIT_DELIVERY({value})",
        allowed_values=("legacy", "system_once"), compatibility_default="legacy", lock_key="live_init",
        apply_timing="next_model_turn", notes="Edited or truncated Init stays included. Changing this invalidates an active adaptive Responses session; reset that session explicitly.",
    ),
    _setting(
        "task.continuation_mode", "Task continuation", "scheduler",
        "Bounded limits all model slots/wake reasons in one task; legacy retains unrestricted scheduler behavior.",
        "enum", ("continuation", "mode"), (), "SET_TASK_CONTINUATION({value})",
        allowed_values=("legacy", "bounded"), compatibility_default="legacy", lock_key="execution", operator_only=True,
        notes="New operator input can start another task after a stop. Does not enable inference or Auto; no remote cancellation or action rollback guarantee.",
    ),
    _setting(
        "task.max_model_turns", "Task model-turn limit", "scheduler",
        "Maximum model-turn admissions, across primary/review slots. Latched at the next task start.",
        "integer", ("continuation", "max_model_turns"), (), "SET_TASK_MAX_MODEL_TURNS({value})",
        minimum=1, maximum=10000, compatibility_default=8, lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Includes failed preparations; not a token, money or action-count budget.",
    ),
    _setting(
        "task.max_seconds", "Task time limit", "scheduler",
        "Elapsed-time admission limit; late model responses cannot launch new commands. Latched at next task start.",
        "float", ("continuation", "max_seconds"), (), "SET_TASK_MAX_SECONDS({value})",
        minimum=1, maximum=86400, compatibility_default=120.0, lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Checked between runtime operations. An already executing action or remote request may finish after the limit.",
    ),
    _setting(
        "task.outcome_reporting", "Task outcome reports", "scheduler",
        "Allow a standalone declared done/wait/approval/error report to stop automatic continuation. Latched at next bounded task start.",
        "boolean", ("continuation", "outcome_reporting"), (), "SET_TASK_OUTCOME_REPORTING({value})",
        compatibility_default=False, lock_key="execution", operator_only=True, apply_timing="next_task",
        notes="Session-only. A declaration is not verified success or approval. Pending plans and already admitted actions are preserved. New operator input starts a new task after a stop.",
    ),
    _setting(
        "task.objective_mode", "Next-task operator context", "scheduler",
        "Retain queued operator messages outside ordinary chat decay and the recent-text window for a bounded task.",
        "enum", ("continuation", "objective_mode"), (), "SET_TASK_OBJECTIVE_MODE({value})",
        allowed_values=("legacy", "operator"), compatibility_default="legacy", lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Session-only, original user role. Clarifications append in order; stop clears retained text. Capacity 32 messages/32768 characters; overflow stops before inference, never silently truncates. Does not start work or preserve text across restart.",
    ),
    _setting(
        "task.plan_carry_policy", "Next-task inference plan", "scheduler",
        "Carry queued plans, or discard explicitly task-scoped plans from a previous task. Operator and unattributed plans are preserved.",
        "enum", ("continuation", "plan_carry_policy"), (), "SET_TASK_PLAN_CARRY_POLICY({value})",
        allowed_values=("carry", "discard_previous"), compatibility_default="carry", lock_key="execution",
        operator_only=True, apply_timing="next_task", notes="Session-only. Runs at bounded-task start before plan consumption; does not undo already applied overrides or settings.",
    ),
    _setting(
        "task.pending_carry_policy", "Next-task pending proposals", "scheduler",
        "Carry, hold for operator review, or discard explicitly task-scoped unsubmitted proposals from previous tasks.",
        "enum", ("continuation", "pending_carry_policy"), (), "SET_TASK_PENDING_CARRY_POLICY({value})",
        allowed_values=("carry", "hold_previous", "discard_previous"), compatibility_default="carry", lock_key="execution",
        operator_only=True, apply_timing="next_task", notes="Session-only. Operator/unattributed and reserved/uncertain rows remain. Task-held proposals need operator APPROVE_PENDING or CLEAR_PENDING; carry does not release an existing hold. No automatic retry/rollback.",
    ),
    _setting(
        "task.max_commands", "Task command budget", "scheduler",
        "Maximum expanded command bindings reserved for automatic admission in one bounded task. Zero disables this budget; latched at next task start.",
        "integer", ("continuation", "max_commands"), (), "SET_TASK_MAX_COMMANDS({value})",
        minimum=0, maximum=1000000, compatibility_default=0, lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Whole batches reject when they do not fit. Failed/cancelled admissions are not refunded. A binding may perform many inputs. Direct operator commands and standalone task controls are outside this counter; legacy behavior is unchanged.",
    ),
    _setting(
        "task.max_reported_tokens", "Task reported-token threshold", "scheduler",
        "Stop automatic continuation and response commands when provider-reported total tokens reach this threshold. Zero disables it; latched at next task start.",
        "integer", ("continuation", "max_reported_tokens"), (), "SET_TASK_MAX_REPORTED_TOKENS({value})",
        minimum=0, maximum=1000000000, compatibility_default=0, lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Response-boundary threshold, not a hard token or spending cap: the last request can overshoot. Missing usage follows task.unknown_usage_policy. No token estimates or billing-route changes.",
    ),
    _setting(
        "task.unknown_usage_policy", "Missing token usage", "scheduler",
        "Continue with explicit unknown coverage, or stop after an unmetered request when a reported-token threshold is enabled. Latched at next task start.",
        "enum", ("continuation", "unknown_usage_policy"), (), "SET_TASK_UNKNOWN_USAGE_POLICY({value})",
        allowed_values=("continue", "stop"), compatibility_default="continue", lock_key="execution", operator_only=True,
        apply_timing="next_task", notes="Does nothing when the reported-token threshold is zero. Continue does not treat missing usage as zero or promise a complete bill; stop cannot undo the request that already happened.",
    ),
    _setting(
        "scheduler.readback_wake_enabled", "Continue after command readback", "scheduler",
        "Wake a follow-up for eligible discovery or reviewed receipt data, according to readback scope. Requires bounded task mode.",
        "boolean", ("scheduler", "readback_wake_enabled"), (), "SET_READBACK_WAKE({value})",
        compatibility_default=False, lock_key="reasoning", apply_timing="immediate_scheduler",
        notes="Waits for the whole batch and any post-action capture boundary. Reviewed scope includes supported model-requested mutations; never replays commands.",
    ),
    _setting(
        "scheduler.readback_scope", "Command readback scope", "scheduler",
        "Discovery preserves history-based lookup delivery; reviewed additionally includes bounded task-correlated settings, goals, history and retrieval receipts.",
        "enum", ("scheduler", "readback_scope"), (), "SET_READBACK_SCOPE({value})",
        allowed_values=("discovery", "reviewed"), compatibility_default="discovery", lock_key="reasoning",
        gui_tier="advanced", risk_class="advanced", apply_timing="next_receipt_and_request",
        notes="Session-only; requires bounded task mode. Future receipts are retained, not backfilled. Wake is separately controlled. Receipt data is independent of chat decay, visibly bounded, and never command replay.",
    ),
    _setting(
        "runtime.assistant_policy", "Assistant task-flow policy", "execution",
        "Task flow admits discovery, enabled capture requests, one-turn plans, bounded GB overworld movement and battle menu steps in Auto. Legacy keeps previous review decisions.",
        "enum", ("modes", "assistant_policy"), ("defaults", "system_profile", "assistant_policy"),
        "SET_ASSISTANT_POLICY({value})", allowed_values=("legacy", "task_flow"),
        compatibility_default="legacy", lock_key="execution", gui_tier="advanced", risk_class="advanced",
        notes="Does not enable inference or Auto. New directional holds are bounded to 1s overworld or .25s battle. Unknown scenes, longer directional input, persistence and permanent settings retain review. Existing locks and input ownership apply.",
    ),
    _setting(
        "auth.subscription_policy", "Subscription stream policy", "auth",
        "Legacy retains the cooperative stream reader. Bounded uses one owned HTTP worker with 90s read idle and a 180s inference deadline, locally terminable on Cancel.",
        "enum", ("models", "subscription_policy"), (), "SET_SUBSCRIPTION_POLICY({value})",
        allowed_values=("legacy", "bounded"), compatibility_default="legacy", lock_key="auth", operator_only=True,
        apply_timing="next_model_request", maturity="experimental",
        notes="Session-only; subscription route only. Auth/catalog preflight retains existing bounded calls. Local stop does not guarantee provider cancellation. No replay or API fallback; bounded pipe input/result limits apply.",
    ),
    _setting(
        "inference.service_tier", "Service speed priority", "inference",
        "Requested service priority, independent of reasoning effort. Regular omits acceleration; subscription catalog must advertise other tiers.",
        "enum", ("models", "service_tier"), (), "SET_SERVICE_TIER({value})",
        allowed_values=("regular", "priority", "ultrafast"), value_aliases=(("fast", "priority"),),
        compatibility_default="regular", lock_key="reasoning", gui_tier="advanced", risk_class="advanced",
        apply_timing="next_model_turn", notes="Session-only. Accelerated tiers currently require openai_chatgpt; no automatic fallback. Increased subscription usage may apply.",
    ),
    _setting(
        "game.scene_policy", "Gameplay scene policy", "gameplay",
        "Evidence uses fresh model observation/scene sections with token boundaries and conflict checks. Legacy retains mixed-context substring inference.",
        "enum", ("modes", "gameplay_scene_policy"), ("defaults", "system_profile", "gameplay_scene_policy"),
        "SET_GAMEPLAY_SCENE_POLICY({value})", allowed_values=("evidence", "legacy"),
        compatibility_default="legacy", lock_key="action", gui_tier="advanced", risk_class="advanced",
        apply_timing="next_scene_evaluation", notes="New sessions default to evidence. Text reports are not verified image perception; unknown scenes remain reviewed.",
    ),
    _setting(
        "goals.hierarchy_dispatch", "Hierarchy command dispatch", "memory",
        "Legacy routes Level 1 commands; advisory keeps hierarchy as notes. Explicit commands remain available.",
        "enum", ("modes", "hierarchy_dispatch"), ("defaults", "system_profile", "hierarchy_dispatch"),
        "SET_HIERARCHY_DISPATCH({value})", allowed_values=("legacy", "advisory"),
        compatibility_default="legacy", lock_key="execution", operator_only=True, gui_tier="advanced",
        apply_timing="next_response", notes="Changing policy disarms retained hierarchy until a fresh hierarchy arrives. Does not cancel already admitted commands or erase memory.",
    ),
    _setting(
        "goals.horizon_provenance", "Horizon edit provenance recording", "memory",
        "Record future edits, links, replacements, hierarchy refreshes and new entries in preserve-mode appends. Legacy append and unknown older origins remain unattributed.",
        "enum", ("modes", "horizon_provenance"), ("defaults", "system_profile", "horizon_provenance"),
        "SET_HORIZON_PROVENANCE({value})", allowed_values=("off", "record"),
        compatibility_default="off", lock_key="execution", operator_only=True, gui_tier="advanced",
        apply_timing="next_entry_mutation", notes="Off stops new attribution without erasing imported origins. No selective merge, execution or automatic origin backfill. Versioned saves retain evidence; legacy saves disclose omission.",
    ),
    _setting(
        "goals.horizon_append", "Horizon append identity policy", "memory",
        "Legacy rebuilds changed lists. Preserve retains surviving IDs, links and origins; only new entries can receive provenance when recording is enabled.",
        "enum", ("modes", "horizon_append"), ("defaults", "system_profile", "horizon_append"),
        "SET_HORIZON_APPEND({value})", allowed_values=("legacy", "preserve"),
        compatibility_default="legacy", lock_key="execution", operator_only=True, gui_tier="advanced",
        apply_timing="next_append", notes="No retroactive recovery of lost identities. Normalization may revise text and clear stale writer claims. Explicit replacements and hierarchy synchronization retain their separate policies.",
    ),
    _setting(
        "goals.horizon_sync", "Hierarchy to horizon synchronization", "memory",
        "Legacy replaces four horizon lists from hierarchy levels; preserve skips all hierarchy-to-horizon updates, including previously derived entries.",
        "enum", ("modes", "horizon_sync"), ("defaults", "system_profile", "horizon_sync"),
        "SET_HORIZON_SYNC({value})", allowed_values=("legacy", "preserve"),
        compatibility_default="legacy", lock_key="execution", operator_only=True, gui_tier="advanced",
        apply_timing="next_hierarchy", notes="Preserve freezes hierarchy synchronization, not explicit edits. It does not distinguish manual from derived entries, merge or rank them. Existing memory commands still update their own lists.",
    ),
    _setting(
        "conversation.input_recovery", "Durable input recovery", "memory",
        "Legacy keeps the in-memory input queue. Durable stores identified inbox input locally, holds it after restart, and requires explicit retry. Does not persist shell/audio input or automatically resend.",
        "enum", ("modes", "input_recovery"), (),
        "SET_INPUT_RECOVERY({value})", allowed_values=("legacy", "durable"),
        compatibility_default="legacy", lock_key="execution", operator_only=True,
        apply_timing="paused_empty_queue", notes="Session-only; AURORA_INPUT_RECOVERY selects startup mode. Local full message text is stored; no automatic replay.",
    ),
    _setting(
        "conversation.input_recovery_archives", "Recovery archive support", "memory",
        "Off preserves v1/v2-only startup. Verified permits v3 referenced archives, verifying all segments before admission/publication. Enabling does not activate an archive or replay input.",
        "enum", ("modes", "input_recovery_archives"), (),
        "SET_INPUT_RECOVERY_ARCHIVES({value})", allowed_values=("off", "verified"),
        compatibility_default="off", lock_key="execution", operator_only=True, gui_tier="advanced",
        apply_timing="paused_empty_queue", notes="Session-only setter; AURORA_INPUT_RECOVERY_ARCHIVES selects startup support. Keep verified configured when restarting a v3 store. Disabling on active v3 is rejected; no automatic downgrade.",
    ),
    _setting(
        "memory.journal_order", "Journal snapshot selection", "memory",
        "Legacy shows the first retained entries; recent selects the newest retained tail in insertion order. Full PinnedInfo remains complete.",
        "enum", ("modes", "journal_order"), (),
        "SET_JOURNAL_ORDER({value})", allowed_values=("legacy", "recent"),
        compatibility_default="legacy", lock_key="execution", operator_only=True,
        apply_timing="next_memory_projection", notes="Session-only. Legacy default; no stored memory mutation.",
    ),
    _setting(
        "goals.completed_projection", "Completed-goal horizon hints", "memory",
        "Legacy hides hints; annotate reviews exact text matches; linked shows explicit entry-to-goal status (including missing targets). Completion history is declared, not verified. No plans are deleted or executed.",
        "enum", ("modes", "completed_projection"), (),
        "SET_COMPLETED_GOAL_PROJECTION({value})", allowed_values=("legacy", "annotate", "linked"),
        compatibility_default="legacy", lock_key="execution", operator_only=True,
        apply_timing="next_memory_projection", notes="Session-only, legacy default. Linked view lazily creates identity metadata; text lists remain unchanged. Versioned task saves preserve links.",
    ),
    _setting(
        "goals.inferred_policy", "Narrative-derived goals", "memory",
        "Legacy promotes narrative keywords into Apriority goals. Explicit-only accepts explicit goal sections/commands and labels retained generic goals as unverified; it never deletes or completes them.",
        "enum", ("modes", "inferred_goal_policy"), (),
        "SET_INFERRED_GOAL_POLICY({value})", allowed_values=("legacy", "explicit_only"),
        compatibility_default="legacy", lock_key="execution", operator_only=True,
        apply_timing="next_memory_projection", notes="Session-only; AURORA_INFERRED_GOAL_POLICY selects startup mode. Applies to subsequent promotion and projection, not stored goals or outcome verification.",
    ),
    _setting(
        "goals.save_format", "Goal save format", "memory",
        "Versioned saves retain optional horizon identities/links in v2, or use v1 without them. Legacy preserves the old task shape and explicitly omits identity metadata. Both use recursive IDs, validation and atomic replacement.",
        "enum", ("modes", "goal_save_format"), ("defaults", "system_profile", "goal_save_format"),
        "SET_GOAL_SAVE_FORMAT({value})", allowed_values=("versioned", "legacy"),
        compatibility_default="legacy", lock_key="execution", gui_tier="advanced", risk_class="advanced",
        apply_timing="next_explicit_save", notes="Both formats load automatically. Malformed/duplicate-ID files are rejected unchanged; saves do not happen automatically.",
    ),
    _setting(
        "auth.mode",
        "Authentication mode",
        "access",
        "Credential route Aurora will resolve before a model request.",
        "enum",
        ("modes", "auth"),
        ("defaults", "system_profile", "auth_mode"),
        "SET_AUTH_MODE({value})",
        aliases=("auth", "auth_mode"),
        lock_key="auth",
        allowed_values=("api_key", "openai_chatgpt", "codex_oauth", "auto"),
        compatibility_default="api_key",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_auth_resolution",
    ),
    _setting(
        "runtime.live",
        "Live model loop",
        "runtime",
        "Whether Aurora may send model requests and process model responses.",
        "boolean",
        ("modes", "live"),
        (),
        "SET_LIVE_MODE({value})",
        aliases=("live", "live_mode"),
        value_aliases=(("live", True), ("safe", False)),
        lock_key="live",
        compatibility_default=False,
        gui_tier="recovery-critical",
        risk_class="recovery-critical",
        apply_timing="immediate_model_loop_gate",
    ),
    _setting(
        "runtime.execution",
        "Execution mode",
        "runtime",
        "Approval and execution posture for commands proposed by the model.",
        "enum",
        ("modes", "execution"),
        ("defaults", "system_profile", "execution_mode"),
        "SET_EXECUTION_MODE({value})",
        aliases=("execution", "execution_mode"),
        value_aliases=(("review", "safe"), ("guided", "assist"), ("live", "auto")),
        lock_key="execution",
        allowed_values=("safe", "assist", "auto"),
        compatibility_default="assist",
        gui_tier="recovery-critical",
        risk_class="recovery-critical",
        apply_timing="immediate_command_policy",
    ),
    _setting(
        "runtime.action",
        "Action mode",
        "runtime",
        "Controller family available to Aurora for approved actions.",
        "enum",
        ("modes", "action"),
        ("defaults", "system_profile", "action_mode"),
        "SET_ACTION_MODE({value})",
        aliases=("action", "action_mode"),
        value_aliases=(("game", "gb"), ("gameboy", "gb"), ("game_boy", "gb"),
                       ("pyautogui", "pyag"), ("desktop", "pyag"), ("off", "none"),
                       ("disabled", "none"), ("clear", "none")),
        lock_key="action",
        allowed_values=("none", "gb", "pyag"),
        compatibility_default="gb",
        gui_tier="recovery-critical",
        risk_class="recovery-critical",
        apply_timing="immediate_action_dispatch",
    ),
    _setting(
        "game.profile",
        "Game profile",
        "gameplay",
        "Gameplay assumptions, prompts, controls, and save-state guidance.",
        "enum",
        ("modes", "game_profile"),
        ("defaults", "system_profile", "game_profile"),
        "SET_GAME_PROFILE({value})",
        aliases=("game", "game_profile"),
        allowed_values=("firered", "blue"),
        compatibility_default="firered",
        gui_tier="basic",
        risk_class="basic",
        apply_timing="next_gameplay_reasoning",
        origin_state_path=("modes", "game_profile_source"),
    ),
    _setting(
        "model.text",
        "Text model",
        "models",
        "Model used for text-oriented Aurora turns.",
        "string",
        ("models", "text"),
        ("defaults", "system_profile", "text_model"),
        "SET_TEXT_MODEL({value})",
        aliases=("text_model",),
        lock_key="models",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_model_turn",
        notes="Available model names come from the runtime model catalog and are not frozen in this registry.",
    ),
    _setting(
        "model.vision",
        "Vision model",
        "models",
        "Model selected for vision-oriented Aurora turns.",
        "string",
        ("models", "vision"),
        ("defaults", "system_profile", "vision_model"),
        "SET_VISION_MODEL({value})",
        aliases=("vision_model",),
        lock_key="models",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_model_turn",
        notes="Available model names come from the runtime model catalog and are not frozen in this registry.",
    ),
    _setting(
        "model.reasoning",
        "Reasoning model",
        "models",
        "Model selected when Aurora requests a reasoning-oriented turn.",
        "string",
        ("models", "reasoning"),
        ("defaults", "system_profile", "reasoning_model"),
        "SET_REASONING_MODEL({value})",
        aliases=("reasoning_model",),
        lock_key="models",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_model_turn",
        notes="Available model names come from the runtime model catalog and are not frozen in this registry.",
    ),
    _setting(
        "model.transport", "Model transport", "models",
        "Explicit live transport selection. Responses requires Astra/API-key auth and keeps provider history. An intervening Chat Completions turn requires an explicit Responses reset. Does not enable live mode.",
        "enum", ("models", "transport"), ("defaults", "system_profile", "model_transport"),
        "SET_MODEL_TRANSPORT({value})", aliases=("model_transport",), lock_key="models",
        allowed_values=("chat_completions", "responses"), compatibility_default="chat_completions",
        gui_tier="advanced", risk_class="advanced", apply_timing="next_model_turn",
        notes="Session-only; defaults profiles do not save transport. Changes are rejected while model I/O is active or draining.",
    ),
    _setting(
        "inference.reasoning_effort",
        "Session reasoning effort",
        "inference",
        "Default reasoning effort before model-specific compatibility normalization.",
        "enum",
        ("models", "reasoning_effort"),
        ("defaults", "system_profile", "reasoning_effort"),
        "SET_SESSION_REASONING_EFFORT({value})",
        aliases=("reasoning_effort", "effort"),
        command_aliases=("SET_REASONING_EFFORT",),
        lock_key="reasoning",
        allowed_values=("minimal", "none", "low", "medium", "high", "xhigh", "max"),
        compatibility_default="none",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_model_turn",
        notes="The active model may support only a subset; Model Status remains the compatibility truth surface.",
    ),
    _setting(
        "inference.verbosity",
        "Session verbosity",
        "inference",
        "Default response verbosity for model families that support it.",
        "enum",
        ("models", "verbosity"),
        ("defaults", "system_profile", "verbosity"),
        "SET_MODEL_VERBOSITY({value})",
        aliases=("verbosity", "model_verbosity"),
        lock_key="reasoning",
        allowed_values=("low", "medium", "high"),
        compatibility_default="medium",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_model_turn",
    ),
    _setting(
        "inference.temperature",
        "Model temperature",
        "inference",
        "Sampling temperature used by Aurora where the selected model accepts it.",
        "float",
        ("models", "temperature"),
        ("defaults", "system_profile", "temperature"),
        "SET_TEMPERATURE({value})",
        aliases=("temperature",),
        lock_key="temperature",
        minimum=0.0,
        maximum=2.0,
        compatibility_default=0.0,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_model_turn",
    ),
    _setting(
        "scheduler.profile",
        "Turn scheduler profile",
        "scheduler",
        "Named bundle for Aurora turn wake and pacing thresholds.",
        "enum",
        ("scheduler", "profile"),
        ("defaults", "system_profile", "turn_scheduler_profile"),
        "SET_TURN_SCHEDULER_PROFILE({value})",
        aliases=("scheduler_profile", "turn_scheduler_profile"),
        value_aliases=(("default", "balanced"), ("fast", "responsive"), ("quick", "responsive"),
                       ("slow", "conservative"), ("per_capture", "legacy"), ("per-capture", "legacy")),
        lock_key="reasoning",
        allowed_values=("responsive", "balanced", "conservative", "legacy"),
        readback_only_values=("custom",),
        compatibility_default="balanced",
        gui_tier="basic",
        risk_class="basic",
        apply_timing="immediate_scheduler",
        notes="custom is a readback state produced by manual timing changes; it is not directly applicable as a named profile.",
    ),
    _setting(
        "scheduler.mode",
        "Turn scheduler mode",
        "scheduler",
        "Wake strategy for capture-driven, event-driven, or hybrid turns.",
        "enum",
        ("scheduler", "mode"),
        ("defaults", "system_profile", "turn_scheduler_mode"),
        "SET_TURN_SCHEDULER_MODE({value})",
        aliases=("scheduler_mode", "turn_scheduler_mode"),
        value_aliases=(("legacy", "per_capture"), ("capture", "per_capture"), ("per-capture", "per_capture"),
                       ("capture_tick", "per_capture"), ("capture-tick", "per_capture"),
                       ("event_driven", "event"), ("event-driven", "event"), ("tool_loop", "event"),
                       ("tool-loop", "event"), ("hybrid_event", "hybrid"), ("hybrid-event", "hybrid"),
                       ("codex_like", "hybrid"), ("codex-like", "hybrid")),
        lock_key="reasoning",
        allowed_values=("per_capture", "event", "hybrid"),
        compatibility_default="hybrid",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_scheduler",
    ),
    _setting(
        "scheduler.heartbeat_seconds",
        "Turn heartbeat seconds",
        "scheduler",
        "Maximum quiet interval before a heartbeat can wake a turn; zero explicitly disables periodic model turns.",
        "float",
        ("scheduler", "heartbeat_seconds"),
        ("defaults", "system_profile", "turn_heartbeat_seconds"),
        "SET_TURN_HEARTBEAT_SECONDS({value})",
        aliases=("heartbeat", "turn_heartbeat_seconds"),
        lock_key="reasoning",
        minimum=0.0,
        compatibility_default=2.25,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_scheduler",
    ),
    _setting(
        "scheduler.min_gap_seconds",
        "Turn minimum gap seconds",
        "scheduler",
        "Minimum spacing between model-turn submissions.",
        "float",
        ("scheduler", "min_gap_seconds"),
        ("defaults", "system_profile", "turn_min_gap_seconds"),
        "SET_TURN_MIN_GAP_SECONDS({value})",
        aliases=("min_gap", "turn_min_gap_seconds"),
        lock_key="reasoning",
        minimum=0.0,
        compatibility_default=0.55,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_scheduler",
    ),
    _setting(
        "scheduler.capture_wake_enabled",
        "Capture-change scheduler wake",
        "scheduler",
        "Whether settled capture changes may wake a model turn in hybrid scheduler mode.",
        "boolean",
        ("scheduler", "capture_wake_enabled"),
        ("defaults", "system_profile", "turn_capture_wake_enabled"),
        "SET_TURN_CAPTURE_WAKE({value})",
        aliases=("capture_wake_enabled",),
        lock_key="reasoning",
        compatibility_default=True,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_scheduler",
    ),
    _setting(
        "scheduler.capture_wake_debounce_seconds",
        "Capture-change debounce seconds",
        "scheduler",
        "Settle delay before a changed capture may wake a model turn.",
        "float",
        ("scheduler", "capture_wake_debounce_seconds"),
        ("defaults", "system_profile", "turn_capture_wake_debounce_seconds"),
        "SET_TURN_CAPTURE_WAKE_DEBOUNCE_SECONDS({value})",
        aliases=("capture_wake_debounce",),
        lock_key="reasoning",
        minimum=0.0,
        compatibility_default=0.9,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_scheduler",
    ),
    _setting(
        "scheduler.post_action_settle_seconds",
        "Post-action settle seconds",
        "scheduler",
        "Delay after an action result before scheduler follow-up may proceed.",
        "float",
        ("scheduler", "post_action_settle_seconds"),
        ("defaults", "system_profile", "turn_post_action_settle_seconds"),
        "SET_TURN_POST_ACTION_SETTLE_SECONDS({value})",
        aliases=("post_action_settle",),
        lock_key="reasoning",
        minimum=0.0,
        compatibility_default=0.55,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_scheduler",
    ),
    _setting(
        "capture.screenshot_interval",
        "Screenshot interval seconds",
        "capture",
        "Requested screenshot polling interval before idle floors and other effective cadence rules.",
        "float",
        ("modes", "screenshot_interval"),
        ("defaults", "system_profile", "screenshot_interval"),
        "SET_SCREENSHOT_INTERVAL({value})",
        aliases=("screenshot_interval", "capture_interval"),
        lock_key="screenshot_interval",
        minimum=0.02,
        compatibility_default=0.12,
        gui_tier="advanced",
        risk_class="risky",
        apply_timing="next_capture_cycle",
        notes="The exported effective_screenshot_interval may be slower while Aurora is idle.",
    ),
    _setting(
        "capture.mode",
        "Screenshot capture mode",
        "capture",
        "Heartbeat captures periodically; request_only captures only when the demand service has a due request.",
        "enum",
        ("modes", "capture_mode"),
        ("defaults", "system_profile", "capture_mode"),
        "SET_CAPTURE_MODE({value})",
        allowed_values=("heartbeat", "request_only"),
        compatibility_default="heartbeat",
        lock_key="screenshot_interval",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_capture_cycle",
        notes="Independent of inference scheduling. In-flight capture may finish. Request-only with demand disabled produces no new captures.",
    ),
    _setting(
        "capture.command_policy", "Command-batch capture", "capture",
        "Legacy requests captures immediately; batch_end shares one post-batch observation. batch_end_explicit additionally uses only the requested delay for proven capture-only batches.",
        "enum", ("modes", "capture_command_policy"), (), "SET_CAPTURE_COMMAND_POLICY({value})",
        allowed_values=("legacy", "batch_end", "batch_end_explicit"), compatibility_default="legacy", lock_key="screenshot_interval",
        operator_only=True, gui_tier="advanced", apply_timing="next_command_batch",
        notes="Session-only, latched at batch start. batch_end keeps the longest explicit/default delay for every batch. batch_end_explicit skips the default floor only for a successful batch containing exclusively capture requests; input, mixed, failed or incomplete receipts retain it. Longer pending requests are preserved. Cancellation discards deferred requests. No frame reuse, automatic retry, visual-stability guarantee or periodic-capture change. Direct capture calls retain immediate behavior.",
    ),
    _setting(
        "capture.provenance_policy",
        "Capture freshness policy",
        "capture",
        "Verified requires pixels acquired after the action settle boundary; legacy retains counter/clock freshness checks.",
        "enum",
        ("modes", "capture_provenance_policy"),
        ("defaults", "system_profile", "capture_provenance_policy"),
        "SET_CAPTURE_PROVENANCE_POLICY({value})",
        allowed_values=("verified", "legacy"),
        compatibility_default="verified",
        lock_key="screenshot_interval",
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_scheduler_check",
        notes="Unknown legacy frame provenance is never upgraded to verified. Both paths retain request generations and cancellation protection.",
    ),
    _setting(
        "capture.geometry_policy", "Capture geometry policy", "capture",
        "Verified captures an explicit physical rectangle; legacy keeps startup scaling and default desktop grabs.",
        "enum", ("modes", "capture_geometry_policy"), ("defaults", "system_profile", "capture_geometry_policy"),
        "SET_CAPTURE_GEOMETRY_POLICY({value})", allowed_values=("verified", "legacy"),
        compatibility_default="verified", lock_key="screenshot_interval", gui_tier="advanced", risk_class="advanced",
        apply_timing="next_acquisition",
        notes="Existing in-flight frames keep their own geometry. This does not calibrate or convert desktop input commands.",
    ),
    _setting(
        "capture.target", "Capture target", "capture",
        "Choose primary monitor, virtual desktop, foreground window or its client area for verified geometry.",
        "enum", ("modes", "capture_target"), ("defaults", "system_profile", "capture_target"),
        "SET_CAPTURE_TARGET({value})", allowed_values=("legacy_options", "primary", "virtual", "foreground", "foreground_client"),
        compatibility_default="legacy_options", lock_key="screenshot_interval", gui_tier="advanced", risk_class="advanced",
        apply_timing="next_verified_acquisition",
        notes="legacy_options resolves existing flags: native cursor first (primary), current window next, then entire screen. Legacy geometry ignores this selector. Foreground is a desktop crop; overlapping windows may be visible.",
    ),
    _setting(
        "capture.resize_policy", "Capture resize", "capture",
        "Stretch keeps the legacy canvas; fit preserves proportions within that canvas without padding. Verified geometry only.",
        "enum", ("modes", "capture_resize_policy"), ("defaults", "system_profile", "capture_resize_policy"),
        "SET_CAPTURE_RESIZE_POLICY({value})", allowed_values=("stretch", "fit"),
        compatibility_default="stretch", lock_key="screenshot_interval", gui_tier="advanced", risk_class="advanced",
        apply_timing="next_verified_acquisition",
        notes="Policy is frozen in each frame. Fit redraws the static overlay on the actual canvas; pixel rounding is recorded in its transform. Legacy geometry keeps its existing resize path.",
    ),
    _setting(
        "capture.request_timeout_seconds", "Capture request timeout (s; 0 = unlimited)", "capture",
        "Total monotonic deadline from request admission through settle, acquisition, drawing and publication. Zero preserves unlimited waiting.",
        "float", ("modes", "capture_request_timeout_seconds"), ("defaults", "system_profile", "capture_request_timeout_seconds"),
        "SET_CAPTURE_REQUEST_TIMEOUT({value})", minimum=0.0, compatibility_default=0.0,
        lock_key="screenshot_interval", gui_tier="advanced", risk_class="advanced", apply_timing="next_capture_request",
        notes="Latched per request. Expiry rejects late pixels and blocks automatic observation continuation; it does not interrupt an OS call. Explicit request or cancellation recovers the wait.",
    ),
    _setting(
        "capture.request_max_attempts", "Capture request attempts (0 = unlimited)", "capture",
        "Maximum acquisition attempts for one request; zero preserves unlimited retries. Legacy drawing recapture shares its parent's attempt.",
        "integer", ("modes", "capture_request_max_attempts"), ("defaults", "system_profile", "capture_request_max_attempts"),
        "SET_CAPTURE_REQUEST_ATTEMPTS({value})", minimum=0, compatibility_default=0,
        lock_key="screenshot_interval", gui_tier="advanced", risk_class="advanced", apply_timing="next_capture_request",
        notes="Attempts use the existing one-second publication lease. Failure of the final attempt, or expiry of its lease, is terminal. Heartbeat cannot add attempts beyond the budget.",
    ),
    _setting(
        "capture.demand_enabled",
        "Demand capture enabled",
        "capture",
        "Whether commands and explicit requests may ask the capture service for a fresh frame.",
        "boolean",
        ("scheduler", "demand_capture_enabled"),
        ("defaults", "system_profile", "demand_capture_enabled"),
        "SET_DEMAND_CAPTURE({value})",
        aliases=("demand_capture", "demand_capture_enabled"),
        lock_key="screenshot_interval",
        compatibility_default=True,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="immediate_capture_service",
    ),
    _setting(
        "vision.image_detail",
        "Image detail",
        "vision",
        "Default image detail before model-specific compatibility normalization.",
        "enum",
        ("advanced", "image_detail"),
        ("defaults", "system_profile", "advanced", "image_detail"),
        "SET_IMAGE_DETAIL({value})",
        aliases=("image_detail",),
        allowed_values=("low", "high", "auto", "original"),
        compatibility_default="low",
        gui_tier="advanced",
        risk_class="risky",
        apply_timing="next_image_request",
        notes="original is model-dependent; the runtime may normalize it to high for unsupported models.",
    ),
    _setting(
        "runtime.live_init",
        "Live initialization prompt",
        "runtime",
        "Whether Aurora loads its full live initialization prompt when that path is used.",
        "boolean",
        ("modes", "load_live_init_prompt"),
        ("defaults", "system_profile", "load_live_init_prompt"),
        "SET_LIVE_INIT({value})",
        aliases=("live_init", "load_live_init_prompt"),
        lock_key="live_init",
        compatibility_default=False,
        gui_tier="advanced",
        risk_class="advanced",
        apply_timing="next_live_initialization",
    ),
)


def normalize_setting_key(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidSettingKeyError("Setting keys must be strings.")
    normalized = value.strip().lower()
    if not normalized or not _KEY_PATTERN.fullmatch(normalized):
        raise InvalidSettingKeyError(
            "Invalid setting key syntax. Use a canonical dotted key or a documented alias."
        )
    return normalized


def _build_setting_indexes() -> tuple[dict[str, SettingDefinition], dict[str, str]]:
    definitions: dict[str, SettingDefinition] = {}
    aliases: dict[str, str] = {}
    for definition in SETTING_DEFINITIONS:
        key = normalize_setting_key(definition.key)
        if key != definition.key or key in definitions or key in aliases:
            raise RuntimeError(f"Duplicate or non-normalized setting key: {definition.key}")
        if definition.value_type not in {"boolean", "enum", "float", "integer", "string"}:
            raise RuntimeError(f"Unsupported setting value type for {key}: {definition.value_type}")
        if definition.value_type == "enum" and not definition.allowed_values:
            raise RuntimeError(f"Enum setting {key} requires allowed values.")
        definitions[key] = definition
        for alias in definition.aliases:
            normalized_alias = normalize_setting_key(alias)
            if normalized_alias in definitions or normalized_alias in aliases:
                raise RuntimeError(f"Duplicate setting alias: {normalized_alias}")
            aliases[normalized_alias] = key
    return definitions, aliases


_SETTING_BY_KEY, _SETTING_ALIAS_TO_KEY = _build_setting_indexes()


def registry_summary() -> dict[str, Any]:
    categories = sorted({definition.category for definition in SETTING_DEFINITIONS})
    maturities = sorted({definition.maturity for definition in SETTING_DEFINITIONS})
    return {
        "schema_version": SETTINGS_REGISTRY_SCHEMA_VERSION,
        "mode": "transactional_runtime_session",
        "write_enabled": SETTING_WRITES_ENABLED,
        "setting_count": len(SETTING_DEFINITIONS),
        "alias_count": len(_SETTING_ALIAS_TO_KEY),
        "categories": categories,
        "maturities": maturities,
        "mutation_status": SETTING_MUTATION_STATUS,
    }


def resolve_setting_definition(key: Any) -> SettingDefinition:
    normalized = normalize_setting_key(key)
    canonical = _SETTING_ALIAS_TO_KEY.get(normalized, normalized)
    definition = _SETTING_BY_KEY.get(canonical)
    if definition is not None:
        return definition
    candidates = list(_SETTING_BY_KEY) + list(_SETTING_ALIAS_TO_KEY)
    suggestions = difflib.get_close_matches(normalized, candidates, n=3, cutoff=0.58)
    suffix = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
    raise UnknownSettingKeyError(f"Unknown Aurora setting key: {normalized}.{suffix}")


def list_setting_definitions(
    *,
    category: str = "",
    maturity: str = "",
) -> list[SettingDefinition]:
    normalized_category = str(category or "").strip().lower()
    normalized_maturity = str(maturity or "").strip().lower()
    categories = set(registry_summary()["categories"])
    maturities = set(registry_summary()["maturities"])
    if normalized_category and normalized_category not in categories:
        raise SettingRegistryError(
            f"Unknown settings category: {normalized_category}. Expected one of: {', '.join(sorted(categories))}."
        )
    if normalized_maturity and normalized_maturity not in maturities:
        raise SettingRegistryError(
            f"Unknown settings maturity: {normalized_maturity}. Expected one of: {', '.join(sorted(maturities))}."
        )
    return [
        definition
        for definition in SETTING_DEFINITIONS
        if (not normalized_category or definition.category == normalized_category)
        and (not normalized_maturity or definition.maturity == normalized_maturity)
    ]


def coerce_setting_value(key: Any, value: Any, *, for_readback: bool = False) -> Any:
    definition = resolve_setting_definition(key)
    if definition.key == 'context.card_projection':
        from aurora_card_projection import normalize_projection
        try:return normalize_projection(value)
        except ValueError as error:raise InvalidSettingValueError(str(error)) from error
    if definition.key == 'context.navigation':
        from aurora_navigation_context import normalize_navigation
        try:return normalize_navigation(value)
        except ValueError as error:raise InvalidSettingValueError(str(error)) from error
    if definition.key == 'context.model_limits':
        from aurora_context_accounting import normalize_limits
        try:return normalize_limits(value)
        except ValueError as error:raise InvalidSettingValueError(str(error)) from error
    if isinstance(value, str) and not for_readback:
        value = dict(definition.value_aliases).get(value.strip().lower(), value)
    if definition.value_type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"on", "true", "1", "yes"}:
                return True
            if normalized in {"off", "false", "0", "no"}:
                return False
        raise InvalidSettingValueError(f"{definition.key} requires a boolean value.")

    if definition.value_type == "enum":
        if not isinstance(value, str):
            raise InvalidSettingValueError(
                f"{definition.key} requires one of: {', '.join(definition.allowed_values)}."
            )
        normalized = value.strip().lower()
        accepted_values = definition.allowed_values + (
            definition.readback_only_values if for_readback else ()
        )
        if normalized not in accepted_values:
            raise InvalidSettingValueError(
                f"{definition.key} requires one of: {', '.join(definition.allowed_values)}."
            )
        return normalized

    if definition.value_type in {"float", "integer"}:
        if isinstance(value, bool):
            raise InvalidSettingValueError(f"{definition.key} requires a numeric value.")
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise InvalidSettingValueError(f"{definition.key} requires a numeric value.") from error
        if not math.isfinite(numeric):
            raise InvalidSettingValueError(f"{definition.key} requires a finite numeric value.")
        if definition.value_type == "integer" and not numeric.is_integer():
            raise InvalidSettingValueError(f"{definition.key} requires a whole number.")
        if definition.minimum is not None and numeric < definition.minimum:
            raise InvalidSettingValueError(
                f"{definition.key} must be at least {definition.minimum}."
            )
        if definition.maximum is not None and numeric > definition.maximum:
            raise InvalidSettingValueError(
                f"{definition.key} must be at most {definition.maximum}."
            )
        return int(numeric) if definition.value_type == "integer" else numeric

    if definition.value_type == "string":
        if not isinstance(value, str) or not value.strip():
            raise InvalidSettingValueError(f"{definition.key} requires a non-empty string.")
        return value.strip()

    raise InvalidSettingValueError(f"Unsupported value type for {definition.key}.")


def _read_state_path(state: Mapping[str, Any], path: tuple[str, ...]) -> tuple[bool, Any]:
    if not path:
        return False, None
    current: Any = state
    for segment in path:
        if not isinstance(current, Mapping) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


def _version_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    try:
        json.dumps(value, ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError):
        return {"repr": repr(value)}
    return value


def build_settings_version(state: Mapping[str, Any] | None) -> str:
    state_mapping = state if isinstance(state, Mapping) else {}
    rows: list[dict[str, Any]] = []
    for definition in SETTING_DEFINITIONS:
        found, value = _read_state_path(state_mapping, definition.state_path)
        if found:
            try:
                value = coerce_setting_value(definition.key, value, for_readback=True)
            except InvalidSettingValueError:
                value = {"invalid_runtime_value": _version_safe_value(value)}
        lock_found, lock_value = _read_state_path(
            state_mapping,
            ("locks", definition.lock_key) if definition.lock_key else (),
        )
        rows.append(
            {
                "key": definition.key,
                "value_found": found,
                "value": _version_safe_value(value) if found else None,
                "lock_key": definition.lock_key,
                "lock_found": lock_found,
                "locked": bool(lock_value) if lock_found else None,
            }
        )

    payload = {
        "schema_version": SETTINGS_VERSION_SCHEMA_VERSION,
        "settings": rows,
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"sv1:{hashlib.sha256(encoded).hexdigest()}"


def _resolve_compatibility_default(
    definition: SettingDefinition,
    state: Mapping[str, Any],
) -> tuple[Any, str, str]:
    found, value = _read_state_path(state, definition.compatibility_default_path)
    if found:
        return value, "resolved", ".".join(definition.compatibility_default_path)
    if definition.compatibility_default_path:
        if definition.compatibility_default is not None:
            return definition.compatibility_default, "fallback", "registry_fallback"
        return None, "unavailable", ".".join(definition.compatibility_default_path)
    return definition.compatibility_default, "literal", "registry_literal"


def describe_setting_definition(
    key: Any,
    *,
    state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    definition = resolve_setting_definition(key)
    payload = definition.to_dict()
    default_value, default_status, default_source = _resolve_compatibility_default(
        definition,
        state or {},
    )
    payload["compatibility_default"] = default_value
    payload["compatibility_default_status"] = default_status
    payload["compatibility_default_source"] = default_source
    payload["registry_schema_version"] = SETTINGS_REGISTRY_SCHEMA_VERSION
    return payload


def build_setting_readback(
    key: Any,
    state: Mapping[str, Any] | None,
    *,
    runtime_active: bool,
    state_age_seconds: float | None = None,
    state_timestamp: str = "",
    fresh_after_seconds: float = DEFAULT_STATE_FRESH_SECONDS,
) -> dict[str, Any]:
    definition = resolve_setting_definition(key)
    state_mapping = state if isinstance(state, Mapping) else {}
    found, observed_value = _read_state_path(state_mapping, definition.state_path)
    validation_error = ""
    if found:
        try:
            observed_value = coerce_setting_value(
                definition.key,
                observed_value,
                for_readback=True,
            )
        except InvalidSettingValueError as error:
            validation_error = str(error)

    if not found:
        value_status = "unavailable"
    elif validation_error:
        value_status = "invalid_runtime_value"
    elif not runtime_active:
        value_status = "last_observed"
    elif state_age_seconds is None or state_age_seconds > max(0.0, fresh_after_seconds):
        value_status = "stale"
    else:
        value_status = "effective"

    origin_found, origin_value = _read_state_path(state_mapping, definition.origin_state_path)
    lock_found, lock_value = _read_state_path(
        state_mapping,
        ("locks", definition.lock_key) if definition.lock_key else (),
    )
    default_value, default_status, default_source = _resolve_compatibility_default(
        definition,
        state_mapping,
    )
    return {
        "schema_version": SETTING_READBACK_SCHEMA_VERSION,
        "registry_schema_version": SETTINGS_REGISTRY_SCHEMA_VERSION,
        "key": definition.key,
        "title": definition.title,
        "category": definition.category,
        "value_type": definition.value_type,
        "value": observed_value if found else None,
        "value_status": value_status,
        "effective": value_status == "effective",
        "validation_error": validation_error,
        "source": {
            "kind": "runtime_state_export",
            "status": "available" if found else "unavailable",
            "path": ".".join(definition.state_path),
            "snapshot_timestamp": str(state_timestamp or state_mapping.get("timestamp") or ""),
            "age_seconds": state_age_seconds,
            "origin": origin_value if origin_found else "not_tracked",
            "origin_status": (
                "reported"
                if origin_found
                else "unavailable"
                if definition.origin_state_path
                else "not_tracked"
            ),
        },
        "scope": "runtime_session",
        "allowed_scopes": list(definition.allowed_scopes),
        "maturity": definition.maturity,
        "gui_tier": definition.gui_tier,
        "risk_class": definition.risk_class,
        "apply_timing": definition.apply_timing,
        "locked": bool(lock_value) if lock_found else False,
        "lock_key": definition.lock_key,
        "lock_status": (
            "reported"
            if lock_found
            else "unavailable"
            if definition.lock_key
            else "not_applicable"
        ),
        "compatibility_default": default_value,
        "compatibility_default_status": default_status,
        "compatibility_default_source": default_source,
        "write_enabled": SETTING_WRITES_ENABLED,
        "mutation_status": SETTING_MUTATION_STATUS,
    }


def build_settings_snapshot(
    state: Mapping[str, Any] | None,
    *,
    runtime_active: bool,
    state_age_seconds: float | None = None,
    state_timestamp: str = "",
    category: str = "",
    maturity: str = "",
) -> dict[str, Any]:
    state_mapping = state if isinstance(state, Mapping) else {}
    definitions = list_setting_definitions(category=category, maturity=maturity)
    rows = [
        build_setting_readback(
            definition.key,
            state_mapping,
            runtime_active=runtime_active,
            state_age_seconds=state_age_seconds,
            state_timestamp=state_timestamp,
        )
        for definition in definitions
    ]
    counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("value_status") or "unavailable")
        counts[status] = counts.get(status, 0) + 1
    return {
        "schema_version": SETTINGS_SNAPSHOT_SCHEMA_VERSION,
        "version_schema_version": SETTINGS_VERSION_SCHEMA_VERSION,
        "version": build_settings_version(state_mapping),
        "registry": registry_summary(),
        "runtime_active": bool(runtime_active),
        "state_timestamp": str(state_timestamp or ""),
        "state_age_seconds": state_age_seconds,
        "filters": {
            "category": str(category or "").strip().lower(),
            "maturity": str(maturity or "").strip().lower(),
        },
        "count": len(rows),
        "status_counts": counts,
        "settings": rows,
    }
