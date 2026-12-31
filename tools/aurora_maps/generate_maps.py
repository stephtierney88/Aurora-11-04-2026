from __future__ import annotations

import argparse
import ast
import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_PATH = ROOT / "aurora2.py"
UI_PATH = ROOT / "aurora2_control_panel.py"
CONTROL_PLANE_PATHS = (
    ROOT / "aurora_transcript_message_search.py",
    ROOT / "aurora_historical_search_commands.py",
    ROOT / "aurora_historical_search_views.py",
    ROOT / "aurora_historical_search_panel.py",
    ROOT / "aurora_readback_recovery.py", ROOT / "aurora_readback_store.py",
    ROOT / "aurora_readback_adoption.py",
    ROOT / "aurora_readback_operator.py",
    ROOT / "aurora_readback_panel.py",
    ROOT / "aurora_conversation_cards.py", ROOT / "aurora_conversation_card_panel.py",
    ROOT / "aurora_conversation_card_read.py",
    ROOT / "aurora_browser_fixture.py",
    ROOT / "aurora_worker_job.py",
    ROOT / "aurora_worker_scratch.py",
    ROOT / "aurora_worker_scratch_panel.py",
    ROOT / "aurora_environment_lab.py",
    ROOT / "aurora_environment_canvas.py",
    ROOT / "aurora_environment_events.py",
    ROOT / "aurora_environment_sessions.py",
    ROOT / "aurora_environment_worker.py",
    ROOT / "aurora_worker_admission.py",
    ROOT / "aurora_worker_admission_owner.py",
    ROOT / "aurora_agent_manifest.py",
    ROOT / "aurora_agent_routes.py",
    ROOT / "aurora_agent_context.py",
    ROOT / "aurora_model_job.py",
    ROOT / "aurora_model_job_review.py",
    ROOT / "aurora_model_job_panel.py",
    ROOT / "aurora_model_setup.py",
    ROOT / "aurora_model_setup_panel.py",
    ROOT / "aurora_model_binding_panel.py",
    ROOT / "aurora_read_model_job_panel.py",
    ROOT / "aurora_model_job_history.py",
    ROOT / "aurora_agent_storage.py",
    ROOT / "aurora_chat_catalog.py",
    ROOT / "aurora_chat_worker_material.py",
    ROOT / "aurora_chat_worker_records.py",
    ROOT / "aurora_chat_worker_runtime.py",
    ROOT / "aurora_chat_workers.py",
    ROOT / "aurora_chat_reviewer_handoff.py",
    ROOT / "aurora_chat_reviewer_handoff_panel.py",
    ROOT / "aurora_chat_recovery_overview.py",
    ROOT / "aurora_chat_recovery_panel.py",
    ROOT / "aurora_chat_recovery_target_panel.py",
    ROOT / "aurora_chat_reviewer_panel.py",
    ROOT / "aurora_chat_reviewer_material_panel.py",
    ROOT / "aurora_chat_settings.py",
    ROOT / "aurora_chat_inputs.py",
    ROOT / "aurora_chat_reader_policy.py",
    ROOT / "aurora_chat_workspace_edit_runtime.py",
    ROOT / "aurora_direct_write_guard.py",
    ROOT / "aurora_direct_edit_scope.py",
    ROOT / "aurora_chat_edit_application_history.py",
    ROOT / "aurora_chat_edit_applications.py",
    ROOT / "aurora_chat_edit_panel.py",
    ROOT / "aurora_chat_edit_selection_panel.py",
    ROOT / "aurora_chat_workspace_edit_policy.py",
    ROOT / "aurora_chat_workspace_edit.py",
    ROOT / "aurora_chat_workspace_policy.py",
    ROOT / "aurora_chat_workspace_results.py",
    ROOT / "aurora_chat_workspace_lifecycle.py",
    ROOT / "aurora_chat_workspace_runtime.py",
    ROOT / "aurora_codex_oauth.py",
    ROOT / "aurora_chat_reader.py",
    ROOT / "aurora_chat_reader_lifecycle.py",
    ROOT / "aurora_chat_reader_runtime.py",
    ROOT / "aurora_chat_history.py",
    ROOT / "aurora_chat_runtime.py",
    ROOT / "aurora_chat_operator.py",
    ROOT / "aurora_chat_console.py",
    ROOT / "aurora_chat_console_panel.py",
    ROOT / "aurora_chat_console_views.py",
    ROOT / "aurora_avatar_preview.py",
    ROOT / "aurora_buddy.py",
    ROOT / "aurora_buddy_audio.py",
    ROOT / "aurora_buddy_bubble.py",
    ROOT / "aurora_buddy_feed.py",
    ROOT / "aurora_buddy_direct.py",
    ROOT / "aurora_buddy_card.py",
    ROOT / "aurora_buddy_recording.py",
    ROOT / "aurora_buddy_targets.py",
    ROOT / "aurora_buddy_dom.py",
    ROOT / "aurora_buddy_dom_practice.py",
    ROOT / "aurora_buddy_guide.py",
    ROOT / "aurora_buddy_correction.py",
    ROOT / "aurora_buddy_correction_card.py",
    ROOT / "aurora_buddy_overlay_check.py",
    ROOT / "aurora_buddy_overlay_marker.py",
    ROOT / "aurora_buddy_overlay_scene.py",
    ROOT / "aurora_buddy_point_trial.py",
    ROOT / "aurora_buddy_focus.py",
    ROOT / "aurora_buddy_stage.py",
    ROOT / "aurora_buddy_lesson.py",
    ROOT / "aurora_buddy_lesson_controls.py",
    ROOT / "aurora_buddy_tour.py",
    ROOT / "aurora_buddy_tour_export.py",
    ROOT / "aurora_buddy_harbor.py",
    ROOT / "aurora_buddy_live_tour.py",
    ROOT / "aurora_buddy_show.py",
    ROOT / "aurora_buddy_desktop.py",
    ROOT / "aurora_buddy_pet.py",
    ROOT / "aurora_buddy_live_ink.py",
    ROOT / "aurora_buddy_window.py",
    ROOT / "aurora_buddy_window_win32.py",
    ROOT / "aurora_buddy_object.py",
    ROOT / "aurora_buddy_object_reader.py",
    ROOT / "aurora_buddy_object_practice.py",
    ROOT / "aurora_buddy_window_lesson.py",
    ROOT / "aurora_buddy_dial.py",
    ROOT / "aurora_buddy_properties.py",
    ROOT / "aurora_buddy_bindings.py",
    ROOT / "aurora_buddy_connection_panel.py",
    ROOT / "aurora_avatar_routes.py",
    ROOT / "aurora_avatar_dynamics.py",
    ROOT / "aurora_buddy_motion_panel.py",
    ROOT / "aurora_buddy_route_panel.py",
    ROOT / "aurora_buddy_route_grips.py",
    ROOT / "aurora_buddy_flow.py",
    ROOT / "aurora_buddy_flow_render.py",
    ROOT / "aurora_buddy_flow_panel.py",
    ROOT / "aurora_buddy_support.py",
    ROOT / "aurora_support_profiles.py",
    ROOT / "aurora_buddy_route_preview.py",
    ROOT / "aurora_buddy_gesture.py",
    ROOT / "aurora_buddy_gesture_panel.py",
    ROOT / "aurora_buddy_gears.py",
    ROOT / "aurora_buddy_gear_render.py",
    ROOT / "aurora_buddy_dial_panel.py",
    ROOT / "aurora_buddy_dial_render.py",
    ROOT / "aurora_buddy_projection.py",
    ROOT / "aurora_buddy_ink_layers.py",
    ROOT / "aurora_buddy_ink_guide.py",
    ROOT / "aurora_buddy_ink_entry.py",
    ROOT / "aurora_buddy_ink_edits.py",
    ROOT / "aurora_buddy_ink_links.py",
    ROOT / "aurora_buddy_ink_follow.py",
    ROOT / "aurora_buddy_ink_parts.py",
    ROOT / "aurora_buddy_ink_map.py",
    ROOT / "aurora_buddy_ink_panel.py",
    ROOT / "aurora_buddy_ink_render.py",
    ROOT / "aurora_buddy_ink_cues.py",
    ROOT / "aurora_buddy_scene_file.py",
    ROOT / "aurora_buddy_scene_snapshot.py",
    ROOT / "aurora_buddy_scene_player.py",
    ROOT / "aurora_buddy_scene_panel.py",
    ROOT / "aurora_buddy_ink_bar.py",
    ROOT / "aurora_buddy_alpha.py",
    ROOT / "aurora_buddy_turbine.py",
    ROOT / "aurora_buddy_solids.py",
    ROOT / "aurora_buddy_motion3d.py",
    ROOT / "aurora_buddy_water.py",
    ROOT / "aurora_buddy_vision.py",
    ROOT / "aurora_buddy_visual_scene.py",
    ROOT / "aurora_buddy_visual_practice.py",
    ROOT / "aurora_buddy_visual_panel.py",
    ROOT / "aurora_buddy_uia.py",
    ROOT / "aurora_buddy_uia_practice.py",
    ROOT / "aurora_buddy_uia_reader.py",
    ROOT / "aurora_buddy_win32.py",
    ROOT / "aurora_buddy_tracking.py",
    ROOT / "aurora_buddy_playback.py",
    ROOT / "aurora_buddy_link.py",
    ROOT / "aurora_buddy_panel.py",
    ROOT / "aurora_buddy_speech.py",
    ROOT / "aurora_little_buddy.py",
    ROOT / "aurora_avatar_state.py",
    ROOT / "aurora_avatar_gestures.py",
    ROOT / "aurora_avatar_effects.py",
    ROOT / "aurora_avatar_guidance.py",
    ROOT / "aurora_avatar_motion.py",
    ROOT / "aurora_avatar_cast.py",
    ROOT / "aurora_avatar_phantom.py",
    ROOT / "aurora_avatar_ink.py",
    ROOT / "aurora_avatar_raster.py",
    ROOT / "aurora_avatar_markup.py",
    ROOT / "aurora_avatar_markup_view.py",
    ROOT / "aurora_avatar_pixel_owl.py",
    ROOT / "aurora_avatar_markup_panel.py",
    ROOT / "aurora_avatar_canvas_panel.py",
    ROOT / "aurora_avatar_lab_controls.py",
    ROOT / "aurora_avatar_scene_panel.py",
    ROOT / "aurora_avatar_scene.py",
    ROOT / "aurora_chat_context.py",
    ROOT / "aurora_chat_context_projection.py",
    ROOT / "aurora_chat_context_preview.py",
    ROOT / "aurora_chat_context_sharing.py",
    ROOT / "aurora_chat_project_shelves.py",
    ROOT / "aurora_chat_project_references.py",
    ROOT / "aurora_chat_project_copy.py",
    ROOT / "aurora_chat_project_panel.py",
    ROOT / "aurora_chat_project_editor.py",
    ROOT / "aurora_chat_project_views.py",
    ROOT / "aurora_chat_context_sharing_panel.py",
    ROOT / "aurora_chat_context_preview_panel.py",
    ROOT / "aurora_support.py",
    ROOT / "aurora_support_panel.py",
    ROOT / "aurora_chat_responses.py",
    ROOT / "aurora_chat_workspace_panel.py",
    ROOT / "aurora_chat_composer_panel.py",
    ROOT / "aurora_chat_workspace_review_panel.py",
    ROOT / "aurora_chat_workspace_discovery.py",
    ROOT / "aurora_chat_workspace_browser_panel.py",
    ROOT / "aurora_chat_workspace_evidence_panel.py",
    ROOT / "aurora_chat_history_panel.py",
    ROOT / "aurora_chat_preferences_panel.py",
    ROOT / "aurora_chat_context_panel.py",
    ROOT / "aurora_agent_binding.py",
    ROOT / "aurora_agent_binding_review.py",
    ROOT / "aurora_agent_binding_panel.py",
    ROOT / "aurora_offline_jobs.py",
    ROOT / "aurora_direct_contract.py",
    ROOT / "aurora_direct_evidence.py",
    ROOT / "aurora_direct_files.py",
    ROOT / "aurora_direct_write.py",
    ROOT / "aurora_direct_process.py",
    ROOT / "aurora_direct_routes.py",
    ROOT / "aurora_direct_commands.py",
    ROOT / "aurora_direct_session.py",
    ROOT / "aurora_direct_runtime.py",
    ROOT / "aurora_direct_startup.py",
    ROOT / "aurora_direct_startup_panel.py",
    ROOT / "aurora_direct_panel.py",
    ROOT / "aurora_job_history.py",
    ROOT / "aurora_job_history_reader.py",
    ROOT / "aurora_job_history_panel.py",
    ROOT / "aurora_agent_manifest_files.py",
    ROOT / "aurora_agent_manifest_panel.py",
    ROOT / "aurora_environment_panel.py",
    ROOT / "aurora_horizon_publication.py",
    ROOT / "aurora_horizon_bundle.py",
    ROOT / "aurora_horizon_extension_commands.py",
    ROOT / "aurora_horizon_context.py",
    ROOT / "aurora_horizon_publication_commands.py",
    ROOT / "aurora_horizon_draft.py",
    ROOT / "aurora_horizon_draft_commands.py",
    ROOT / "aurora_horizon_draft_selection.py",
    ROOT / "aurora_horizon_draft_panel.py",
    ROOT / "aurora_horizon_preview_panel.py",
    ROOT / "aurora_selected_source_commands.py",
    ROOT / "aurora_selective_read_panel.py",
    ROOT / "aurora_selective_read.py",
    ROOT / "aurora_navigation_card.py",
    ROOT / "aurora_summary_cards.py",
    ROOT / "aurora_message_card_reads.py",
    ROOT / "aurora_message_card_search.py",
    ROOT / "aurora_card_projection.py",
    ROOT / "aurora_history_presets.py",
    ROOT / "aurora_card_evidence.py",
    ROOT / "aurora_message_card_publication.py",
    ROOT / "aurora_navigation_context.py",
    ROOT / "aurora_navigation_inclusion_panel.py",
    ROOT / "aurora_navigation_search.py",
    ROOT / "aurora_navigation_search_panel.py",
    ROOT / "aurora_navigation_card_panel.py",
    ROOT / "aurora_workspace_navigation.py", ROOT / "aurora_workspace_navigation_panel.py",
    ROOT / "aurora_transcript_navigation.py",
    ROOT / "aurora_transcript_navigation_store.py",
    ROOT / "aurora_transcript_navigation_panel.py",
    ROOT / "aurora_transcript_navigation_editor.py",
    ROOT / "aurora_transcript_storage.py",
    ROOT / "aurora_transcript_storage_inspection.py",
    ROOT / "aurora_transcript_storage_panel.py",
    ROOT / "aurora_capture_geometry.py", ROOT / "aurora_capture_provenance.py", ROOT / "aurora_observation_wait.py", ROOT / "aurora_capture_store.py",
    ROOT / "aurora_conversation_delivery.py", ROOT / "aurora_delivery_receipts.py", ROOT / "aurora_recovery_panel.py",
    ROOT / "aurora_execution_inspector.py", ROOT / "aurora_capture_artifacts.py", ROOT / "aurora_execution_evidence.py",
    ROOT / "aurora_execution_projection.py", ROOT / "aurora_execution_history.py", ROOT / "aurora_execution_history_job.py",
    ROOT / "aurora_execution_recording.py", ROOT / "aurora_recording_store.py", ROOT / "aurora_recording_gate.py", ROOT / "aurora_recording_retention.py", ROOT / "aurora_recording_service.py", ROOT / "aurora_recording_browser.py",
    ROOT / "aurora_agent_controls.py", ROOT / "aurora_dynamic_flow.py", ROOT / "aurora_summary_context.py", ROOT / "aurora_compaction_targets.py", ROOT / "aurora_summary_runtime.py", ROOT / "aurora_summary_panel.py", ROOT / "aurora_chatgpt_auth.py",
    ROOT / "aurora_chatgpt_transport.py", ROOT / "aurora_chatgpt_panel.py", ROOT / "aurora_subscription_worker.py",
    ROOT / "aurora_provider_failures.py", ROOT / "aurora_provider_recovery.py",
    ROOT / "aurora_conversation_navigator.py", ROOT / "aurora_workspace.py", ROOT / "aurora_portal_profiles.py", ROOT / "aurora_context_search.py",
    ROOT / "aurora_reference_graph.py", ROOT / "aurora_reference_panel.py",
    ROOT / "aurora_context_accounting.py", ROOT / "aurora_context_selection.py", ROOT / "aurora_init_lineage.py", ROOT / "aurora_context_coordination.py", ROOT / "aurora_transcript_store.py", ROOT / "aurora_transcript_runtime.py", ROOT / "aurora_transcript_archive.py", ROOT / "aurora_transcript_explorer.py", ROOT / "aurora_transcript_references.py", ROOT / "aurora_attachment_views.py", ROOT / "aurora_attachment_panel.py", ROOT / "aurora_archive_adoption.py", ROOT / "aurora_archive_adoption_panel.py", ROOT / "aurora_transcript_reference_panel.py", ROOT / "aurora_transcript_metadata.py", ROOT / "aurora_transcript_metadata_panel.py", ROOT / "aurora_transcript_panel.py", ROOT / "aurora_transcript_projection.py", ROOT / "aurora_transcript_detail.py", ROOT / "aurora_message_policy.py", ROOT / "aurora_transcript_catalog.py",
    ROOT / "aurora_gameplay_scene.py", ROOT / "aurora_goal_store.py", ROOT / "aurora_horizon_identity.py", ROOT / "aurora_horizon_provenance.py", ROOT / "aurora_horizon_preview.py", ROOT / "aurora_input_recovery.py", ROOT / "aurora_recovery_reconciliation.py",
    ROOT / "aurora_command_catalog.py",
    ROOT / "aurora_validation_console.py",
    ROOT / "aurora_validation_worker.py",
    ROOT / "aurora_command_contracts.py",
    ROOT / "aurora_default_profiles.py",
    ROOT / "aurora_pending_commands.py",
    ROOT / "aurora_history_controls.py",
    ROOT / "aurora_image_history_controls.py",
    ROOT / "aurora_retention_controls.py",
    ROOT / "aurora_context_mark_controls.py",
    ROOT / "aurora_message_routes.py",
    ROOT / "aurora_message_route_panel.py",
    ROOT / "aurora_episodic_retrieval.py",
    ROOT / "aurora_search_query.py", ROOT / "aurora_retrieval_results.py", ROOT / "aurora_retrieval_commands.py", ROOT / "aurora_conversation.py", ROOT / "aurora_switchboard.py",
    ROOT / "aurora_panel_layout.py",
    ROOT / "obs_readonly_mcp_server.py",
    ROOT / "obs_readonly_client.py",
    ROOT / "aurora_runtime_work.py", ROOT / "aurora_input_ownership.py", ROOT / "aurora_task_continuation.py", ROOT / "aurora_task_objective.py",
    ROOT / "aurora_responses_reasoning.py",
    ROOT / "aurora_control_plane.py",
    ROOT / "aurora_command_protocol.py",
    ROOT / "aurora_preflight.py",
    ROOT / "aurora_settings_registry.py",
    ROOT / "aurora_settings_transactions.py",
    ROOT / "aurora_cli.py",
    ROOT / "aurora_mcp_server.py",
    ROOT / "blender_readonly_mcp_server.py",
    ROOT / "blender_scene_inventory.py",
    ROOT / "fl_studio_readonly_mcp_server.py",
    ROOT / "fl_studio_device_script.py",
)
RUNTIME_REF_DIR = ROOT / "aurora_reference_maps" / "runtime"
UI_REF_DIR = ROOT / "aurora_reference_maps" / "ui"

