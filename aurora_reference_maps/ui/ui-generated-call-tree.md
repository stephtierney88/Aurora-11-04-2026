# Aurora 2 UI Generated Call Tree

## `AuroraControlPanel._build_ui` `L2579`

- Domain: Layout / Tabs
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._apply_header_layout` `L2556`
  - `AuroraControlPanel._apply_settings_mode` `L2861`
    - `AuroraControlPanel._schedule_sash_clamp` `L2887`
  - `AuroraControlPanel._build_agents_tab` `L4872`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_chat_tab` `L4523`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_command_drip_tab` `L4503`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_command_tab` `L4773`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_context_files_tab` `L5184`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_conversation_tab` `L4535`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_dashboard_tab` `L3875`
    - `AuroraControlPanel._build_dashboard_tab.<locals>.add_summary` `L3909`
    - `AuroraControlPanel._dashboard_detail_widget` `L4008`
    - `AuroraControlPanel._new_work_page` `L2701`
    - `AuroraControlPanel._write_text` `L14697`
  - `AuroraControlPanel._build_episodic_tab` `L4108`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._build_episodic_search_filters` `L6637`
    - `AuroraControlPanel._build_episodic_stacked_tab` `L4229`
    - `AuroraControlPanel._build_episodic_tab.<locals>.evidence` `L4162`
    - `AuroraControlPanel._build_episodic_tab.<locals>.field` `L4124`
    - `AuroraControlPanel._build_episodic_tab.<locals>.label` `L4118`
    - `AuroraControlPanel._build_episodic_visual_search` `L6686`
  - `AuroraControlPanel._build_feedback_card` `L3817`
  - `AuroraControlPanel._build_help_tab` `L5387`
    - `AuroraControlPanel._new_work_page` `L2701`
    - `AuroraControlPanel._write_text` `L14697`
  - `AuroraControlPanel._build_history_context_tab` `L5003`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_image_context_index_tab` `L5079`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_image_memory_tab` `L5349`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_live_harness_tab` `L5108`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_memory_tab` `L4093`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_overview_tab` `L3838`
    - `AuroraControlPanel._build_overview_tab.<locals>.add_summary_card` `L3846`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_pending_tab` `L4432`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_portal_intake_tab` `L5032`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_prompt_ledger_tab` `L4785`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_quick_controls` `L2758`
    - `AuroraControlPanel._build_quick_controls.<locals>.add_quick_group` `L2764`
    - `AuroraControlPanel._draw_chat_head_toggle_button` `L6083`
    - `AuroraControlPanel._new_settings_section` `L2708`
  - `AuroraControlPanel._build_raw_tab` `L5398`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_responses_shadow_tab` `L5142`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_runtime_status_strip` `L2449`
    - `AuroraControlPanel._load_runtime_orb_assets` `L2338`
    - `AuroraControlPanel._register_widget_locks` `L2283`
  - `AuroraControlPanel._build_screenshots_tab` `L5310`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_settings_card` `L2938`
    - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_combo` `L3528`
    - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_entry` `L3532`
    - `AuroraControlPanel._build_settings_card.<locals>.add_section` `L2962`
    - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widget` `L3111`
    - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widgets` `L3114`
  - `AuroraControlPanel._build_settings_safety_tab` `L5205`
    - `AuroraControlPanel._add_workflow_status_strip` `L4078`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_sidebar_runtime_details` `L2741`
    - `AuroraControlPanel._new_settings_section` `L2708`
  - `AuroraControlPanel._build_switchboard_tab` `L4768`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._build_visual_context_tab` `L5058`
    - `AuroraControlPanel._new_work_page` `L2701`
  - `AuroraControlPanel._protect_unfocused_combobox_wheel` `L2851`
  - `AuroraControlPanel.show_tab` `L14722`
    - `AuroraControlPanel._apply_settings_mode` `L2861`
    - `AuroraControlPanel._sync_focus_nav_state` `L14739`

## `AuroraControlPanel._build_settings_card` `L2938`

- Domain: Layout / Tabs
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_combo` `L3528`
  - `AuroraControlPanel._build_settings_card.<locals>.add_labeled_entry` `L3532`
  - `AuroraControlPanel._build_settings_card.<locals>.add_section` `L2962`
    - `AuroraControlPanel._new_settings_section` `L2708`
  - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widget` `L3111`
    - `AuroraControlPanel._register_widget_locks` `L2283`
  - `AuroraControlPanel._build_settings_card.<locals>.register_lock_widgets` `L3114`
    - `AuroraControlPanel._register_widget_locks` `L2283`

## `AuroraControlPanel._build_pending_tab` `L4432`

- Domain: Pending Queue UI
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._add_workflow_status_strip` `L4078`
  - `AuroraControlPanel._new_work_page` `L2701`

## `AuroraControlPanel._build_screenshots_tab` `L5310`

- Domain: Screenshot Viewer
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._add_workflow_status_strip` `L4078`
  - `AuroraControlPanel._new_work_page` `L2701`

