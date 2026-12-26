# Aurora 2 UI Generated Call Tree

## `AuroraControlPanel._build_ui` `L2528`

- Domain: Layout / Tabs
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._apply_header_layout` `L2505`
  - `AuroraControlPanel._apply_settings_mode` `L2810`
    - `AuroraControlPanel._schedule_sash_clamp` `L2836`
  - `AuroraControlPanel._build_agents_tab` `L4821`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_chat_tab` `L4472`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_command_drip_tab` `L4452`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_command_tab` `L4722`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_context_files_tab` `L5133`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_conversation_tab` `L4484`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_dashboard_tab` `L3824`
    - `AuroraControlPanel._build_dashboard_tab.<locals>.add_summary` `L3858`
    - `AuroraControlPanel._dashboard_detail_widget` `L3957`
    - `AuroraControlPanel._new_work_page` `L2650`
    - `AuroraControlPanel._write_text` `L14637`
  - `AuroraControlPanel._build_episodic_tab` `L4057`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._build_episodic_search_filters` `L6586`
    - `AuroraControlPanel._build_episodic_stacked_tab` `L4178`
    - `AuroraControlPanel._build_episodic_tab.<locals>.evidence` `L4111`
    - `AuroraControlPanel._build_episodic_tab.<locals>.field` `L4073`
    - `AuroraControlPanel._build_episodic_tab.<locals>.label` `L4067`
    - `AuroraControlPanel._build_episodic_visual_search` `L6635`
  - `AuroraControlPanel._build_feedback_card` `L3766`
  - `AuroraControlPanel._build_help_tab` `L5336`
    - `AuroraControlPanel._new_work_page` `L2650`
    - `AuroraControlPanel._write_text` `L14637`
  - `AuroraControlPanel._build_history_context_tab` `L4952`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_image_context_index_tab` `L5028`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_image_memory_tab` `L5298`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_live_harness_tab` `L5057`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_memory_tab` `L4042`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_overview_tab` `L3787`
    - `AuroraControlPanel._build_overview_tab.<locals>.add_summary_card` `L3795`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_pending_tab` `L4381`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_portal_intake_tab` `L4981`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_prompt_ledger_tab` `L4734`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_quick_controls` `L2707`
    - `AuroraControlPanel._build_quick_controls.<locals>.add_quick_group` `L2713`
    - `AuroraControlPanel._draw_chat_head_toggle_button` `L6032`
    - `AuroraControlPanel._new_settings_section` `L2657`
  - `AuroraControlPanel._build_raw_tab` `L5347`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_responses_shadow_tab` `L5091`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_runtime_status_strip` `L2448`
    - `AuroraControlPanel._load_runtime_orb_assets` `L2337`
    - `AuroraControlPanel._register_widget_locks` `L2282`
  - `AuroraControlPanel._build_screenshots_tab` `L5259`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_settings_card` `L2887`
    - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_combo` `L3477`
    - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_entry` `L3481`
    - `AuroraControlPanel._build_settings_card.<locals>.add_section` `L2911`
    - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widget` `L3060`
    - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widgets` `L3063`
  - `AuroraControlPanel._build_settings_safety_tab` `L5154`
    - `AuroraControlPanel._add_workflow_status_strip` `L4027`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_sidebar_runtime_details` `L2690`
    - `AuroraControlPanel._new_settings_section` `L2657`
  - `AuroraControlPanel._build_switchboard_tab` `L4717`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._build_visual_context_tab` `L5007`
    - `AuroraControlPanel._new_work_page` `L2650`
  - `AuroraControlPanel._protect_unfocused_combobox_wheel` `L2800`
  - `AuroraControlPanel.show_tab` `L14662`
    - `AuroraControlPanel._apply_settings_mode` `L2810`
    - `AuroraControlPanel._sync_focus_nav_state` `L14679`

## `AuroraControlPanel._build_settings_card` `L2887`

- Domain: Layout / Tabs
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_combo` `L3477`
  - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_entry` `L3481`
  - `AuroraControlPanel._build_settings_card.<locals>.add_section` `L2911`
    - `AuroraControlPanel._new_settings_section` `L2657`
  - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widget` `L3060`
    - `AuroraControlPanel._register_widget_locks` `L2282`
  - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widgets` `L3063`
    - `AuroraControlPanel._register_widget_locks` `L2282`

## `AuroraControlPanel._build_pending_tab` `L4381`

- Domain: Pending Queue UI
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._add_workflow_status_strip` `L4027`
  - `AuroraControlPanel._new_work_page` `L2650`

## `AuroraControlPanel._build_screenshots_tab` `L5259`

- Domain: Screenshot Viewer
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._add_workflow_status_strip` `L4027`
  - `AuroraControlPanel._new_work_page` `L2650`