RUNTIME_OUTPUTS = (
    RUNTIME_REF_DIR / "runtime-symbol-index.tsv",
    RUNTIME_REF_DIR / "runtime-generated-map.md",
    RUNTIME_REF_DIR / "runtime-generated-call-tree.md",
    RUNTIME_REF_DIR / "runtime-function-skeleton.jsonl",
)
UI_OUTPUTS = (
    UI_REF_DIR / "ui-symbol-index.tsv",
    UI_REF_DIR / "ui-generated-map.md",
    UI_REF_DIR / "ui-generated-call-tree.md",
    UI_REF_DIR / "ui-function-skeleton.jsonl",
)
CONTROL_PLANE_SKELETON_OUTPUT = RUNTIME_REF_DIR / "control-plane-function-skeleton.jsonl"


def configure(root: Path, output_root: Path) -> None:
    """Bind a checkout and staging directory without requiring installed skills."""
    global ROOT, RUNTIME_PATH, UI_PATH, CONTROL_PLANE_PATHS
    global RUNTIME_REF_DIR, UI_REF_DIR, RUNTIME_OUTPUTS, UI_OUTPUTS, CONTROL_PLANE_SKELETON_OUTPUT
    filenames = [path.relative_to(ROOT) for path in CONTROL_PLANE_PATHS]
    ROOT = Path(root).resolve()
    RUNTIME_PATH, UI_PATH = ROOT / "aurora2.py", ROOT / "aurora2_control_panel.py"
    CONTROL_PLANE_PATHS = tuple(ROOT / name for name in filenames)
    RUNTIME_REF_DIR, UI_REF_DIR = Path(output_root) / "runtime", Path(output_root) / "ui"
    RUNTIME_OUTPUTS = tuple(RUNTIME_REF_DIR / path.name for path in RUNTIME_OUTPUTS)
    UI_OUTPUTS = tuple(UI_REF_DIR / path.name for path in UI_OUTPUTS)
    CONTROL_PLANE_SKELETON_OUTPUT = RUNTIME_REF_DIR / "control-plane-function-skeleton.jsonl"