## `AuroraControlPanel._build_image_memory_tab` `L5349`

- Domain: Image Memory Viewer
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._add_workflow_status_strip` `L4078`
  - `AuroraControlPanel._new_work_page` `L2701`

## `AuroraControlPanel.refresh_now` `L8053`

- Domain: Refresh / State Load
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel._drain_settings_transaction_results` `L5880`
    - `AuroraControlPanel._handle_settings_transaction_result` `L5888`
  - `AuroraControlPanel._get_active_tab_name` `L14813`
  - `AuroraControlPanel.render_logs` `L9514`
    - `AuroraControlPanel._get_active_tab_name` `L14813`
    - `AuroraControlPanel._render_log_widget` `L9523`
    - `AuroraControlPanel.render_conversation` `L4726`
  - `AuroraControlPanel.render_state` `L8929`
    - `AuroraControlPanel._get_active_tab_name` `L14813`
    - `AuroraControlPanel._is_dashboard_popout_open` `L5407`
    - `AuroraControlPanel._is_image_memory_popout_open` `L9601`
    - `AuroraControlPanel._is_screenshot_popout_open` `L9595`
    - `AuroraControlPanel._refresh_runtime_status_strip` `L7970`
    - `AuroraControlPanel._set_runtime_banner_text` `L7075`
    - `AuroraControlPanel._sync_setting_var` `L8108`
    - `AuroraControlPanel._update_settings_transaction_surface` `L5735`
    - `AuroraControlPanel._write_text` `L14697`
    - `AuroraControlPanel.apply_runtime_locks` `L7609`
    - `AuroraControlPanel.build_advanced_context_status` `L10142`
    - `AuroraControlPanel.build_agent_registry_text` `L11649`
    - `AuroraControlPanel.build_command_drip_text` `L14621`
    - `AuroraControlPanel.build_context_files_text` `L13945`
    - `AuroraControlPanel.build_history_context_text` `L12727`
    - `AuroraControlPanel.build_image_context_index_text` `L13321`
    - `AuroraControlPanel.build_live_harness_text` `L13472`
    - `AuroraControlPanel.build_model_cost_status` `L10097`
    - `AuroraControlPanel.build_model_status_text` `L10949`
    - `AuroraControlPanel.build_next_turn_status` `L10130`
    - `AuroraControlPanel.build_overview_text` `L14001`
    - `AuroraControlPanel.build_portal_intake_text` `L12118`
    - `AuroraControlPanel.build_prompt_ledger_text` `L11427`
    - `AuroraControlPanel.build_responses_shadow_text` `L13613`
    - `AuroraControlPanel.build_settings_safety_summary` `L10499`
    - `AuroraControlPanel.build_settings_safety_text` `L10861`
    - `AuroraControlPanel.build_visual_context_text` `L13259`
    - `AuroraControlPanel.refresh_conversation_feedback` `L4688`
    - `AuroraControlPanel.refresh_dashboard` `L5496`
    - `AuroraControlPanel.refresh_image_memory_list` `L9642`
    - `AuroraControlPanel.refresh_model_choice_widgets` `L7410`
    - `AuroraControlPanel.refresh_overview_summary` `L8159`
    - `AuroraControlPanel.refresh_recovery_home_vars` `L10392`
    - `AuroraControlPanel.refresh_screenshot_list` `L9607`
    - `AuroraControlPanel.refresh_workflow_status` `L8543`
    - `AuroraControlPanel.render_episodic` `L9340`
    - `AuroraControlPanel.render_memory` `L9190`
    - `AuroraControlPanel.render_pending` `L9182`
    - `AuroraControlPanel.sync_chat_head_visibility` `L6140`
    - `build_model_choices` `L1799`
  - `decorate_state_processes` `L1595`
    - `is_windows_pid_running` `L1550`
    - `read_pid_file` `L1570`
    - `remove_pid_file` `L1582`

## `AuroraControlPanel.refresh_loop` `L8039`

- Domain: Refresh / State Load
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel.refresh_now` `L8053`
    - `AuroraControlPanel._drain_settings_transaction_results` `L5880`
    - `AuroraControlPanel._get_active_tab_name` `L14813`
    - `AuroraControlPanel.render_logs` `L9514`
    - `AuroraControlPanel.render_state` `L8929`
    - `decorate_state_processes` `L1595`

## `AuroraControlPanel.send_raw` `L5594`

- Domain: Command Sink / Actions
- Summary: No docstring summary.
- Internal calls:
  - `AuroraControlPanel.mark_operator_activity` `L5590`
  - `AuroraControlPanel.sanitize_operator_activity_command` `L5581`
  - `append_external_message` `L1804`
  - `short` `L1273`