## `AuroraControlPanel._build_image_memory_tab` `L5298`

- Domain: Image Memory Viewer
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._add_workflow_status_strip` `L4027`
  - `AuroraControlPanel._new_work_page` `L2650`

## `AuroraControlPanel.refresh_now` `L8002`

- Domain: Refresh / State Load
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._drain_settings_transaction_results` `L5829`
    - `AuroraControlPanel._handle_settings_transaction_result` `L5837`
  - `AuroraControlPanel._get_active_tab_name` `L14753`
  - `AuroraControlPanel.render_logs` `L9454`
    - `AuroraControlPanel._get_active_tab_name` `L14753`
    - `AuroraControlPanel._render_log_widget` `L9463`
    - `AuroraControlPanel.render_conversation` `L4675`
  - `AuroraControlPanel.render_state` `L8869`
    - `AuroraControlPanel._get_active_tab_name` `L14753`
    - `AuroraControlPanel._is_dashboard_popout_open` `L5356`
    - `AuroraControlPanel._is_image_memory_popout_open` `L9541`
    - `AuroraControlPanel._is_screenshot_popout_open` `L9535`
    - `AuroraControlPanel._refresh_runtime_status_strip` `L7919`
    - `AuroraControlPanel._set_runtime_banner_text` `L7024`
    - `AuroraControlPanel._sync_setting_var` `L8054`
    - `AuroraControlPanel._update_settings_transaction_surface` `L5684`
    - `AuroraControlPanel._write_text` `L14637`
    - `AuroraControlPanel.apply_runtime_locks` `L7558`
    - `AuroraControlPanel.build_advanced_context_status` `L10082`
    - `AuroraControlPanel.build_agent_registry_text` `L11589`
    - `AuroraControlPanel.build_command_drip_text` `L14561`
    - `AuroraControlPanel.build_context_files_text` `L13885`
    - `AuroraControlPanel.build_history_context_text` `L12667`
    - `AuroraControlPanel.build_image_context_index_text` `L13261`
    - `AuroraControlPanel.build_live_harness_text` `L13412`
    - `AuroraControlPanel.build_model_cost_status` `L10037`
    - `AuroraControlPanel.build_model_status_text` `L10889`
    - `AuroraControlPanel.build_next_turn_status` `L10070`
    - `AuroraControlPanel.build_overview_text` `L13941`
    - `AuroraControlPanel.build_portal_intake_text` `L12058`
    - `AuroraControlPanel.build_prompt_ledger_text` `L11367`
    - `AuroraControlPanel.build_responses_shadow_text` `L13553`
    - `AuroraControlPanel.build_settings_safety_summary` `L10439`
    - `AuroraControlPanel.build_settings_safety_text` `L10801`
    - `AuroraControlPanel.build_visual_context_text` `L13199`
    - `AuroraControlPanel.refresh_conversation_feedback` `L4637`
    - `AuroraControlPanel.refresh_dashboard` `L5445`
    - `AuroraControlPanel.refresh_image_memory_list` `L9582`
    - `AuroraControlPanel.refresh_model_choice_widgets` `L7359`
    - `AuroraControlPanel.refresh_overview_summary` `L8099`
    - `AuroraControlPanel.refresh_recovery_home_vars` `L10332`
    - `AuroraControlPanel.refresh_screenshot_list` `L9547`
    - `AuroraControlPanel.refresh_workflow_status` `L8483`
    - `AuroraControlPanel.render_episodic` `L9280`
    - `AuroraControlPanel.render_memory` `L9130`
    - `AuroraControlPanel.render_pending` `L9122`
    - `AuroraControlPanel.sync_chat_head_visibility` `L6089`
    - `build_model_choices` `L1798`
  - `decorate_state_processes` `L1594`
    - `is_windows_pid_running` `L1549`
    - `read_pid_file` `L1569`
    - `remove_pid_file` `L1581`

## `AuroraControlPanel.refresh_loop` `L7988`

- Domain: Refresh / State Load
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel.refresh_now` `L8002`
    - `AuroraControlPanel._drain_settings_transaction_results` `L5829`
    - `AuroraControlPanel._get_active_tab_name` `L14753`
    - `AuroraControlPanel.render_logs` `L9454`
    - `AuroraControlPanel.render_state` `L8869`
    - `decorate_state_processes` `L1594`

## `AuroraControlPanel.send_raw` `L5543`

- Domain: Command Sink / Actions
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel.mark_operator_activity` `L5539`
  - `AuroraControlPanel.sanitize_operator_activity_command` `L5530`
  - `append_external_message` `L1803`
  - `short` `L1272`