RUNTIME_ROOTS = (
    "execute_command_entry",
    "cancel_active_work_command",
    "persist_runtime_capture",
    "drain_runtime_command_results",
    "drain_runtime_processed_capture",
    "service_runtime_control_during_model_wait",
    "post_openai_model_request",
    "main",
    "handle_commands",
    "poll_external_inbox_messages",
    "poll_external_reply_bridges",
    "write_control_panel_state_snapshot",
    "monitor_and_restart_processes",
    "handle_queued_input",
    "maybe_run_smoke_test_step",
    "shutdown_runtime_command",
)
UI_ROOTS = (
    "_build_ui",
    "_build_settings_card",
    "_build_pending_tab",
    "_build_screenshots_tab",
    "_build_image_memory_tab",
    "refresh_now",
    "refresh_loop",
    "send_raw",
)


@dataclass
class Symbol:
    kind: str
    simple_name: str
    qualname: str
    line: int
    end_line: int
    container: str
    domain: str
    doc: str
    calls: list[str]
    args: list[dict[str, str]]
    return_annotation: str
    return_style: str
    yields_value: bool
    side_effect_hints: list[str]
    commands: list[str] = field(default_factory=list)
    shadowed_names: set[str] = field(default_factory=set)
    signature_truncated: bool = False


def first_doc_line(node: ast.AST) -> str:
    value = ast.get_docstring(node) or ""
    return value.splitlines()[0].strip() if value else ""


def scoped_nodes(node: ast.AST) -> Iterable[ast.AST]:
    """Walk this callable's body, excluding nested callable/class bodies and defaults."""
    pending=list(reversed(getattr(node,'body',[])))
    while pending:
        child=pending.pop()
        if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):
            continue
        yield child
        pending.extend(reversed(list(ast.iter_child_nodes(child))))


def iter_calls(node: ast.AST, *, nodes=None) -> Iterable[str]:
    for child in scoped_nodes(node) if nodes is None else nodes:
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name):
                yield func.id
            elif isinstance(func, ast.Attribute):
                yield ast.unparse(func)


def safe_unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        text = ast.unparse(node)
    except Exception:
        return ""
    text = " ".join(text.strip().split())
    if len(text) > 120:
        return text[:117] + "..."
    return text


def build_arg_rows(node: ast.AST) -> list[dict[str, str]]:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return []
    rows: list[dict[str, str]] = []
    args = node.args
    positional = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    posonly_count = len(args.posonlyargs)
    for index, (arg, default) in enumerate(zip(positional, defaults)):
        kind = "posonly" if index < posonly_count else "arg"
        rows.append(
            {
                "name": arg.arg,
                "kind": kind,
                "annotation": safe_unparse(arg.annotation),
                "default": safe_unparse(default),
            }
        )
    if args.vararg:
        rows.append(
            {
                "name": args.vararg.arg,
                "kind": "vararg",
                "annotation": safe_unparse(args.vararg.annotation),
                "default": "",
            }
        )
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        rows.append(
            {
                "name": arg.arg,
                "kind": "kwonly",
                "annotation": safe_unparse(arg.annotation),
                "default": safe_unparse(default),
            }
        )
    if args.kwarg:
        rows.append(
            {
                "name": args.kwarg.arg,
                "kind": "kwarg",
                "annotation": safe_unparse(args.kwarg.annotation),
                "default": "",
            }
        )
    return rows


def format_args_for_index(args: list[dict[str, str]]) -> str:
    parts: list[str] = []
    star=False
    for index,arg in enumerate(args):
        if arg['kind']=='kwonly' and not star:parts.append('*');star=True
        name = arg["name"]
        prefix = "*" if arg["kind"] == "vararg" else "**" if arg["kind"] == "kwarg" else ""
        annotation = f":{arg['annotation']}" if arg.get("annotation") else ""
        default = f"={arg['default']}" if arg.get("default") else ""
        parts.append(f"{prefix}{name}{annotation}{default}")
        if arg['kind']=='vararg':star=True
        if arg['kind']=='posonly' and (index+1==len(args) or args[index+1]['kind']!='posonly'):parts.append('/')
    return "(" + ", ".join(parts) + ")"


def signature_truncated(node):
    if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):return False
    args=node.args
    values=[node.returns,*args.defaults,*args.kw_defaults,
            *(a.annotation for a in [*args.posonlyargs,*args.args,*args.kwonlyargs,args.vararg,args.kwarg] if a)]
    return any(value is not None and len(' '.join(ast.unparse(value).strip().split()))>120 for value in values)


def infer_return_style(node: ast.AST, *, nodes=None) -> tuple[str, bool]:
    if isinstance(node, ast.ClassDef):
        return "class", False
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return "unknown", False
    own_nodes = list(scoped_nodes(node)) if nodes is None else nodes
    returns = [child for child in own_nodes if isinstance(child, ast.Return)]
    value_returns = [
        child for child in returns
        if child.value is not None
        and not (isinstance(child.value, ast.Constant) and child.value.value is None)
    ]
    yields_value = any(isinstance(child, (ast.Yield, ast.YieldFrom)) for child in own_nodes)
    if yields_value:
        return "yields", True
    if node.returns is not None:
        return "annotated", False
    if value_returns and len(value_returns) == len(returns):
        return "value", False
    if value_returns:
        return "mixed", False
    if returns:
        return "none", False
    return "implicit", False


def infer_side_effect_hints(name: str, calls: list[str], domain: str) -> list[str]:
    haystack = " ".join([name, domain, *calls]).lower()
    hints: list[str] = []
    checks = (
        ("state_export", ("control_panel_state", "state_snapshot", "export", "snapshot")),
        ("file_io", ("open", "read_text", "write_text", "jsonl", "path", "file")),
        ("log_write", ("log", "write_command_execution_log", "append", "jsonl")),
        ("external_bridge", ("external", "inbox", "bridge", "reply")),
        ("command_queue", ("command", "pending", "queue", "dispatch", "approve")),
        ("model_api", ("openai", "chat", "completion", "responses", "model")),
        ("auth_oauth", ("auth", "oauth", "token", "login")),
        ("process_lifecycle", ("process", "thread", "worker", "shutdown", "terminate", "restart")),
        ("ui_update", ("tk", "widget", "tab", "canvas", "label", "tree", "refresh")),
        ("gameplay_input", ("game", "gb", "pyag", "keyboard", "mouse", "input", "emulator")),
    )
    for label, tokens in checks:
        if label == "gameplay_input" and any(token in name.lower() for token in ("input_recovery", "recoverable_input", "guard_input_delivery")):
            continue  # Inbox payload recovery is not keyboard/mouse execution.
        if any(token in haystack for token in tokens):
            hints.append(label)
    return hints or ["pure_or_unknown"]


def classify_runtime(name: str) -> str:
    upper = name.upper()
    if any(token in upper for token in ("CONTROL_PANEL", "STATE_SNAPSHOT")):
        return "UI Export Boundary"
    if any(token in upper for token in ("EXTERNAL", "INBOX", "REPLY_BRIDGE", "OPERATOR", "OAUTH", "INPUT_RECOVERY", "RECOVERABLE_INPUT", "GUARD_INPUT_DELIVERY")):
        return "External Operator Bridge"
    if any(token in upper for token in ("SCREENSHOT", "VISION", "GAME", "GB", "IMAGE", "SCENE", "EMULATOR", "DRAWING", "INPUT")):
        return "Screenshot / Vision / Gameplay"
    if any(token in upper for token in ("COMMAND", "PENDING", "QUEUE", "APPROVE", "CLEAR_", "DISPATCH", "HELP")):
        return "Command Intake / Dispatch"
    if any(token in upper for token in ("STATE", "MEMORY", "GOAL", "JOURNAL", "HANDOFF", "ROUTE", "SNAPSHOT", "CONTEXT")):
        return "State / Memory"
    if any(token in upper for token in ("PROCESS", "THREAD", "MONITOR", "RESTART", "SHUTDOWN", "TERMINATE", "CLEANUP", "MAIN")):
        return "Worker Lifecycle / Shutdown"
    if any(token in upper for token in ("CLI", "AUTH", "LIVE", "MODE", "INIT", "INITIALIZE", "STARTUP", "LAUNCH", "OVERLAY")):
        return "Startup / Config / Modes"
    return "Other"


def classify_ui(name: str) -> str:
    lower = name.lower()
    if "screenshot" in lower:
        return "Screenshot Viewer"
    if "image_memory" in lower or ("image" in lower and "memory" in lower):
        return "Image Memory Viewer"
    if "pending" in lower:
        return "Pending Queue UI"
    if lower.startswith("_build_") or "tab" in lower or "card" in lower:
        return "Layout / Tabs"
    if "refresh" in lower or "state" in lower:
        return "Refresh / State Load"
    if any(token in lower for token in ("send_raw", "apply_", "approve_", "clear_", "queue_", "reload", "login", "oauth")):
        return "Command Sink / Actions"
    if any(token in lower for token in ("dialog", "help", "popout", "viewer")):
        return "Dialogs / Popouts"
    return "Other"


def collect_symbols(path: Path, classifier, *, tree=None) -> list[Symbol]:
    if tree is None:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    symbols: list[Symbol] = []

    def add_symbol(node: ast.AST, kind: str, container: str = "") -> str:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        simple_name = node.name
        qualname = f"{container}.{simple_name}" if container else simple_name
        # Reuse a single bounded body walk for calls, returns and local names.
        # No parse tree or symbol state survives the source file.
        body = [] if isinstance(node, ast.ClassDef) else list(scoped_nodes(node))
        if isinstance(node, ast.ClassDef):
            calls = []
            args = []
            return_annotation = ""
            return_style = "class"
            yields_value = False
        else:
            calls = sorted(set(iter_calls(node, nodes=body)))
            args = build_arg_rows(node)
            return_annotation = safe_unparse(getattr(node, "returns", None))
            return_style, yields_value = infer_return_style(node, nodes=body)
        domain = classifier(simple_name)
        symbols.append(
            Symbol(
                kind=kind,
                simple_name=simple_name,
                qualname=qualname,
                line=node.lineno,
                end_line=getattr(node, "end_lineno", node.lineno),
                container=container,
                domain=domain,
                doc=first_doc_line(node),
                calls=calls,
                args=args,
                return_annotation=return_annotation,
                return_style=return_style,
                yields_value=yields_value,
                side_effect_hints=infer_side_effect_hints(simple_name, calls, domain),
                signature_truncated=signature_truncated(node),
                shadowed_names=({a['name'] for a in args} | {
                    child.id for child in body
                    if isinstance(child,ast.Name) and isinstance(child.ctx,ast.Store)
                } | {a.asname or a.name.split('.')[0] for child in body
                     if isinstance(child,(ast.Import,ast.ImportFrom)) for a in child.names}) if args or not isinstance(node,ast.ClassDef) else set(),
            )
        )
        return qualname

    def visit(node,container='',owner='module'):
        if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
            is_class=isinstance(node,ast.ClassDef)
            qualname=add_symbol(node,'class' if is_class else 'method' if owner=='class' else 'function',container)
            for child in node.body:visit(child,qualname if is_class else qualname+'.<locals>','class' if is_class else 'function')
        else:
            # Named definitions are statements. Calls, literals and expressions are
            # already handled by scoped_nodes and cannot contain a def or class.
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                    visit(child,container,owner)
    visit(tree)

    return symbols


def parse_command_dispatch(path: Path, *, tree=None) -> dict[str, str]:
    from aurora_command_catalog import parse_dispatch
    if tree is None:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    dispatch = parse_dispatch(tree, "command_dispatch")
    dispatch.update({"pyag:" + name: handler for name, handler in parse_dispatch(tree, "pyautogui_dispatch").items()})
    return dispatch


def attach_runtime_command_bindings(symbols: list[Symbol], *, tree=None) -> None:
    commands_by_handler: dict[str, list[str]] = defaultdict(list)
    for command_name, handler_name in parse_command_dispatch(RUNTIME_PATH, tree=tree).items():
        commands_by_handler[handler_name].append(command_name)
    for symbol in symbols:
        symbol.commands = sorted(commands_by_handler.get(symbol.simple_name, []))


def outputs_are_fresh(sources: tuple[Path, ...], outputs: tuple[Path, ...]) -> bool:
    if not all(path.exists() for path in outputs):
        return False
    newest_source = max(path.stat().st_mtime for path in sources)
    return all(path.stat().st_mtime >= newest_source for path in outputs)


def write_index(path: Path, symbols: list[Symbol]) -> None:
    lines = [
        "kind\tsimple_name\tqualname\tline\tend_line\tcontainer\tdomain\targs\treturns\tcommands\teffects\tdoc"
    ]
    for symbol in symbols:
        returns = symbol.return_annotation or symbol.return_style
        row = [
            symbol.kind,
            symbol.simple_name,
            symbol.qualname,
            str(symbol.line),
            str(symbol.end_line),
            symbol.container,
            symbol.domain,
            format_args_for_index(symbol.args),
            returns,
            ",".join(symbol.commands) or "-",
            ",".join(symbol.side_effect_hints) or "-",
            symbol.doc.replace("\t", " ") or "-",
        ]
        lines.append("\t".join(row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_function_skeleton_records(source_path: Path, symbols: list[Symbol]) -> list[str]:
    resolver = call_resolver(symbols)
    records: list[str] = []
    for symbol in sorted(symbols, key=lambda item: (item.line, item.qualname.lower())):
        resolved_calls,unresolved_calls=resolver(symbol)
        record = {
            "file": source_path.relative_to(ROOT).as_posix(),
            "kind": symbol.kind,
            "name": symbol.simple_name,
            "qualname": symbol.qualname,
            "line": symbol.line,
            "end_line": symbol.end_line,
            "container": symbol.container,
            "domain": symbol.domain,
            "args": symbol.args,
            "returns": {
                "annotation": symbol.return_annotation,
                "style": symbol.return_style,
                "yields": symbol.yields_value,
            },
            "commands": symbol.commands,
            "internal_calls": sorted(set(resolved_calls)),
            "internal_call_count": len(set(resolved_calls)),
            "unresolved_calls": unresolved_calls,
            "call_scope": "lexical hints; receiver-preserving; nested bodies excluded; no dynamic/cross-module resolution",
            "signature_fragments_truncated": symbol.signature_truncated,
            "side_effect_hints": symbol.side_effect_hints,
            "doc": symbol.doc,
            "analysis": "static_ast_heuristic",
        }
        records.append(json.dumps(record, ensure_ascii=True, sort_keys=True))
    return records


def write_function_skeleton(path: Path, source_path: Path, symbols: list[Symbol]) -> None:
    records = build_function_skeleton_records(source_path, symbols)
    path.write_text("\n".join(records) + "\n", encoding="utf-8")


def write_combined_function_skeleton(path: Path, source_paths: tuple[Path, ...]) -> None:
    records: list[str] = []
    for source_path in source_paths:
        symbols = collect_symbols(source_path, classify_runtime)
        records.extend(build_function_skeleton_records(source_path, symbols))
    path.write_text("\n".join(records) + "\n", encoding="utf-8")


def write_grouped_map(path: Path, title: str, symbols: list[Symbol]) -> None:
    groups: dict[str, list[Symbol]] = defaultdict(list)
    for symbol in symbols:
        groups[symbol.domain].append(symbol)
    lines = [f"# {title}", ""]
    for domain, items in sorted(groups.items(), key=lambda item: item[0].lower()):
        lines.append(f"## {domain}")
        lines.append("")
        for symbol in sorted(items, key=lambda item: (item.line, item.qualname.lower())):
            summary = symbol.doc or "No docstring summary."
            container = f" ({symbol.container})" if symbol.container else ""
            lines.append(
                f"- `{symbol.qualname}` [{symbol.kind}{container}] `L{symbol.line}`: {summary}"
            )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def resolve_name_map(symbols: list[Symbol]) -> dict[str, str]:
    grouped: dict[str, set[str]] = defaultdict(set)
    for symbol in symbols:
        grouped[symbol.simple_name].add(symbol.qualname)
    resolved: dict[str, str] = {}
    for simple_name, qualnames in grouped.items():
        if len(qualnames) == 1:
            resolved[simple_name] = next(iter(qualnames))
    return resolved


def call_resolver(symbols: list[Symbol]):
    """Conservative lexical lookup; an arbitrary receiver is never a local method."""
    grouped=defaultdict(list)
    for symbol in symbols:grouped[symbol.qualname].append(symbol)
    by_name={name:rows[0] for name,rows in grouped.items() if len(rows)==1}
    def resolve(symbol):
        found=[];unknown=[]
        for call in symbol.calls:
            target=None
            if call.startswith(('self.','cls.')) and call.count('.')==1:
                method=by_name.get(symbol.qualname.split('.<locals>')[0])
                if method and method.kind=='method':target=by_name.get(method.container+'.'+call.split('.')[1])
            elif call.isidentifier():
                current=symbol
                while current:
                    if call in current.shadowed_names:break
                    target=by_name.get(current.qualname+'.<locals>.'+call)
                    if target:break
                    if '.<locals>' in current.container:current=by_name.get(current.container.rsplit('.<locals>',1)[0])
                    else:
                        target=by_name.get(call);break
            if target:found.append(target.qualname)
            else:unknown.append(call)
        return sorted(set(found)),sorted(set(unknown))
    return resolve


def call_tree_lines(
    symbols: list[Symbol],
    roots: tuple[str, ...],
    title: str,
    depth_limit: int = 2,
) -> str:
    by_qualname = {symbol.qualname: symbol for symbol in symbols}
    simple_name_map = resolve_name_map(symbols)
    resolver = call_resolver(symbols)

    def format_children(symbol: Symbol, depth: int, seen: set[str]) -> list[str]:
        if depth >= depth_limit:
            return []
        lines: list[str] = []
        for target in resolver(symbol)[0]:
            if not target or target in seen:
                continue
            target_symbol = by_qualname[target]
            lines.append(f"{'  ' * (depth + 1)}- `{target_symbol.qualname}` `L{target_symbol.line}`")
            lines.extend(format_children(target_symbol, depth + 1, seen | {target}))
        return lines

    lines = [f"# {title}", ""]
    for root in roots:
        target = simple_name_map.get(root)
        if not target:
            continue
        symbol = by_qualname[target]
        lines.append(f"## `{symbol.qualname}` `L{symbol.line}`")
        lines.append("")
        lines.append(f"- Domain: {symbol.domain}")
        lines.append(f"- Summary: {symbol.doc or 'No docstring summary.'}")
        lines.append("- Internal calls:")
        children = format_children(symbol, 0, {target})
        if children:
            lines.extend(children)
        else:
            lines.append("  - none resolved from static analysis")
        lines.append("")
    return "\n".join(lines) + "\n"


def generate_maps(*, runtime_tree=None) -> None:
    RUNTIME_REF_DIR.mkdir(parents=True, exist_ok=True)
    UI_REF_DIR.mkdir(parents=True, exist_ok=True)

    if runtime_tree is None:
        runtime_tree = ast.parse(RUNTIME_PATH.read_text(encoding="utf-8-sig"))
    runtime_symbols = collect_symbols(RUNTIME_PATH, classify_runtime, tree=runtime_tree)
    ui_symbols = collect_symbols(UI_PATH, classify_ui)
    attach_runtime_command_bindings(runtime_symbols, tree=runtime_tree)

    write_index(RUNTIME_OUTPUTS[0], runtime_symbols)
    write_grouped_map(RUNTIME_OUTPUTS[1], "Aurora 2 Runtime Generated Map", runtime_symbols)
    RUNTIME_OUTPUTS[2].write_text(
        call_tree_lines(runtime_symbols, RUNTIME_ROOTS, "Aurora 2 Runtime Generated Call Tree"),
        encoding="utf-8",
    )
    write_function_skeleton(RUNTIME_OUTPUTS[3], RUNTIME_PATH, runtime_symbols)

    write_index(UI_OUTPUTS[0], ui_symbols)
    write_grouped_map(UI_OUTPUTS[1], "Aurora 2 UI Generated Map", ui_symbols)
    UI_OUTPUTS[2].write_text(
        call_tree_lines(ui_symbols, UI_ROOTS, "Aurora 2 UI Generated Call Tree"),
        encoding="utf-8",
    )
    write_function_skeleton(UI_OUTPUTS[3], UI_PATH, ui_symbols)
    write_combined_function_skeleton(CONTROL_PLANE_SKELETON_OUTPUT, CONTROL_PLANE_PATHS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Aurora 2 runtime and UI map references.")
    parser.add_argument(
        "--if-needed",
        action="store_true",
        help="Skip generation when the map outputs are newer than aurora2.py and aurora2_control_panel.py.",
    )
    args = parser.parse_args()

    sources = (RUNTIME_PATH, UI_PATH, *CONTROL_PLANE_PATHS)
    outputs = RUNTIME_OUTPUTS + UI_OUTPUTS + (CONTROL_PLANE_SKELETON_OUTPUT,)
    if args.if_needed and outputs_are_fresh(sources, outputs):
        print("Aurora map references are already up to date.")
        return

    generate_maps()
    print("Generated Aurora 2 runtime and UI map references.")


if __name__ == "__main__":
    # Direct callers use the same staged/checkable entry point as the wrapper.
    import sys
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.generate_aurora_references import main as generate_references_main
    raise SystemExit(generate_references_main())
