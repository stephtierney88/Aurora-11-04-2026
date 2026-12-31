"""Opt-in real Tk/runtime checks in a disposable, offline source copy.

Run with the canonical Aurora Python. --interactive retains the checked fixture
for native visual/keyboard QA for up to 15 minutes; close it to finish cleanup.
--hidden withdraws Tk windows and skips displayed-layout assertions; it still
checks real settings transactions, draft preservation, refresh and Dashboard data.
--group core and --group archives partition the legacy sequence without dropping
checks. --list-groups describes focused scopes; full remains the default. Results
label unselected components explicitly and persist timing before each component.
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE
from smoke_watchdog import SmokeWatchdog
from panel_smoke_groups import GROUPS, GroupLedger, parent_failure_report, resolve_group

ROOT = Path(__file__).resolve().parents[1]
COPY_FILES = (
    "aurora_chat_worker_material.py", "aurora_chat_worker_records.py", "aurora_chat_workers.py",
    "aurora_chat_worker_runtime.py",
    "aurora_chat_reviewer_material_panel.py", "aurora_chat_reviewer_panel.py",
    "aurora_chat_reviewer_handoff.py",
    "aurora_chat_reviewer_handoff_panel.py",
    "aurora_chat_recovery_overview.py",
    "aurora_chat_recovery_panel.py",
    "aurora_chat_recovery_target_panel.py",
    "aurora_chat_workspace_runtime.py",
    "aurora_message_route_panel.py",
    "aurora_message_routes.py",
    "aurora_context_mark_controls.py",
    "aurora_image_history_controls.py", "aurora_retention_controls.py",
    "aurora_horizon_bundle.py", "aurora_horizon_extension_commands.py", "aurora_horizon_context.py",
    "aurora_historical_search_commands.py", "aurora_transcript_message_search.py", "aurora_historical_search_views.py", "aurora_historical_search_panel.py",
    "aurora_direct_commands.py", "aurora_direct_contract.py", "aurora_direct_evidence.py",
    "aurora_direct_files.py", "aurora_direct_panel.py", "aurora_direct_process.py",
    "aurora_direct_routes.py", "aurora_direct_runtime.py", "aurora_direct_session.py",
    "aurora_direct_startup.py", "aurora_direct_startup_panel.py", "aurora_direct_write.py",
    # Current local dependencies; copied code stays behind the native/network guard.
    "aurora_agent_binding.py",
    "aurora_agent_binding_panel.py",
    "aurora_agent_binding_review.py",
    "aurora_agent_context.py",
    "aurora_agent_manifest.py",
    "aurora_agent_manifest_files.py",
    "aurora_agent_manifest_panel.py",
    "aurora_agent_routes.py",
    "aurora_agent_storage.py",
    "aurora_conversation_card_panel.py",
    "aurora_conversation_card_read.py",
    "aurora_conversation_cards.py",
    "aurora_job_history.py",
    "aurora_job_history_panel.py",
    "aurora_job_history_reader.py",
    "aurora_message_card_search.py",
    "aurora_model_binding_panel.py",
    "aurora_model_job.py",
    "aurora_model_job_history.py",
    "aurora_model_job_panel.py",
    "aurora_model_job_review.py",
    "aurora_model_setup.py",
    "aurora_model_setup_panel.py",
    "aurora_offline_jobs.py",
    "aurora_read_model_job_panel.py",
    "aurora_worker_admission.py",
    "aurora_worker_admission_owner.py",

    "aurora_card_evidence.py", "aurora_card_projection.py", "aurora_history_presets.py", "aurora_message_card_reads.py", "aurora_message_card_publication.py", "aurora_summary_cards.py",
    "aurora_browser_fixture.py", "aurora_worker_job.py",
    "aurora_avatar_canvas_panel.py", "aurora_avatar_lab_controls.py", "aurora_avatar_scene_panel.py",
    "aurora_buddy.py", "aurora_buddy_audio.py", "aurora_buddy_bubble.py", "aurora_buddy_feed.py",
    "aurora_buddy_panel.py", "aurora_buddy_speech.py", "aurora_little_buddy.py",
    "aurora_buddy_direct.py", "aurora_buddy_link.py",
    "aurora_buddy_targets.py", "aurora_buddy_dom.py",
    "aurora_avatar_guidance.py",
    "aurora_avatar_phantom.py", "aurora_avatar_cast.py", "aurora_avatar_motion.py", "aurora_avatar_effects.py", "aurora_avatar_ink.py", "aurora_avatar_raster.py",
    "aurora_avatar_pixel_owl.py", "aurora_avatar_markup_panel.py", "aurora_avatar_markup_view.py", "aurora_avatar_markup.py", "aurora_avatar_gestures.py", "aurora_avatar_scene.py",
    "aurora_environment_canvas.py", "aurora_avatar_state.py", "aurora_environment_events.py", "aurora_environment_sessions.py",
    "aurora_environment_lab.py", "aurora_environment_worker.py", "aurora_environment_panel.py",
    "aurora_worker_scratch.py", "aurora_worker_scratch_panel.py",
    "aurora_horizon_preview_panel.py", "aurora_horizon_draft.py", "aurora_horizon_draft_commands.py",
    "aurora_horizon_publication.py",
    "aurora_horizon_publication_commands.py",
    "aurora_horizon_draft_selection.py", "aurora_horizon_draft_panel.py",
    "aurora_selective_read.py", "aurora_selective_read_panel.py", "aurora_selected_source_commands.py",
    "aurora_workspace_navigation.py", "aurora_workspace_navigation_panel.py",
    "aurora_navigation_card.py", "aurora_navigation_card_panel.py", "aurora_navigation_search.py", "aurora_navigation_search_panel.py", "aurora_navigation_context.py", "aurora_navigation_inclusion_panel.py",
    "aurora_compaction_targets.py", "aurora_portal_profiles.py",
    "aurora_summary_context.py", "aurora_context_search.py", "aurora_reference_graph.py", "aurora_context_accounting.py", "aurora_context_selection.py", "aurora_init_lineage.py", "aurora_context_coordination.py", "aurora_transcript_store.py", "aurora_transcript_runtime.py", "aurora_transcript_archive.py", "aurora_transcript_explorer.py", "aurora_transcript_references.py", "aurora_attachment_views.py", "aurora_attachment_panel.py", "aurora_archive_adoption.py", "aurora_archive_adoption_panel.py", "aurora_transcript_reference_panel.py", "aurora_transcript_metadata.py", "aurora_transcript_metadata_panel.py", "aurora_transcript_panel.py", "aurora_transcript_projection.py", "aurora_transcript_detail.py", "aurora_transcript_catalog.py", "aurora_transcript_navigation.py", "aurora_transcript_navigation_store.py", "aurora_transcript_navigation_panel.py", "aurora_transcript_navigation_editor.py", "aurora_transcript_storage.py", "aurora_transcript_storage_inspection.py", "aurora_transcript_storage_panel.py", "aurora_message_policy.py", "aurora_reference_panel.py", "aurora_summary_runtime.py", "aurora_summary_panel.py",
    "aurora_dynamic_flow.py",
    "aurora_subscription_worker.py",
    "aurora_provider_failures.py", "aurora_provider_recovery.py",
    "aurora_task_continuation.py", "aurora_readback_recovery.py", "aurora_readback_store.py", "aurora_readback_adoption.py", "aurora_readback_operator.py", "aurora_readback_panel.py",
    "aurora_task_objective.py",
    "aurora_delivery_receipts.py",
    "aurora_conversation_delivery.py",
    "aurora_recovery_panel.py",
    "aurora_execution_inspector.py", "aurora_capture_artifacts.py", "aurora_execution_evidence.py",
    "aurora_execution_projection.py", "aurora_execution_history.py", "aurora_execution_history_job.py",
    "aurora_execution_recording.py", "aurora_recording_store.py", "aurora_recording_gate.py", "aurora_recording_retention.py", "aurora_recording_service.py", "aurora_recording_browser.py",
    "aurora_openai_signin_reference.png",
    "aurora_agent_controls.py", "aurora_chatgpt_auth.py", "aurora_chatgpt_transport.py", "aurora_chatgpt_panel.py",
    "aurora_chat_catalog.py", "aurora_chat_settings.py", "aurora_chat_inputs.py", "aurora_chat_reader_policy.py", "aurora_chat_workspace_edit_runtime.py", "aurora_direct_write_guard.py", "aurora_direct_edit_scope.py", "aurora_chat_edit_application_history.py", "aurora_chat_edit_applications.py", "aurora_chat_workspace_edit_policy.py", "aurora_chat_workspace_edit.py", "aurora_chat_workspace_policy.py", "aurora_chat_workspace_results.py", "aurora_chat_workspace_lifecycle.py", "aurora_chat_reader.py", "aurora_chat_reader_lifecycle.py", "aurora_chat_reader_runtime.py", "aurora_chat_history.py", "aurora_chat_runtime.py", "aurora_chat_console.py", "aurora_chat_console_panel.py", "aurora_chat_console_views.py", "aurora_avatar_preview.py",
    "aurora_chat_operator.py",
    "aurora_chat_context.py",
    "aurora_chat_context_projection.py", "aurora_chat_context_preview.py",
    "aurora_chat_context_sharing.py",
    "aurora_chat_project_shelves.py",
    "aurora_chat_project_references.py",
    "aurora_chat_project_copy.py",
    "aurora_chat_project_panel.py",
    "aurora_chat_project_editor.py",
    "aurora_chat_project_views.py",
    "aurora_chat_context_sharing_panel.py",
    "aurora_chat_context_preview_panel.py",
    "aurora_support.py", "aurora_support_profiles.py", "aurora_support_panel.py", "aurora_support.json",
    "aurora_avatar_routes.py", "aurora_avatar_dynamics.py", "aurora_buddy_support.py",
    "aurora_chat_responses.py",
    "aurora_chat_workspace_panel.py",
    "aurora_chat_composer_panel.py",
    "aurora_chat_workspace_review_panel.py",
    "aurora_chat_workspace_discovery.py",
    "aurora_chat_workspace_browser_panel.py",
    "aurora_chat_workspace_evidence_panel.py",
    "aurora_chat_edit_panel.py",
    "aurora_chat_edit_selection_panel.py",
    "aurora_chat_history_panel.py",
    "aurora_chat_preferences_panel.py",
    "aurora_chat_context_panel.py",
    "aurora_conversation_navigator.py", "aurora_workspace.py",
    "aurora_gameplay_scene.py", "aurora_goal_store.py", "aurora_horizon_identity.py", "aurora_horizon_provenance.py", "aurora_horizon_preview.py", "aurora_input_recovery.py", "aurora_recovery_reconciliation.py",
    "aurora_switchboard.py", "aurora_command_catalog.py", "aurora_portal_spinner.png", "aurora_flow_emblem.png",
    "aurora2.py", "aurora2_control_panel.py", "aurora_panel_layout.py", "aurora_preflight.py",
    "aurora_runtime_work.py", "aurora_input_ownership.py", "aurora_responses_reasoning.py", "aurora_capture_store.py", "aurora_capture_provenance.py", "aurora_observation_wait.py", "aurora_capture_geometry.py", "aurora_command_protocol.py", "aurora_command_contracts.py", "aurora_default_profiles.py",
    "aurora_pending_commands.py", "aurora_history_controls.py", "aurora_episodic_retrieval.py", "aurora_search_query.py", "aurora_retrieval_results.py", "aurora_retrieval_commands.py", "aurora_conversation.py", "aurora_control_plane.py", "aurora_codex_oauth.py", "aurora_settings_registry.py",
    "aurora_settings_transactions.py", "launch_aurora2.cmd", "launch_aurora2_ui.cmd",
)


def check_transcript_browser(app,work,pump,until):
    from aurora_transcript_store import TranscriptStore
    from aurora_transcript_archive import TranscriptArchive
    from unittest.mock import patch
    checks=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)
    store=TranscriptStore(work/'transcript-browser-fixture')
    for n in range(25):store.append('browser','test',{'text':'ARCHIVE_BODY_SENTINEL '+str(n)})
    archive=TranscriptArchive(store.root)
    sealed=archive.seal('browser',metadata={'title':'Synthetic archive','segment_keywords':['fixture']})
    sid=sealed['segment']['handle']['segment_id'];archive.compress_segment('browser',sid,publish=True,minimum_savings_percent=0)
    before={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
    summary=app.switchboard.summary_panel;window=summary.transcript_dialog()
    check('opening does not discover or load archives',window.path is None and not window.rows and window.job is None)
    check('reopening reuses one browser',summary.transcript_dialog() is window)
    with patch('aurora_transcript_panel.filedialog.askopenfilename',return_value=''):window.choose()
    check('cancelled catalogue picker has no effect',window.path is None)
    window.load_catalog(archive.catalog_path('browser'))
    until(lambda:window.job is None,'archive metadata worker')
    check('metadata exposes original and gzip',window.rows[sid]['presence']=={'plain':'present_unverified','gzip':'present_unverified'})
    window.tree.selection_set(sid);window.select();pump(.02)
    messages=window.open_message_search()
    check('message search opens without reading and reuses exact source',messages.job is None and window.open_message_search() is messages)
    messages.search();until(lambda:messages.job is None,'historical message search worker')
    check('unsupported fixture event kinds have explicit empty metadata results',messages.result['matched']==0 and 'No matching metadata' in messages.detail.text.get('1.0','end'))
    check('empty historical search cannot inspect or inject',str(messages.inspect_button['state'])=='disabled' and not messages.result['actual_inclusion'])
    messages.destroy()
    preview=window.open_discovery()
    check('navigation preview starts without an automatic worker',preview.job is None and preview.result is None)
    preview.preview();until(lambda:preview.job is None,'navigation card preview worker')
    check('navigation preview is metadata only and not included',preview.result['coverage']['source_bodies_read']==0 and not preview.result['placement']['actual_inclusion'])
    check('navigation preview uses selected archive version',preview.result['source']['version']==window.version)
    discovery=preview.open_search();discovery.query.set('fixture');discovery.search()
    until(lambda:discovery.job is None,'archive navigation search worker')
    check('navigation search retains exact frozen candidates',discovery.result['candidate_ids']==[sid] and not discovery.result['actual_inclusion'])
    discovery.tree.selection_set(sid);discovery.use_matches()
    check('navigation search changes only preview selection',preview.tree.selection()==(sid,) and preview.result is None)
    preview.variables['max_tokens'].set('1');preview.preview();until(lambda:preview.job is None,'archive small-budget preview')
    preview.recover('header')
    check('archive recovery is explicit and retains search evidence',preview.job is None and preview.result is None and discovery.result['candidate_ids']==[sid])
    preview.preview();until(lambda:preview.job is None,'archive header recovery preview')
    check('archive header recovery honestly omits cards',preview.result['status']=='preview' and preview.result['coverage']['included']==0)
    preview.destroy()
    check('navigation search owned by preview closes',not discovery.winfo_exists())
    check('select does not load event bodies','ARCHIVE_BODY_SENTINEL' not in window.text.get('1.0','end'))
    window.read();until(lambda:window.job is None,'archive plain read')
    check('plain is default and first page verified',window.page['representation']=='plain' and len(window.page['events'])==20)
    check('readable event view is default with partial-coverage scope',window.detail_view.mode.get()=='Readable' and 'HISTORICAL EVENT VIEW' in window.text.get('1.0','end') and 'Partial recording coverage' in window.text.get('1.0','end'))
    window.detail_view.mode.set('Raw JSON');window.detail_view.render()
    check('raw view retains the entire exact result',json.loads(window.text.get('1.0','end'))==window.page)
    window.detail_view.mode.set('Readable');window.detail_view.render()
    window.read(more=True);until(lambda:window.job is None,'archive second event page')
    check('event pagination reaches remaining rows',len(window.page['events'])==5 and window.next_after is None)
    window.representation.set('gzip');window.select();window.read();until(lambda:window.job is None,'archive gzip read')
    check('gzip selected explicitly and verified',window.page['representation']=='gzip' and len(window.page['events'])==20)
    window.copy_handle();copied=json.loads(window.clipboard_get())
    check('copy handle preserves exact catalogue version',copied['segment_id']==sid and copied['catalog_version']==window.version)
    check('tables and body have scrollbars',bool(window.tree.cget('xscrollcommand')) and bool(window.tree.cget('yscrollcommand')) and bool(window.text.cget('yscrollcommand')))
    check('browsing preserves every archive file',before=={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()})
    # Revision fences prevent an old selected card from silently opening a new index.
    catalog=archive.catalog('browser')['catalog'];catalog['title']='Changed fixture title'
    archive.catalog_path('browser').write_text(json.dumps(catalog),encoding='utf-8')
    window.read();until(lambda:window.job is None,'archive stale read')
    check('stale index clears previous body',window.page is None and 'changed' in window.status.get().lower() and 'ARCHIVE_BODY_SENTINEL' not in window.text.get('1.0','end'))
    window.refresh();until(lambda:window.job is None,'archive refreshed metadata')
    window.tree.selection_set(sid);window.select();window.read();window.select()
    until(lambda:window.job is None,'archive changed selection read')
    check('late read cannot populate a different selection',window.page is None and 'discarded' in window.status.get())
    check('cleared body never retains a verified heading','No verified event page' in window.detail_title.get())
    window.start.set('date without timezone');window.refresh();until(lambda:window.job is None,'archive invalid date')
    check('invalid date reports explicit error',window.last_result['status']=='error' and not window.rows)
    window.start.set('');window.query.set('no matches');window.refresh();until(lambda:window.job is None,'archive empty results')
    check('empty search is explicit',not window.rows and '0 of 0' in window.status.get())
    window.query.set('');window.refresh();until(lambda:window.job is None,'metadata editor catalogue')
    window.tree.selection_set(sid);window.select();dialog=window.edit_metadata();pump(.03)
    check('one editor reused and defaults to selected segment',window.edit_metadata() is dialog and dialog.sid()==sid)
    check('editor exposes raw empty title not display fallback',json.loads(dialog.contents())['title']=='')
    dialog.editor.delete('1.0','end');dialog.editor.insert('1.0','{"title": "New fixture segment", "keywords": ["labeled"]}');pump(.03)
    dialog.preview();until(lambda:dialog.job is None,'metadata preview')
    check('preview shows before and after without mutation',dialog.preview_result['after']['title']=='New fixture segment' and archive.catalog('browser')['catalog']['segments'][0]['title']=='')
    dialog.editor.insert('end',' ');pump(.03)
    check('form edit invalidates preview',dialog.preview_result is None and str(dialog.apply_button['state'])=='disabled')
    dialog.preview();until(lambda:dialog.job is None,'metadata revised preview');dialog.apply();until(lambda:dialog.job is None,'metadata apply')
    edit_id=dialog.edit_id.get()
    check('apply records before after and stable identity',dialog.last_result['status']=='applied' and dialog.last_result['segment_id']==sid and dialog.last_result['before']['title']=='')
    check('apply invalidates browser verified view until refresh',window.version is None and window.page is None and str(window.read_button['state'])=='disabled')
    check('applied editor cannot accidentally submit again',str(dialog.apply_button['state'])=='disabled' and str(dialog.preview_button['state'])=='disabled')
    dialog.inspect();until(lambda:dialog.job is None,'metadata receipt inspection')
    check('receipt can be inspected without replay',dialog.last_result['status']=='applied' and dialog.last_result['edit_id']==edit_id and not dialog.last_result['replay_allowed'])
    dialog.inspect();inspect_job=dialog.job;dialog.cancel()
    check('cancelling receipt inspection preserves known edit semantics',inspect_job.result['owned_resources_closed'] and 'prior edit evidence is unchanged' in dialog.status.get())
    check('metadata editing keeps original and gzip bytes',all((archive.root/name).read_bytes()==raw for name,raw in before.items() if name!='catalog-browser.json'))
    dialog.destroy();window.refresh();until(lambda:window.job is None,'edited catalogue refresh')
    check('renamed title visible after explicit refresh',window.rows[sid]['title']=='New fixture segment')
    check('refresh retains the selected segment without old verification',window.chosen()['handle']['segment_id']==sid and window.page is None)
    window.tree.selection_remove(*window.tree.selection());window.select();pump(.03)
    dialog=window.edit_metadata();pump(.03)
    check('no selected row defaults to conversation metadata',dialog.sid() is None and json.loads(dialog.contents())['title']=='Changed fixture title')
    dialog.editor.delete('1.0','end');dialog.editor.insert('1.0','{"title":"Stale candidate"}');pump(.03)
    dialog.preview();until(lambda:dialog.job is None,'stale edit preview')
    catalog=archive.catalog('browser')['catalog'];catalog['description']='External newer edit';archive.catalog_path('browser').write_text(json.dumps(catalog),encoding='utf-8')
    dialog.apply();until(lambda:dialog.job is None,'stale edit apply')
    check('stale edit refuses overwrite and remains inspectable',dialog.last_result['status']=='uncertain' and archive.catalog('browser')['catalog']['title']=='Changed fixture title' and bool(dialog.edit_id.get()))
    dialog.destroy();window.refresh();until(lambda:window.job is None,'cancel fixture refresh')
    dialog=window.edit_metadata();pump(.03);dialog.preview();until(lambda:dialog.job is None,'cancel preview')
    dialog.apply();edit_job=dialog.job;dialog.destroy()
    check('close during apply closes owned worker and retains uncertainty',edit_job.result['status']=='uncertain' and edit_job.result['owned_resources_closed'] and edit_job.process.poll() is not None and 'Receipt ID:' in window.status.get())
    check_transcript_reference_controls(window,archive,sid,pump,until,check)
    check_navigation_browser(window,archive,sid,pump,until,check)
    from offline_navigation_editor import check_navigation_editor
    check_navigation_editor(window,archive,sid,pump,until,check)
    from offline_storage_inspector import check_storage_inspector
    check_storage_inspector(window,archive,sid,pump,until,check)
    window.query.set('');window.refresh();job=window.job;window.destroy()
    check('closing cancels owned reader',job.result['owned_resources_closed'] and job.process.poll() is not None)
    reopened=summary.transcript_dialog();check('reopen starts without automatic body load',reopened.path is None and reopened.job is None);reopened.destroy()
    return {'checks':checks,'count':len(checks),'hidden_synthetic_fixture':True,'real_archives_unchanged':True}


def check_navigation_browser(window,archive,sid,pump,until,check,probe=None):
    """Synthetic navigation fixture; GUI must submit read-only operations only."""
    import uuid
    from unittest.mock import patch
    import aurora_transcript_navigation_panel as view
    from aurora_transcript_navigation_store import NavigationStore
    cid=archive.catalog_path('browser').name[8:-5]
    # The caller's archive uses the browser synthetic boundary.
    service=NavigationStore(archive);version=archive.catalog(cid)['version']
    draft=dict(version=1,conversation_id=cid,chapters=[dict(chapter_id=f'chapter-{n}',title=f'Chapter {n} — synthetic context',
        description='Readable navigation labels, no transcript bodies. '+('Long description. '*16),
        ranges=[dict(segment_id=sid,start_seq=1,end_seq=2)]) for n in range(30)],
        collections=[dict(collection_id='collection-1',title='Debugging collection',chapter_ids=['chapter-1','missing-chapter'])])
    nav=window.open_navigation();check('navigation opens without reading',nav.job is None and nav.loaded is None)
    check('navigation button reuses same frozen catalogue window',window.open_navigation() is nav)
    calls=[];original=view.TranscriptJob
    def read_job(root,request,**kwargs):
        assert request['operation']=='navigation_browse','GUI attempted a mutation/body read'
        calls.append(dict(request));return original(root,request,**kwargs)
    with patch.object(view,'TranscriptJob',read_job):
        nav.load_current();until(lambda:nav.job is None,'empty navigation read')
        check('empty navigation explains creation without scanning',nav.last_result['status']=='empty' and
              'No chapters' in nav.status.get() and 'Edit navigation draft' in nav.status.get() and
              'No archive bodies' in nav.last_result['scope'])
        p=service.preview(cid,version,None,draft);first=service.publish(cid,version,None,draft,edit_id=uuid.uuid4().hex,preview_hash=p['request_hash'])
        baseline={path.name:path.read_bytes() for path in archive.root.iterdir() if path.is_file()}
        nav.load_current();until(lambda:nav.job is None,'navigation current page')
        check('navigation first page and count',len(nav.rows)==25 and nav.next_offset==25 and '30 matching' in nav.page_label.get())
        check('current snapshot is explicitly time-scoped','at load time' in nav.snapshot_label.get() and 'source bytes not checked' in nav.snapshot_label.get())
        nav.tree.selection_set('chapter-1');nav.select();pump(.02)
        check('chapter details readable with exact range','Chapter 1' in nav.text.get('1.0','end') and 'Events 1–2' in nav.text.get('1.0','end'))
        nav.detail.mode.set('Raw JSON');nav.detail.render()
        check('raw navigation detail retains exact metadata',json.loads(nav.text.get('1.0','end'))==nav.chosen())
        nav.detail.mode.set('Readable');nav.detail.render()
        check('navigation detail keyboard traversal',bool(nav.text.bind('<Tab>')) and bool(nav.text.bind('<Shift-Tab>')))
        copied=[]
        with patch.object(nav,'clipboard_clear',lambda:None),patch.object(nav,'clipboard_append',lambda value:copied.append(value)):
            nav.copy_handle()
        handle=json.loads(copied[0])
        check('copied handle retains exact frozen identity',handle['revision_id']==first['after_revision_id'] and handle['catalog_version']==version and handle['chapter_id']=='chapter-1')
        if probe:probe(nav)
        nav.search(nav.next_offset);until(lambda:nav.job is None,'navigation next page')
        check('navigation last page is bounded',len(nav.rows)==5 and nav.next_offset is None)
        nav.kind.set('collections');nav.change_kind();until(lambda:nav.job is None,'collections page')
        nav.tree.selection_set('collection-1');nav.select();pump(.02)
        nav.link_tree.selection_set('1');nav.controls()
        check('missing collection member cannot be opened',str(nav.open_button['state'])=='disabled' and 'Chapter missing from this revision' in nav.text.get('1.0','end'))
        nav.link_tree.selection_set('0');nav.open_link();until(lambda:nav.job is None,'exact chapter drilldown')
        check('collection member opens exact chapter',list(nav.rows)==['chapter-1'] and nav.item_id.get()=='chapter-1')
        nav.tree.selection_set('chapter-1');nav.select();pump(.02);nav.link_tree.selection_set('0');nav.find_backlinks();until(lambda:nav.job is None,'range backlinks')
        check('range backlinks show exact relations',nav.last_result['total']==30 and nav.last_result['hits'][0]['backlinks'][0]['relation']=='exact_range')
        nav.query.set('no such title');nav.search();until(lambda:nav.job is None,'navigation empty search')
        check('empty search removes prior selections',not nav.rows and not nav.links and str(nav.copy_button['state'])=='disabled')
        check('GUI browsing preserved every existing archive byte',baseline=={path.name:path.read_bytes() for path in archive.root.iterdir() if path.is_file()})
        updated=json.loads(json.dumps(draft));updated['chapters'][0]['title']='SECOND REVISION'
        p=service.preview(cid,version,first['after_version'],updated)
        second=service.publish(cid,version,first['after_version'],updated,edit_id=uuid.uuid4().hex,preview_hash=p['request_hash'])
        nav.clear_filters();until(lambda:nav.job is None,'frozen revision after external publish')
        check('new pointer does not silently switch loaded revision',nav.loaded['revision_id']==first['after_revision_id'] and 'SECOND REVISION' not in nav.rows['chapter-0']['title'])
        nav.load_current();until(lambda:nav.job is None,'explicit new current')
        check('explicit current load sees new revision',nav.loaded['revision_id']==second['after_revision_id'] and 'SECOND REVISION' in nav.rows['chapter-0']['title'])
        nav.load_parent();until(lambda:nav.job is None,'one explicit parent revision')
        check('parent navigation never activates history',nav.loaded['revision_id']==first['after_revision_id'] and service.current(cid)['revision_id']==second['after_revision_id'] and 'not activated' in nav.snapshot_label.get())
        catalog=archive.catalog(cid)['catalog'];catalog['description']='Synthetic source label change'
        archive.catalog_path(cid).write_text(json.dumps(catalog),encoding='utf-8')
        nav.search();until(lambda:nav.job is None,'stale catalogue navigation page')
        check('stale catalogue clears actionable results',nav.loaded is None and not nav.rows and 'changed' in nav.status.get())
        nav.load_current();until(lambda:nav.job is None,'navigation source mismatch')
        check('source catalogue mismatch is visible','DIFFERS' in nav.snapshot_label.get())
        receipt=service._edit_path(service.current(cid)['edit_id'],'receipt');receipt.unlink() # synthetic interrupted-publication fixture
        nav.load_current();until(lambda:nav.job is None,'uncertain navigation publication')
        check('uncertain receipt not hidden by current pointer','UNCERTAIN' in nav.snapshot_label.get())
        nav.revision.set('bad-id');nav.load_revision();until(lambda:nav.job is None,'invalid navigation revision')
        check('invalid revision is a clear error with no stale rows',nav.loaded is None and not nav.rows and nav.last_result['status']=='error')
        nav.load_current();job=nav.job;nav.cancel();pump(.02)
        check('cancel closes navigation reader',job.result['owned_resources_closed'] and job.process.poll() is not None and nav.loaded is None)
        nav.load_current();job=nav.job;nav.destroy()
        check('close closes navigation reader',job.result['owned_resources_closed'] and job.process.poll() is not None)
        reopened=window.open_navigation();check('navigation reopen has no automatic read',reopened.job is None and reopened.loaded is None)
        old_path=window.path;window.path=old_path.with_name('catalog-another-fixture.json')
        switched=window.open_navigation()
        check('another catalogue keeps old navigation inspector bound',switched is not reopened and reopened.winfo_exists() and switched.path==window.path and switched.job is None)
        switched.destroy();window.path=old_path
        check('returning to catalogue reuses its prior navigation window',window.open_navigation() is reopened)
    check('all navigation GUI requests were read-only',calls and all(r['operation']=='navigation_browse' for r in calls))


def check_transcript_reference_controls(window,archive,sid,pump,until,check):
    window.refresh();until(lambda:window.job is None,'reference catalogue refresh');window.tree.selection_set(sid);window.select()
    window.read();until(lambda:window.job is None,'reference source page')
    original={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
    dialog=window.reference_range();pump(.02)
    check('reference dialog reuses one window and starts from visible page',window.reference_range() is dialog and dialog.start.get()=='1' and dialog.end.get()=='20')
    dialog.start.set('3');dialog.end.set('5');dialog.preview();until(lambda:dialog.job is None,'exact range preview')
    check('range preview contains exact events and source provenance',dialog.preview_result['event_count']==3 and [e['seq'] for e in dialog.preview_result['payload']['events']]==[3,4,5] and dialog.preview_result['payload']['selection']['representation']=='gzip')
    check('reference preview leads with readable selected events','HISTORICAL EVENT VIEW' in dialog.text.get('1.0','end') and 'ARCHIVE_BODY_SENTINEL 2' in dialog.text.get('1.0','end'))
    dialog.detail_view.mode.set('Raw JSON');dialog.detail_view.render()
    check('reference raw preview retains exact provenance',json.loads(dialog.text.get('1.0','end'))==dialog.preview_result)
    dialog.detail_view.mode.set('Readable');dialog.detail_view.render()
    check('reference preview writes no artifact',not list(archive.root.glob('transcript-reference-*')))
    dialog.end.set('6');check('range edit invalidates publication preview',dialog.preview_result is None and str(dialog.publish_button['state'])=='disabled')
    check('range edit clears stale displayed content','ARCHIVE_BODY_SENTINEL' not in dialog.text.get('1.0','end') and 'Selection changed' in dialog.status.get())
    dialog.preview();until(lambda:dialog.job is None,'updated range preview');expected_id=dialog.preview_result['reference_id']
    dialog.reference_id.set('a'*64);dialog.publish();until(lambda:dialog.job is None,'range publication')
    rid=dialog.reference_id.get()
    check('publishing restores candidate ID after manual inspection-ID edit',rid==expected_id)
    check('reference publication verified and no context attachment',dialog.last_result['status']=='published' and dialog.last_result['source_revalidated'] and 'Not registered in the context workspace' in dialog.last_result['scope'])
    check('reference publication preserves originals and catalogue',all((archive.root/name).read_bytes()==raw for name,raw in original.items()))
    dialog.copy_handle();copied=json.loads(dialog.clipboard_get())
    check('copied reference identifies exact range',copied['reference_id']==rid and copied['selection']['start_seq']==3 and copied['selection']['end_seq']==6)
    dialog.destroy();dialog=window.reference_range();pump(.02);dialog.reference_id.set(rid);dialog.inspect();until(lambda:dialog.job is None,'reopened reference inspection')
    check('reopened inspector reads saved reference without implying freshness',dialog.last_result['status']=='verified' and not dialog.last_result['source_revalidated'] and len(dialog.last_result['record']['payload']['events'])==4)
    if hasattr(window.panel,'archive_adoption_dialog'):
        dialog.adopt();adoption=window.panel.archive_adoption_window
        check('verified archive opens reference adoption without submission',adoption.pending is None and adoption.preview_result is None and adoption.path.get()==dialog.last_result['reference_file'])
        adoption.destroy()
    dialog.start.set('7');dialog.end.set('8');dialog.preview();until(lambda:dialog.job is None,'stale reference preview')
    c=archive.catalog('browser')['catalog'];c['description']='New metadata before reference apply';archive.catalog_path('browser').write_text(json.dumps(c),encoding='utf-8')
    dialog.publish();until(lambda:dialog.job is None,'stale reference publication')
    check('stale reference publication refuses new artifact',dialog.last_result['status']=='uncertain' and len(list(archive.root.glob('transcript-reference-*')))==1)
    dialog.destroy();window.refresh();until(lambda:window.job is None,'reference cancel refresh');window.tree.selection_set(sid);window.select()
    dialog=window.reference_range();pump(.02);dialog.start.set('9');dialog.end.set('10');dialog.preview();until(lambda:dialog.job is None,'reference cancel preview')
    dialog.publish();job=dialog.job;dialog.destroy()
    check('closing publication retains reference ID and stops worker',job.result['status']=='uncertain' and job.result['reference_id'] and job.result['owned_resources_closed'] and job.process.poll() is not None)


def check_archive_adoption_controls(app,work,pump,until):
    from aurora_summary_context import SummaryWorkspace
    from unittest.mock import patch
    checks=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)
    summary=app.switchboard.summary_panel
    path=next((work/'transcript-browser-fixture'/'exports').glob('transcript-reference-*.json'))
    window=summary.archive_adoption_dialog(str(path));before=summary.state()
    check('adoption dialog opens without a command',window.pending is None and window.preview_result is None)
    check('adoption dialog reuses one window',summary.archive_adoption_dialog() is window)
    window.receive_receipt({});check('unsolicited empty receipt is ignored',window.last_result is None)
    with patch('aurora_archive_adoption_panel.filedialog.askopenfilename',return_value=''):window.choose()
    check('cancelled picker retains current candidate',window.path.get()==str(path))
    window.preview();request=window.pending;check('preview goes through command bridge',bool(request))
    window.receive_receipt({'request_id':'foreign','history_command_results':[]})
    check('foreign receipt cannot complete preview',window.pending==request)
    until(lambda:window.pending is None,'adoption preview receipt')
    check('verified preview enables reference-only adoption',window.preview_result and window.preview_result['can_apply'] and str(window.apply_button['state'])=='normal')
    source_id=window.preview_result['source_id'];window.path.set('changed')
    check('changed locator invalidates preview',window.preview_result is None and str(window.apply_button['state'])=='disabled')
    window.path.set(str(path));window.preview();until(lambda:window.pending is None,'adoption fresh preview')
    window.apply();check('apply disables repeat submission',window.pending is not None and str(window.apply_button['state'])=='disabled')
    until(lambda:window.pending is None,'adoption publication receipt')
    check('publication is confirmed as reference only',window.last_result['success'] and window.last_result['archive_adoption']['destination']=='reference')
    until(lambda:any(r['id']==source_id for r in summary.state().get('records',[])),'adopted source in panel state')
    after=summary.state();row=next(r for r in after['records'] if r['id']==source_id)
    check('source is listed and existing active slots are unchanged',row['destination']=='reference' and after['init_version']==before['init_version'] and [(r['id'],r['destination']) for r in after['records'] if r['id']!=source_id]==[(r['id'],r['destination']) for r in before['records']])
    check('receipt preview contains metadata without event bodies','ARCHIVE_BODY_SENTINEL' not in window.text.get('1.0','end'))
    window.preview();until(lambda:window.pending is None,'duplicate adoption preview')
    check('duplicate preview offers inspection rather than another adoption',not window.preview_result['can_apply'] and window.preview_result['prior']['status']=='registered' and str(window.apply_button['state'])=='disabled')
    window.destroy();window=summary.archive_adoption_dialog();window.source_id.set(source_id);window.inspect();until(lambda:window.pending is None,'reopened adoption inspection')
    check('reopened dialog can inspect stable source ID',window.last_result['success'] and window.last_result['archive_adoption']['status']=='registered')
    window.path.set(str(path));window.preview();pending=window.pending;window.destroy()
    check('closing does not cancel admitted command and preserves receipt identity',pending in summary.status.get() and 'may still' in summary.status.get())
    until(lambda:summary.pending_request is None,'closed adoption receipt')
    return dict(checks=checks,count=len(checks),hidden_synthetic_fixture=True,native_tested=False)


def check_attachment_controls(app,work,pump,until):
    from aurora_summary_context import SummaryWorkspace
    from unittest.mock import patch
    checks=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)
    summary=app.switchboard.summary_panel
    row=next(r for r in summary.state()['records'] if r['kind']=='transcript_reference');sid=row['id']
    original=SummaryWorkspace(work/'aurora_context').read(sid)
    window=summary.attachment_dialog(sid)
    check('attachment dialog opens without submission and is reusable',window.pending is None and summary.attachment_dialog() is window)
    named=next(label for label,identity in window.source_choices.items() if identity==sid)
    window.source_id.set(named)
    check('named selection resolves exact source identity in Source details',window.options()['source_id']==sid and ('ID: '+sid) in window.source_details.get('1.0','end'))
    window.source_id.set(sid)
    check('exact source ID remains accepted',window.options()['source_id']==sid)
    window.receive_receipt({});check('unsolicited receipt is ignored',window.last_result is None)
    window.mode.set('excerpt');window.offset.set('bad');window.preview()
    check('invalid excerpt does not queue a command',window.pending is None and window.preview_result is None)
    window.offset.set('0');window.mode.set('pointer')
    with patch.object(app,'_get_control_panel_settings_snapshot',return_value=({'runtime':{'running':False},'state':{'age_seconds':0}},{})):
        window.preview()
    check('current inactive authority rejects preview',window.pending is None and 'Runtime inactive' in window.status.get())
    app.switchboard._fresh=False
    window.preview();request=window.pending
    check('preview uses normal command bridge',bool(request))
    check('current authority overrides hidden stale view flag',app.switchboard._fresh and bool(request))
    window.receive_receipt({'request_id':'foreign'});check('foreign receipt cannot finish preview',window.pending==request)
    until(lambda:window.pending is None,'attachment pointer preview')
    check('pointer preview omits historical bodies and enables apply',window.preview_result and 'ARCHIVE_BODY_SENTINEL' not in window.last_result['text'] and str(window.apply_button['state'])=='normal')
    check('model text is separate from full receipt identity',window.text.get('1.0','end').startswith('Pointer → pinned') and request in window.evidence.get('1.0','end') and 'preview_hash' in window.evidence.get('1.0','end'))
    window.destination.set('system');check('destination edit invalidates preview',window.preview_result is None and str(window.apply_button['state'])=='disabled' and 'previous preview' in window.status.get())
    window.destination.set('pinned');window.preview();until(lambda:window.pending is None,'attachment repreview')
    window.apply();until(lambda:window.pending is None,'attachment apply')
    check('explicit apply confirms publication',window.last_result['success'] and window.last_result['effect_status']=='applied')
    check('successful application has clear model-text feedback','Attachment applied successfully.' in window.text.get('1.0','end'))
    until(lambda:any(r['id']==sid and r.get('attachment_view',{}).get('mode')=='pointer' and r['destination']=='pinned' for r in summary.state()['records']),'attachment projection state')
    check('original source remains exact',SummaryWorkspace(work/'aurora_context').read(sid)==original)
    window.mode.set('full');window.preview();until(lambda:window.pending is None,'full attachment preview')
    check('full preview shows selected body with explicit omission counts','ARCHIVE_BODY_SENTINEL' in window.last_result['text'] and window.preview_result['preview_text_omitted']==0)
    summary.run('CONTEXT_SOURCE',op='create',text='Changed workspace after attachment preview',label='Stale attachment fixture')
    until(lambda:summary.pending_request is None,'fixture changes attachment version')
    window.apply();until(lambda:window.pending is None,'stale attachment rejection')
    check('stale preview rejects instead of applying old draft',not window.last_result['success'] and window.preview_result is None)
    window.mode.set('excerpt');window.length.set('30');window.preview();until(lambda:window.pending is None,'excerpt preview')
    check('excerpt preview names exact range','Selected characters [0, 30)' in window.last_result['text'])
    window.apply();until(lambda:window.pending is None,'excerpt apply')
    check('excerpt explicit application succeeds',window.last_result['success'])
    window.destination.set('reference');window.mode.set('pointer');window.preview();until(lambda:window.pending is None,'reference detach preview')
    window.apply();until(lambda:window.pending is None,'reference detach')
    check('detach preserves record and disables injection',window.last_result['success'] and all(r['id']!=sid for _,r in SummaryWorkspace(work/'aurora_context').attachments()))
    window.destroy();window=summary.attachment_dialog(sid);window.preview();request=window.pending;window.destroy()
    check('close leaves admitted request observable without auto retry',request in summary.status.get())
    until(lambda:summary.pending_request is None,'closed attachment receipt')
    return dict(checks=checks,count=len(checks),hidden_synthetic_fixture=True,native_tested=False)


def check_visible_layout(app, pump):
    from aurora_panel_layout import ui_scale, monitor_work_areas
    scale = ui_scale(app)
    work_area = monitor_work_areas()[0]
    def size(width, height):
        return min(round(width * scale), work_area[2]-work_area[0]-64), min(round(height * scale), work_area[3]-work_area[1]-100)
    app.state("normal")
    pump(.4)  # Wait for the native restore transition before sizing/docking.
    width, height = size(1000, 700)
    app.geometry(f"{width}x{height}+30+30")
    pump()
    app._apply_settings_mode("docked")
    # Sash placement is scheduled after Tk geometry events; wait for the
    # observable layout instead of assuming it settled within 400 ms.
    deadline = time.monotonic() + 3
    while True:
        pump(0.1)
        widths = {"settings": app.settings_view.winfo_width(), "workspace": app.workspace_frame.winfo_width()}
        if (widths["settings"] >= 390 and widths["workspace"] >= 400) or time.monotonic() >= deadline:
            break
    assert widths["settings"] >= 390 and widths["workspace"] >= 400, {
        **widths, "root": app.geometry(), "mode": app.settings_mode, "panes": app.content_panes.panes(),
        "content": (app.content_panes.winfo_width(), app.content_panes.winfo_height()),
        "header": (app.header_frame.winfo_width(), app.header_frame.winfo_height()),
        "status": (app.runtime_status_frame.winfo_width(), app.runtime_status_frame.winfo_height()),
        "actions": (app.runtime_actions.winfo_width(), app.runtime_actions.winfo_height()),
        "detail": (app.runtime_status_detail.winfo_width(), app.runtime_status_detail.winfo_height()),
        "sash_pending": str(app._sash_after_id)}
    for _ in range(3):
        app._apply_settings_mode("hidden")
        pump(.06)
        app._apply_settings_mode("docked")
        pump(.2)
        assert app.settings_view.winfo_width() >= 390 and app.workspace_frame.winfo_width() >= 400
    app._apply_settings_mode("expanded")
    pump()
    assert len(app.content_panes.panes()) == 1 and app.settings_view.winfo_width() > 900
    app.settings_filter_var.set("episodic")
    pump()
    visible_sections = [section.title for section in app.settings_sections if section.winfo_ismapped()]
    assert "Episodic Memory" in visible_sections, visible_sections
    assert len(visible_sections) < len(app.settings_sections)
    app._expand_all_settings(False)
    pump()
    assert all(not section.expanded for section in app.settings_sections)
    app._expand_all_settings(True)
    app.settings_filter_var.set("")
    app.show_tab("Dashboard")
    pump()
    print("Checking drafts and settings transactions", flush=True)
    assert app.settings_mode == "hidden"

    sizes = []
    views = []
    header_sizes = []
    for index, (width, height) in enumerate((size(900, 640), size(1180, 760))):
        app.geometry(f"{width}x{height}+30+30")
        pump()
        app.compact_header_var.set(False)
        app._apply_header_layout()
        pump(.2)
        expanded_height = app.header_frame.winfo_height()
        expanded_workspace = app.content_panes.winfo_height()
        assert app.header_utilities.winfo_ismapped() and app.header_reset_button.winfo_ismapped()
        app.compact_header_var.set(True)
        app._apply_header_layout()
        pump(.2)
        compact_height = app.header_frame.winfo_height()
        assert compact_height < expanded_height, (compact_height, expanded_height, width)
        assert app.content_panes.winfo_height() > expanded_workspace
        assert not app.header_utilities.winfo_ismapped() and not app.header_reset_button.winfo_ismapped()
        assert app.header_options_button.winfo_ismapped()
        assert not app.refresh_health_label.winfo_ismapped(), "Empty refresh status wastes a header row"
        header_sizes.append({"width": width, "compact": compact_height, "expanded": expanded_height,
                             "workspace_gain": app.content_panes.winfo_height() - expanded_workspace})
        for name, page in app.page_views.items():
            assert app.show_tab(name), name
            deadline = time.monotonic() + 2
            while not (page.canvas.winfo_ismapped() and page.vertical.winfo_ismapped()) and time.monotonic() < deadline:
                pump(0.05)
            assert page.canvas.winfo_ismapped() and page.vertical.winfo_ismapped(), (name, app._get_active_tab_name(), app.state())
            assert app.runtime_shutdown_button.winfo_ismapped(), name
            assert app.runtime_shutdown_button.winfo_rooty() < page.canvas.winfo_rooty(), name
            for button in (app.signin_buttons.sign_in, app.signin_buttons.openai):
                assert button.winfo_ismapped(), "Sign-in entry point hidden"
                assert button.winfo_rootx() + button.winfo_width() <= app.winfo_rootx() + app.winfo_width(), "Sign-in button clipped"
            if name == "Dashboard":
                assert page.inner.winfo_width() <= page.canvas.winfo_width() + 1
                for card in app.dashboard_cards:
                    assert card.winfo_x()+card.winfo_width() <= card.master.winfo_width()+1, "Dashboard card overflow"
            if name == "The Switchboard":
                board = app.switchboard
                for level in ("Overview", "Groups", "Functions"):
                    board.level.set(level)
                    board.draw_flow(force=True)
                    pump()
                    for tag, box, items in board._flow_boxes:
                        for item in items:
                            bounds = board.graph.bbox(item)
                            assert bounds[0] >= box[0] and bounds[2] <= box[2], (level, tag, "text width", box, bounds)
                            assert bounds[1] >= box[1] and bounds[3] <= box[3], (level, tag, "text height", box, bounds)
                    boxes = [box for _tag, box, _items in board._flow_boxes]
                    for i, a in enumerate(boxes):
                        for b in boxes[i+1:]:
                            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], (level, "overlapping cards", a, b)
                board.level.set("Overview")
                board.draw_flow(force=True)
            if name == "Conversation":
                assert app.conversation_navigator.winfo_height() >= round(170 * scale), "Conversation was squeezed below its readable minimum"
                # On short/high-DPI displays, preserve readable messages and let
                # the page scroll to the composer instead of crushing the chat.
                page.canvas.yview_moveto(1)
                pump()
                assert app.conversation_send_button.winfo_rooty() >= page.canvas.winfo_rooty(), "Composer scrolled above the page"
                assert app.conversation_send_button.winfo_rooty() + app.conversation_send_button.winfo_height() <= page.canvas.winfo_rooty() + page.canvas.winfo_height(), "Composer is not reachable by scrolling"
                page.canvas.yview_moveto(0)
                pump()
            if index == 0:
                views.append(name)
        sizes.append({"width": app.winfo_width(), "height": app.winfo_height()})
    assert set(views) == set(app.page_views)
    app.toggle_maximized()
    pump()
    assert app.state() == "zoomed", app.state()
    app.toggle_maximized()
    pump()
    assert app.state() == "normal"
    assert app.winfo_width() == size(1180, 760)[0], app.winfo_width()
    app._header_layout_proof = header_sizes
    return sizes


def check_dashboard_refresh_stability(app, pump, hidden=False):
    """Alternating synthetic snapshots exercise real Tk, without native input/capture."""
    import copy
    from tkinter import font as tkfont
    from unittest.mock import patch
    import aurora2_control_panel as panel
    # Do not let periodic runtime exports replace this controlled UI dataset.
    if app._refresh_after_id is not None:
        app.after_cancel(app._refresh_after_id)
        app._refresh_after_id = None
    geometry = app.geometry()
    try:
        fixture = copy.deepcopy(app.dashboard_snapshot)
        rows = [{"kind": "command_receipt", "timestamp": f"2026-11-04T12:00:{i:02d}-08:00",
                 "request_id": f"fixture-receipt-{i}-" + "long-identifier-" * 12,
                 "client_id": "offline-dashboard-fixture", "command_name": "SET_NEXT_INFERENCE_CONFIGURATION",
                 "status": "completed", "delivery_status": "duplicate_suppressed", "terminal": True,
                 "detail": "Sanitized synthetic lifecycle metadata. " * 20} for i in range(12)]
        fixture["events"]["rows"] = rows
        with patch.object(panel, "build_operator_dashboard", side_effect=lambda *_args, **_kw: copy.deepcopy(fixture)):
            app.refresh_dashboard()
            pump()
            tree = app.dashboard_events_tree
            identifiers = tree.get_children()
            selected = identifiers[6]
            tree.selection_set(selected)
            tree.focus(selected)
            tree.yview_moveto(.25)
            tree.xview_moveto(.3)
            pump()
            initial_x, initial_y = tree.xview()[0], tree.yview()[0]
            def children(widget):
                return 1 + sum(children(child) for child in widget.winfo_children())
            widget_count = children(app)
            for index in range(36):
                fixture["observed_at"] = f"synthetic refresh {index}"
                fixture["models"]["text"] = "fixture-primary-with-a-long-model-identifier" if index % 2 else "fixture-short"
                rows[6]["status"] = "uncertain" if index % 2 else "completed"
                rows[6]["detail"] = "No automatic replay. " * (50 if index % 2 else 2)
                app.refresh_dashboard()
                pump(.025)
                assert tree.get_children() == identifiers, "Receipt rows were recreated/reordered"
                assert tree.selection() == (selected,) and tree.focus() == selected
                if index < 6:
                    assert abs(tree.xview()[0] - initial_x) < .01
                    assert abs(tree.yview()[0] - initial_y) < .01
                assert rows[6]["status"] == tree.item(selected, "values")[2]
                assert app.dashboard_text.get("1.0", "end-1c") == app.dashboard_popout_text.get("1.0", "end-1c")
                if index in (7, 19, 31) and not hidden:
                    app.show_tab("Conversation")
                    pump(.06)
                    app.show_tab("Dashboard")
                    app.compact_header_var.set(not app.compact_header_var.get())
                    app._apply_header_layout()
                    pump(.12)
            assert children(app) == widget_count, "Refresh accumulated widgets"
            app._show_dashboard_receipt()
            assert rows[6]["request_id"] in app.dashboard_receipt_text.get("1.0", "end-1c")
            app.open_dashboard_receipt()
            if hidden:
                app.dashboard_receipt_window.withdraw()
            pump()
            pending = [app.dashboard_receipt_window]
            content = []
            while pending:
                widget = pending.pop()
                pending.extend(widget.winfo_children())
                if widget.winfo_class() == "Text":
                    content.append(widget.get("1.0", "end-1c"))
            assert any(rows[6]["request_id"] in value and rows[6]["detail"] in value for value in content)
            app.dashboard_receipt_window.destroy()
            assert tree.bind("<Return>") and tree.bind("<Double-Button-1>")
            if not hidden:
                # Reveal the table inside the scrolling page for a real row bbox.
                page = app.page_views["Dashboard"]
                page.canvas.yview_moveto(0)
                tree.see(selected)
                pump()
                bbox = tree.bbox(selected)
                line_height = tkfont.nametofont("TkDefaultFont").metrics("linespace")
                assert bbox and bbox[3] >= line_height, (bbox, line_height)
            # Same request/client may have multiple distinct receipts. Keep them
            # separate, and clear a selection when its exact receipt leaves view.
            fixture["events"]["rows"] = [rows[0], rows[0], {}, {}]
            app.refresh_dashboard()
            pump()
            assert len(tree.get_children()) == 4 and not tree.selection()
            assert "Select a receipt" in app.dashboard_receipt_text.get("1.0", "end-1c")
            fixture["events"]["rows"] = []
            app.refresh_dashboard()
            assert not tree.get_children()
        return {"updates": 36, "selection_focus_scroll_preserved": True, "stable_row_ids": True,
                "no_widget_accumulation": True, "long_identifiers_and_detail_inspectable": True,
                "duplicate_and_missing_identity_rows": True, "empty_list_clears_selection": True,
                "scaled_row_height_checked": not hidden,
                "scope": "Synthetic Tk refresh/geometry checks, not live-turn or mixed-DPI pixel qualification"}
    finally:
        app.compact_header_var.set(True)
        app._apply_header_layout()
        app.geometry(geometry)
        app.refresh_dashboard(app.state_cache)
        app._refresh_after_id = app.after(250, app.refresh_loop)



def check_execution_inspector(app):
    """Hidden Tk interaction against synthetic controller evidence; no display claim."""
    import copy
    from unittest.mock import patch
    from test_aurora_execution_inspector import fixture_state
    from aurora_execution_inspector import ExecutionInspector
    original = app.state_cache
    checks = []
    def check(label, condition):
        assert condition, label
        checks.append(label)
    with patch.object(ExecutionInspector, 'deiconify', lambda self: None), patch.object(ExecutionInspector, 'lift', lambda self: None):
        try:
            app.state_cache = fixture_state()
            window = app.open_execution_inspector()
            check('dashboard entry opens frozen inspector', window.snapshot['available'] and len(window.tree.get_children()) == 5)
            check('same window reused without replacing snapshot', app.open_execution_inspector() is window)
            check('stale source explicitly labeled', 'stale' in window.summary.get().lower())
            frozen = copy.deepcopy(window.snapshot)
            for collection in ('commands', 'requests', 'events'):
                window.collection.set(collection); window.render()
                check(collection + ' selection shows read-only details', window.tree.selection() and str(window.details['state']) == 'disabled' and '"task_id"' in window.details.get('1.0', 'end'))
            window.collection.set('commands'); window.render()
            iid = window.tree.get_children()[0]
            window.tree.selection_set(iid); window.select()
            check('receipt and requested versus returned models visible', all(text in window.details.get('1.0', 'end') for text in ('receipt1', 'fixture-requested', 'fixture-returned')))
            app.state_cache = fixture_state()
            check('new task does not change frozen selection', window.snapshot == frozen and window.tree.selection() == (iid,))
            window.refresh_button.invoke()
            check('explicit load replaces whole task', window.snapshot['task']['task_id'] != frozen['task']['task_id'])
            # Event sequence numbers repeat across tasks; old selections must not become new events implicitly.
            check('new task select remains within new snapshot', window.snapshot['task']['task_id'] in window.details.get('1.0', 'end'))
            class PendingCheck:
                def __init__(self, *args): self.cancelled = False
                def poll(self): return None
                def cancel(self):
                    self.cancelled = True
                    return {'status': 'cancelled'}
            with patch('aurora_execution_inspector.ArtifactCheck', PendingCheck):
                window.collection.set('requests'); window.render()
                window.artifact_button.invoke()
                owned_check = window.artifact_check
                check('file check starts only by explicit request selection', owned_check is not None and window.artifact_job is not None)
                window.collection.set('events'); window.render()
                check('selection change does not retarget in-flight check', window.artifact_check is owned_check)
                window.artifact_button.invoke()
                check('cancel check clears owned callback and checker', owned_check.cancelled and window.artifact_job is None and window.artifact_check is None)
                window.collection.set('requests'); window.render()
                window.artifact_button.invoke()
                owned_check = window.artifact_check
                window.refresh_button.invoke()
                check('load latest cancels old check and clears results', owned_check.cancelled and not window.artifact_results and window.artifact_job is None)
            app.state_cache = {}
            window.refresh_button.invoke()
            check('legacy empty state clears previous evidence', not window.tree.get_children() and 'Legacy' in window.details.get('1.0', 'end'))
            window.destroy()
            window = app.open_execution_inspector()
            check('destroy and reopen works', window.winfo_exists())
            window.destroy()
        finally:
            app.state_cache = original
            retained = getattr(app, 'execution_inspector', None)
            if retained is not None and retained.winfo_exists(): retained.destroy()
    return dict(checks=checks, check_count=len(checks), displayed_layout_qualified=False, owned_checker_cleaned=True)


def check_open_workspace(app,pump,until,snapshot,command,work):
    from aurora_panel_layout import save_layout_preferences,load_layout_preferences
    from aurora_command_catalog import build_command_catalog
    checks=[]
    def check(name,value):
        assert value,name
        checks.append(name)
    workspace=app.open_workspace;nav=app.conversation_navigator
    original_views=set(app.page_views)
    before=snapshot()['settings']['version']
    primary=app.agent_controls.variables['model.text']
    composer=app.conversation_composer
    composer.delete('1.0','end');composer.insert('1.0','Unsent workspace fixture draft')
    summary=app.switchboard.summary_panel
    summary.project_only.set(False);summary.update_state()
    source_ids=summary.tree.get_children()[:1];summary.tree.selection_set(source_ids)
    summary.destination.set('pinned')
    app.agent_controls.variables['scheduler.heartbeat_seconds'].set('14.5')
    for mode in ('open','legacy','open'):
        workspace.set_layout(mode);pump(.15)
        check('composer retained '+mode,composer.get('1.0','end-1c')=='Unsent workspace fixture draft')
        check('same model setting object '+mode,primary is app.agent_controls.variables['model.text'])
        check('agent draft retained '+mode,app.agent_controls.variables['scheduler.heartbeat_seconds'].get()=='14.5')
        check('source draft and selection retained '+mode,summary.destination.get()=='pinned' and summary.tree.selection()==source_ids)
    check('layout does not mutate runtime settings',snapshot()['settings']['version']==before)
    check('all capability rows preserved',app.switchboard.rows==build_command_catalog(work)['commands'] and set(app.page_views)==original_views)
    check('legacy navigation fully hidden',not app.legacy_navigation.winfo_manager())
    check('agent section no longer on main surface',not app.agent_controls.winfo_manager())
    check('conversation toolbar moved off main surface',not app.conversation_tools.winfo_manager())
    check('filters moved off main surface',not nav.filter_host.winfo_manager())
    for kind in ('Agent','View','Message','Sources','Settings','Horizons'):
        workspace.show_inspector(kind);pump(.1)
        check(kind+' inspector selected',workspace.inspector_kind==kind)
        if kind=='View':check('view uses original filter widget',nav.filter_host.pack_info()['in']==workspace.scroll.inner)
        if kind=='Sources':
            check('source tools use side inspector',all(w.pack_info()['in']==workspace.scroll.inner for w in summary.visible_workspace_tools()))
            visited=set();draft=summary.destination.get();selected=summary.tree.selection()
            for group in summary.tool_groups:
                summary.choose_tool_group(group);pump(.06)
                shown=set(summary.visible_workspace_tools())
                check('source group visibility '+group,all(bool(w.winfo_manager())==(w in shown) for w in summary.workspace_tools))
                if group!='All controls':visited.update(label for label,widget in summary.tool_actions.items() if widget not in summary.tool_bar.hidden_items and summary.tool_bar in shown)
            check('grouped source actions retain full capability parity',visited==set(summary.tool_actions))
            check('source group changes preserve selection and drafts',summary.destination.get()==draft and summary.tree.selection()==selected)
            summary.choose_tool_group('Browse')
        workspace.close_inspector();pump(.1)
        check(kind+' closes without header stub',workspace.inspector_kind is None and str(workspace.inspector) not in app.content_panes.panes())
    check('context table remains in workspace',app.switchboard.summary_panel.pack_info()['in']==workspace.context_host)
    app.show_tab('Context');summary.signature=None;summary.tree.delete(*summary.tree.get_children())
    app.render_state()
    check('Context refreshes sources without Switchboard visit',bool(summary.tree.get_children()))
    app.show_tab('The Switchboard');app.switchboard.jump(app.switchboard.summary_panel)
    check('switchboard context shortcut reaches moved workspace',app._get_active_tab_name()=='Context')
    workspace.show_inspector('Settings')
    from types import SimpleNamespace
    workspace.escape_inspector(SimpleNamespace(widget=app))
    check('Escape fully closes inspector',workspace.inspector_kind is None)
    workspace.show_inspector('Settings')
    old=snapshot()['scheduler']['heartbeat_seconds']
    value=17.0 if old!=17.0 else 18.0
    for operation in ('preview','apply','rollback'):
        if operation=='rollback':request=app._submit_settings_transaction(operation,rollback_handle=app.settings_transaction_last_rollback_handle)
        else:request=app._submit_settings_transaction(operation,changes=[{'key':'scheduler.heartbeat_seconds','value':value}])
        check('submitted '+operation,request is not None)
        workspace.close_inspector();workspace.set_layout('legacy');workspace.set_layout('open')
        until(lambda:app.settings_transaction_pending is None,'workspace '+operation)
        check('receipt survives layout change '+operation,app.settings_transaction_last_receipt['status']=={'preview':'previewed','apply':'applied','rollback':'rolled_back'}[operation])
        until(lambda:snapshot()['scheduler']['heartbeat_seconds']==(value if operation=='apply' else old),'workspace effective '+operation)
        check('layout transactions keep inference paused '+operation,not snapshot()['modes']['live'])
    workspace.show_inspector('Agent');workspace._narrow=True;workspace.rebuild_panes()
    check('narrow inspector occupies available pane',list(app.content_panes.panes())==[str(workspace.inspector)])
    workspace.navigate('All tools')
    check('narrow navigation returns to workspace',workspace.inspector_kind is None and list(app.content_panes.panes())==[str(app.workspace_frame)])
    workspace._narrow=False;workspace.rebuild_panes()
    workspace.tool_query.set('recovery');pump(.1)
    shown=[name for name,button in workspace.directory_buttons if button not in workspace.directory.hidden_items]
    check('tool directory search',shown==['Recovery'])
    workspace.tool_query.set('');pump(.1)
    from aurora_workspace import tool_names
    check('full directory restored',
          {name for name,button in workspace.directory_buttons if button not in workspace.directory.hidden_items}
          == set(tool_names(app.page_views)))
    app.show_tab('Conversation');nav.preferences['workspace_mini_visible']=False;nav.set_workspace_mode(True)
    check('hidden mini has no collapsed stub',not nav.mini.winfo_manager())
    workspace.toggle_mini();check('mini viewer can be restored',nav.mini.winfo_manager()=='grid')
    nav.detach();nav.popout.withdraw()
    nav.dock('right')
    check('mini popout closing redocks visibly',nav.mini.winfo_manager()=='grid' and nav.popout is None)
    nav.toggle_collapse();check('workspace collapse fully hides mini',not nav.mini.winfo_manager())
    workspace.toggle_mini()
    workspace.toggle_mini();check('mini viewer fully hides again',not nav.mini.winfo_manager())
    save_layout_preferences(work/'workspace-options.json',app.ui_preferences)
    check('layout choice persists',load_layout_preferences(work/'workspace-options.json')['workspace_layout']=='open')
    workspace.set_layout('legacy');pump(.15)
    check('legacy summary restored',app.switchboard.summary_panel.pack_info()['in']==app.switchboard)
    check('legacy toolbar restored',app.conversation_tools.grid_info()['in']==app.page_views['Conversation'].inner)
    check('legacy filters restored',nav.filter_host.pack_info()['in']==nav.main)
    check('legacy agent accordion restored',bool(app.agent_controls.heading.winfo_manager()))
    summary.set_expanded(False)
    app.agent_controls.workspace_sections[0].set_expanded(True)
    workspace.set_layout('open');workspace.set_layout('legacy')
    check('legacy collapsed source section survives round trip',not summary.expanded and not summary.body.winfo_manager())
    check('legacy task disclosure survives round trip',app.agent_controls.workspace_sections[0].expanded)
    summary.set_workspace_mode(False,workspace.context_host)
    check('legacy-only source layout preserves collapse',not summary.expanded and not summary.body.winfo_manager())
    app._apply_settings_mode('docked')
    workspace.set_layout('open');pump(.15)
    save_layout_preferences(work/'workspace-options.json',app.ui_preferences)
    check('legacy settings mode saved independently',load_layout_preferences(work/'workspace-options.json')['legacy_settings_mode']=='docked')
    workspace.set_layout('legacy')
    check('legacy settings dock restored',app.settings_mode=='docked')
    workspace.set_layout('open');pump(.15)
    check_horizon_inspector(app,work,pump,until,command,check)
    composer.delete('1.0','end')
    return {'checks':checks,'check_count':len(checks),'displayed_layout_qualified':False,'native_input_calls':0,'real_api_calls':0}


def check_horizon_inspector(app,work,pump,until,command,check):
    from aurora_horizon_preview_panel import open_horizon_preview,observed_state_signature
    from types import SimpleNamespace
    workspace=app.open_workspace
    command('UPDATE_PINNED_IMMEDIATE("Inspector fixture unknown")')
    app.refresh_now();pane=open_horizon_preview(app)
    check('horizon inspector does not automatically queue reads',pane.client.pending is None and pane.page is None)
    pane.refresh();until(lambda:pane.page is not None and pane.client.pending is None,'horizon preview exact receipt')
    check('horizon preview is read only and has source versions',pane.page['read_only'] and not pane.page['apply_supported'] and bool(pane.page['source_version']))
    check('horizon summary displays unknowns and policy','unknown writers' in pane.summary.get('1.0','end') and 'Effective refresh' in pane.summary.get('1.0','end'))
    check('horizon exact receipt exposes advisory preservation review without apply',pane.page['preservation_review']['apply_supported'] is False and 'Preservation review:' in pane.summary.get('1.0','end'))
    check('horizon detail preserves shortened-text disclosure','shortened:' in pane.detail.get('1.0','end'))
    check('horizon preview text widgets read only',str(pane.summary['state'])=='disabled' and str(pane.detail['state'])=='disabled')
    pane.view.set('short');pane.scope_changed()
    check('horizon scope change disables paging and requires refresh',pane.stale and str(pane.next['state'])=='disabled')
    pane.refresh();until(lambda:pane.page['view']=='short' and pane.client.pending is None,'short horizon receipt')
    check('horizon empty page explicitly explained','No rows' in pane.detail.get('1.0','end') if not pane.page['entries'] else True)
    # Command receipts, state publication and the inspector's timer are separate
    # channels. Observe the changed export before checking its scheduled UI effect.
    before_change=observed_state_signature(app.state_cache or {})
    command('UPDATE_PINNED_IMMEDIATE("Changed while preview open")');app.refresh_now()
    until(lambda:observed_state_signature(app.state_cache or {})!=before_change,'horizon changed export observed')
    until(lambda:pane.stale and 'Stale' in pane.status.get(),'horizon stale indicator after observed change')
    check('horizon observed memory change marks historical snapshot stale',pane.stale and 'Stale' in pane.status.get())
    # Establish identities only through the existing explicit command. The new
    # read-only window must never do this mutation as an opening/load side effect.
    command('SHOW_HORIZON_ENTRIES(immediate,0,200)');app.refresh_now()
    pane.view.set('immediate')
    draft=pane.open_draft();app.horizon_draft_window.withdraw();pump(.1)
    check('draft window opens without a queued read or identity mutation',draft.choices is None and draft.client.pending is None)
    draft.load();until(lambda:draft.choices is not None and draft.client.pending is None,'complete horizon choices')
    check('draft loads full scope with explicit unset choices',not draft.choices.preview['omitted_after'] and all(x is None for x in draft.choices.actions))
    check('draft build disabled until choices are complete',str(draft.build_button['state'])=='disabled')
    initial=draft.choices.preview
    draft.select_all();draft.choose(True)
    incoming=[str(i) for i,row in enumerate(draft.choices.rows) if row['kind']=='incoming']
    if incoming:draft.tree.selection_set(incoming);draft.choose(False)
    for value in draft.acknowledgements.values():value.set(True)
    draft.changed();draft.build();until(lambda:draft.page is not None and draft.client.pending is None,'exact read-only draft receipt')
    check('draft shared receipt confirms no apply or persisted draft',draft.page['read_only'] and not draft.page['apply_supported'] and not draft.page['draft_persisted'])
    check('draft includes only explicitly retained existing identities',all(row['entry_id'] and row['kind']=='retained' for row in draft.page['entries']))
    check('draft GUI shows source omission and historical limits','source cap omitted' in draft.output.get('1.0','end') and 'Historical read-only' in draft.status.get())
    old=draft.choices;draft.load();until(lambda:draft.choices is not old and draft.client.pending is None,'unchanged choices reload')
    check('read-only build leaves snapshot and choices unchanged',draft.choices.preview==initial and all(a is not None for a in draft.choices.actions))
    app.horizon_draft_window.destroy();pump(.1)
    check('draft close cleans observer and focus resources',not draft.active and draft._after is None and draft.scroll.focus_binding is None)
    workspace._narrow=True;workspace.rebuild_panes()
    check('horizon narrow inspector occupies available pane',list(app.content_panes.panes())==[str(workspace.inspector)])
    workspace.escape_inspector(SimpleNamespace(widget=app));pump(.1)
    check('horizon Escape cancels owned observer timer',not pane.active and pane._after is None and workspace.inspector_kind is None)
    workspace._narrow=False;workspace.set_layout('legacy')
    legacy=open_horizon_preview(app);app.horizon_preview_window.withdraw();pump(.1)
    check('horizon legacy window preserves layout and sends nothing',not workspace.enabled and legacy.page is None and legacy.client.pending is None)
    app.horizon_preview_window.destroy();pump(.1)
    check('horizon legacy close cleans observer timer',legacy._after is None and not legacy.active)
    workspace.set_layout('open');workspace.show_inspector('Horizons')
    pane.refresh();workspace.close_inspector()
    check('horizon close while pending drops local wait without resend',pane.client.pending is None and pane._after is None)


def check_panel(work, interactive=False, hidden=False, group=None):
    ledger = GroupLedger(work / 'panel-groups.json', resolve_group(group))
    try:
        with SmokeWatchdog(float(os.getenv('AURORA_SMOKE_DIAGNOSTIC_SECONDS', '25'))) as watchdog:
            result = _check_panel(work, interactive, hidden, watchdog, ledger)
        result['diagnostics'] = watchdog.snapshot()
        assert not result['diagnostics']['error'], result['diagnostics']
        result['groups'] = ledger.snapshot()
        if result['groups']['status'] != 'passed':
            raise RuntimeError('Selected panel group did not finish')
        (work / 'panel-proof.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result
    except BaseException as error:
        ledger.fail(error)
        raise


def _check_panel(work, interactive, hidden, watchdog, ledger):
    ledger.begin('setup')
    os.chdir(work)
    sys.path.insert(0, str(work))
    import aurora2_control_panel as panel
    from aurora_control_plane import read_jsonl_from
    from aurora_panel_layout import monitor_work_areas

    initial_layout=os.getenv('AURORA_PANEL_SMOKE_INITIAL_LAYOUT','open')
    if hidden:
        panel.save_layout_preferences(panel.LAYOUT_PATH, {"maximized": False,"workspace_layout":initial_layout,
            "legacy_settings_mode":"docked" if initial_layout=='legacy' else 'hidden'})
    panel.write_pid_file(panel.CONTROL_PANEL_PID_PATH, os.getpid())
    app = panel.AuroraControlPanel()
    assert app.open_workspace.enabled==(initial_layout=='open'), 'Saved/default layout should be restored'
    if initial_layout=='legacy':assert app.settings_mode=='docked','Saved legacy settings should be restored'
    app.open_workspace.set_layout('legacy')
    assert app.title() == 'Aurora 2 Control Panel · Preview 450 (2026-12-30)'
    import aurora_chatgpt_panel as connection_panel
    # Both native and programmatic QA can click sign-in without opening a real
    # authentication page, reading credentials or changing a saved account.
    class FixtureAuth:
        calls = []
        connected = False
        def status(self):
            time.sleep(.05)
            return {"active": "fixture-account" if self.connected else "", "accounts": [
                {"id": "fixture-account", "email": "offline fixture", "connected": True, "plan_enabled": True}
            ] if self.connected else []}
        def login(self, account_id=None, *, cancel, notify):
            self.calls.append(account_id)
            notify("Offline sign-in fixture; no browser, credentials or provider request.")
            if cancel.wait(.25):
                raise connection_panel.ChatGPTAuthError("Fixture sign-in canceled.")
            type(self).connected = True
            return "fixture-account"
    connection_panel.ChatGPTAuth = FixtureAuth
    if hidden:
        app.withdraw()
    app.title("Aurora 2 - isolated GUI validation")
    errors = []
    app.report_callback_exception = lambda kind, value, trace: errors.append(f"{kind.__name__}: {value}")
    def unexpected_dialog(title, message, **_kwargs):
        raise AssertionError(f"Unexpected modal {title}: {message}")
    panel.messagebox.showerror = panel.messagebox.showinfo = panel.messagebox.askyesno = unexpected_dialog
    if hidden:
        app._open_settings_text_dialog = lambda title, text: None

    def pump(seconds=0.12):
        until = time.monotonic() + seconds
        while time.monotonic() < until and not app._closing:
            app.update()
            time.sleep(0.01)
        assert not errors, errors

    def until(predicate, label, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pump()
            if predicate():
                return
        raise AssertionError(f"Timed out: {label}; {app._last_refresh_perf}; {app.settings_transaction_status_var.get()}")

    def snapshot():
        # A Windows replace can briefly deny a concurrent reader. Production
        # refresh already retries; keep the fixture's direct assertions bounded.
        for attempt in range(5):
            try:
                return json.loads(panel.STATE_PATH.read_text(encoding="utf-8-sig"))
            except (PermissionError, FileNotFoundError, json.JSONDecodeError):
                if attempt == 4:
                    raise
                pump(.03)

    def receipt(request_id):
        rows, _ = read_jsonl_from(panel.CMD_LOG_PATH)
        return next((row for row in reversed(rows) if row.get("request_id") == request_id
                     and row.get("event") == "command_result"), None)

    def command(text):
        record = app.send_raw(text)
        until(lambda: receipt(record["request_id"]), text)
        result = receipt(record["request_id"])
        assert result["status"] == "processed", result
        return {"request_id": record["request_id"], "status": result["status"], "command": text}

    try:
        print("Checking layout and navigation" if not hidden else "Hidden Tk: skipping displayed-layout assertions", flush=True)
        until(lambda: app.state_cache.get("settings", {}).get("version"), "fresh settings")
        ledger.finish()
        group = ledger.group
        if group == 'memory-cockpit':
            from offline_memory_cockpit import check_memory_cockpit
            return dict(status='passed', memory_cockpit=ledger.run(group,
                lambda:check_memory_cockpit(app,work,pump,until,snapshot,receipt)),
                callback_errors=errors, hidden_tk=hidden)
        if group == 'annotations':
            from offline_annotation_lifecycle import check_annotations
            return dict(status='passed', annotations=ledger.run(group,
                lambda:check_annotations(app,work,pump,until,snapshot,command)),
                callback_errors=errors, hidden_tk=hidden)
        if group == 'read-attachment':
            from offline_read_attachment_gui import check_handoff,inspect_handoff
            action=inspect_handoff if interactive else check_handoff
            return dict(status='passed',read_attachment=ledger.run(group,lambda:action(app,work,pump,until,snapshot,command)),callback_errors=errors,hidden_tk=hidden)
        if group == 'archive-handoff':
            from offline_archive_read_handoff_gui import check_handoff
            return dict(status='passed',archive_handoff=ledger.run(group,lambda:check_handoff(app,work,pump,until,snapshot,command)),callback_errors=errors,hidden_tk=hidden)
        if group == 'discovery-workflow':
            from offline_discovery_workflow_gui import check_discovery_workflow
            return dict(status='passed',discovery_workflow=ledger.run(group,lambda:check_discovery_workflow(app,work,pump,until,snapshot,command)),callback_errors=errors,hidden_tk=hidden)
        if group == 'selective-read':
            from offline_selective_read_panel import check_full_panel
            return dict(status='passed',selective_read=ledger.run(group,lambda:check_full_panel(app,work,pump,until,snapshot,command)),callback_errors=errors,hidden_tk=hidden)
        if group == 'navigation-inclusion':
            from offline_navigation_inclusion import check_navigation_inclusion
            return dict(status='passed',navigation_inclusion=ledger.run(group,lambda:check_navigation_inclusion(app,work,pump,until,snapshot,command)),callback_errors=errors,hidden_tk=hidden)
        if group == 'workspace':
            return dict(status='passed',open_workspace=ledger.run(group,lambda:check_open_workspace(app,pump,until,snapshot,command,work)),callback_errors=errors,hidden_tk=hidden)
        if group == 'archives':
            browser=ledger.run('transcript-browser',lambda:check_transcript_browser(app,work,pump,until))
            adoption=ledger.run('archive-adoption',lambda:check_archive_adoption_controls(app,work,pump,until))
            attachments=ledger.run('attachments',lambda:check_attachment_controls(app,work,pump,until))
            return dict(status='passed',transcript_browser=browser,archive_adoption=adoption,
                        attachment_views=attachments,callback_errors=errors,hidden_tk=hidden)
        ledger.begin('core')
        ledger.phase('sign-in and navigation')
        assert app._last_refresh_perf.get("consecutive_errors", 0) == 0, app._last_refresh_perf
        assert app._get_active_tab_name() == "Conversation"
        before_auth = snapshot()["modes"]["auth"]
        app.ui_preferences["last_signin_provider"] = "unavailable-future-provider"
        app.signin_buttons.sign_in.invoke()
        app.signin_buttons.sign_in.invoke()  # Coalesce with the pending status read.
        until(lambda: app.ui_preferences.get("last_signin_provider") == "openai", "first provider sign-in")
        assert FixtureAuth.calls == [None], FixtureAuth.calls
        connection = app.chatgpt_connection
        until(lambda: not connection.worker.is_alive(), "auth worker completed")
        connection.close()
        until(lambda: not connection.winfo_exists(), "auth window close")
        app.signin_buttons.openai.invoke()
        until(lambda: len(FixtureAuth.calls) == 2, "explicit OpenAI sign-in")
        assert FixtureAuth.calls[-1] == "fixture-account", "Saved registration not resumed"
        connection = app.chatgpt_connection
        connection.cancel_sign_in()
        until(lambda: not connection.worker.is_alive(), "sign-in cancellation")
        # Reopening a closing-but-existing connection must clear closing, rather
        # than briefly displaying a window its poll loop immediately destroys.
        connection.close()
        same = connection_panel.ChatGPTConnection.open(app)
        assert same is connection and not same.closing
        pump(.2)
        assert same.winfo_exists()
        same.close()
        until(lambda: not same.winfo_exists(), "reopened connection cleanup")
        assert snapshot()["modes"]["auth"] == before_auth, "Sign-in changed runtime billing route"
        assert not snapshot()["modes"]["live"], "Sign-in enabled inference"
        ledger.phase("conversation, minimap and delivery")
        app.conversation_composer.insert("1.0", "Draft survives refresh")
        app.refresh_now()
        assert app.conversation_composer.get("1.0", "end-1c") == "Draft survives refresh"
        from aurora_conversation import build_conversation_snapshot
        visible = {"role": "user", "content": {"type": "text", "text": "visible fixture message"}}
        old = {"role": "user", "content": {"type": "text", "text": "archived fixture message"}}
        app.state_cache["conversation"] = build_conversation_snapshot({"history_store": [old, visible], "recent_prompt_history": [visible]})
        app.render_conversation()
        rendered = app.conversation_text.get("1.0", "end-1c")
        assert "visible fixture message" in rendered and "archived fixture message" not in rendered
        visible.update(role="assistant", model="fixture-model", model_source="provider_reported",
                       timestamp_iso="2026-11-04T15:00:00-08:00", edited_by="model:fixture-editor")
        app.state_cache["conversation"] = build_conversation_snapshot({"history_store": [visible], "recent_prompt_history": [visible]})
        app.render_conversation()
        rendered = app.conversation_text.get("1.0", "end-1c")
        assert "fixture-model" in rendered and "15:00:00" in rendered and "fixture-editor" in rendered
        for variable in (app.conversation_time_var, app.conversation_model_var, app.conversation_edits_var):
            assert variable.get()
            variable.set(False)
        app.render_conversation()
        rendered = app.conversation_text.get("1.0", "end-1c")
        assert "fixture-model" not in rendered and "15:00:00" not in rendered and "fixture-editor" not in rendered
        for variable in (app.conversation_time_var, app.conversation_model_var, app.conversation_edits_var):
            variable.set(True)
        from aurora_conversation import ConversationArchive, ensure_message_ids
        from types import SimpleNamespace
        archive = ConversationArchive()
        messages = [{"role": "assistant", "model": "fixture-model", "timestamp": str(i),
                     "content": {"type": "text", "text": f"Message {i}\n" + "fixture text " * 30}, "Exemption": "Pinned" if i == 2 else "None"}
                    for i in range(32)]
        ensure_message_ids(messages)
        archive.observe(messages)
        messages[2]["content"]["text"] = "edited pinned message"
        messages[2]["edited_by"] = "fixture-model"
        archive.observe(messages)
        archive.observe(messages[1:], reason="removed by DELETE_MSG")
        conversation_fixture = build_conversation_snapshot(
            {"history_store": messages[1:], "recent_prompt_history": messages[-5:]}, archive=archive,
            models={"Primary": "fixture-model", "Review": "fixture-review"},
            decay={"ordinary_enabled": True, "ordinary_minutes": 10, "important_enabled": False})
        # This block intentionally replaces exported history with synthetic rows.
        # A periodic runtime refresh would erase the fixture mid-redock and make
        # an empty canvas look like a navigator failure. Resume before receipt QA.
        if app._refresh_after_id:
            app.after_cancel(app._refresh_after_id)
            app._refresh_after_id = None
        app.state_cache["conversation"] = conversation_fixture
        app.render_conversation()
        nav = app.conversation_navigator
        pump()
        assert len(nav.map_rows) == 32 and len(nav.rows) == 5
        assert "Message 0" not in app.conversation_text.get("1.0", "end-1c")
        assert nav.windows[0]["budget"] is None
        assert nav.canvas.find_withtag("preview_text"), "Readable mini preview is missing"
        assert any("Message" in nav.canvas.itemcget(item, "text") for item in nav.canvas.find_withtag("preview_text"))
        canvas_items = nav.canvas.find_all()
        nav.render(nav.snapshot)
        nav.update_idletasks()
        assert nav.canvas.find_all() == canvas_items, "Unchanged conversation repainted the minimap"
        nav.text.yview_moveto(.3)
        nav.text.tag_add("sel", "2.1", "2.4")
        position_before_metadata = nav.text.yview()[0]
        metadata_fixture = json.loads(json.dumps(conversation_fixture))
        metadata_fixture["decay"]["ordinary_minutes"] = 11
        nav.render(metadata_fixture)
        nav.update_idletasks()
        assert tuple(map(str, nav.text.tag_ranges("sel"))) == ("2.1", "2.4")
        assert abs(nav.text.yview()[0] - position_before_metadata) < .04, "Metadata refresh moved the reader"
        nav.render(conversation_fixture)
        nav.mini_style.set("Compact map (legacy)")
        nav.draw()
        assert not nav.canvas.find_withtag("preview_text")
        nav.mini_style.set("Readable text")
        nav.draw()
        assert nav.canvas.find_withtag("preview_text")
        nav.dock("left")
        nav.toggle_collapse()
        assert nav.collapsed and nav.canvas is None and nav.side == "left"
        nav.toggle_collapse()
        nav.detach()
        if hidden:
            nav.popout.withdraw()
        pump()
        assert nav.popout is not None
        # Exercise the real window-manager close callback: reopen on right.
        nav.popout.tk.call(nav.popout.protocol("WM_DELETE_WINDOW"))
        pump()
        assert nav.popout is None and nav.side == "right" and not nav.collapsed
        app.state_cache["conversation"] = conversation_fixture
        app.render_conversation()
        nav.draw()
        if hidden:
            assert not nav.canvas.find_withtag("viewport"), "Hidden transcript was marked on-screen"
        else:
            nav.text.yview_moveto(1)
            pump()
            nav.draw()
            for _ in range(3):
                nav.dock("right")
                pump()
                viewport_top = nav.canvas.canvasy(0)
                viewport_bottom = nav.canvas.canvasy(nav.canvas.winfo_height())
                assert any(nav.canvas.bbox(item)[3] >= viewport_top and nav.canvas.bbox(item)[1] <= viewport_bottom
                           for item in nav.canvas.find_withtag("viewport")), {
                               "error": "Redocked preview lost the current message", "canvas_height": nav.canvas.winfo_height(),
                               "mini_height": nav.mini.winfo_height(), "text_height": nav.text.winfo_height(),
                               "canvas_view": nav.canvas.yview(), "text_view": nav.text.yview(),
                               "visible_ids": list(nav._preview_visible_ids or []),
                               "map_count": len(nav.map_rows), "row_count": len(nav.rows),
                               "preview_geometry": nav._preview_geometry,
                               "viewport": [viewport_top, viewport_bottom],
                               "marks": [nav.canvas.bbox(item) for item in nav.canvas.find_withtag("viewport")]}
            nav._mini_scroll("moveto", 0)
            before_independent = nav.canvas.yview()[0]
            nav._preview_geometry = None  # force the settled-geometry branch without changing main IDs
            nav.draw()
            assert abs(nav.canvas.yview()[0] - before_independent) < .01, "Resize stole independent mini scrolling"
        top, bottom, _ = nav.hit_rows[0]
        nav.selected_message_id = messages[-1]['message_id']
        nav.canvas.yview_moveto(0)
        nav._click(SimpleNamespace(y=(top + bottom) / 2))
        assert app.conversation_mode_var.get() == "SHOW_ALL"
        assert "Message 0" in app.conversation_text.get("1.0", "end-1c")
        assert nav.selected_message()['message_id'] == messages[0]['message_id'], 'Mini click left the prior message selected'
        assert nav.text.tag_ranges('selected_message'), 'Mini selection has no visible highlight'
        assert app.edit_conversation_message() is None, 'Removed archived message became editable'
        app.conversation_mode_var.set('Current context')
        nav.query.set('Message 31')
        nav.changed()
        nav.selected_message_id = messages[-1]['message_id']
        nav.draw()
        top, bottom, _ = next(hit for hit in nav.hit_rows if hit[2]['message_id'] == messages[-2]['message_id'])
        nav._click(SimpleNamespace(y=(top+bottom)/2-nav.canvas.canvasy(0)))
        assert nav.selected_message()['message_id'] == messages[-2]['message_id']
        assert app.conversation_mode_var.get() == 'Current context', 'Filter-only reveal unnecessarily changed history scope'
        assert nav.query.get() == '' and 'filters cleared' in nav.navigation_notice
        original_row_at = nav._row_at
        try:
            nav._row_at = lambda _y: {'message_id': 'missing-preview-row', 'role': 'assistant'}
            nav._click(SimpleNamespace(y=0))
        finally:
            nav._row_at = original_row_at
        assert nav.selected_message() is None and not nav.text.tag_ranges('selected_message')
        assert 'No message is selected' in nav.navigation_notice
        assert app.edit_conversation_message() is None
        app.conversation_mode_var.set("SHOW_ALL_IN_ORDER")
        app.render_conversation()
        assert "edited pinned message" not in app.conversation_text.get("1.0", "end-1c")
        nav.open_settings()
        if hidden:
            nav.settings.withdraw()
        pump()
        for variable in nav._budget_fields.values():
            variable.set("150")
        nav.reset_view()
        assert all(variable.get() == "0" for variable in nav._budget_fields.values())
        nav.settings.destroy()
        nav.reset_view()
        assert app.conversation_mode_var.get() == "Current context"
        assert app.conversation_composer.get("1.0", "end-1c") == "Draft survives refresh"
        app.state_cache["conversation"] = build_conversation_snapshot({"history_store": [old], "recent_prompt_history": []})
        app.render_conversation()
        assert "visible fixture message" not in app.conversation_text.get("1.0", "end-1c")
        app._refresh_after_id = app.after(250, app.refresh_loop)
        app.send_conversation_message()
        assert app.conversation_composer.get("1.0", "end-1c") == ""
        assert "Queued" in app.conversation_delivery_var.get()
        sent_count = len(app.conversation_outbox.rows)
        app.send_conversation_message()
        assert len(app.conversation_outbox.rows) == sent_count, "Empty second send duplicated input"
        until(lambda: (work / "aurora_external_bridge_log.jsonl").exists() and "Draft survives refresh" in (work / "aurora_external_bridge_log.jsonl").read_text(encoding="utf-8"), "conversation ingestion")
        first_send = next(iter(app.conversation_outbox.rows))
        until(lambda: app.conversation_outbox.rows[first_send]["phase"] == "received", "correlated outbox receipt")
        assert "Draft survives refresh" in app.conversation_delivery_var.get()
        assert "Model delivery unconfirmed" in app.conversation_delivery_var.get()
        assert "Draft survives refresh" in app.conversation_awaiting.text.get("1.0", "end-1c")
        assert app.conversation_awaiting.winfo_manager() == "grid"
        app.conversation_awaiting.toggle.invoke()
        assert not app.conversation_awaiting.content.winfo_manager()
        app.conversation_awaiting.toggle.invoke()
        assert app.conversation_awaiting.content.winfo_manager() == "grid"
        nav.send_feedback.set(False)
        nav.changed()
        app.refresh_conversation_feedback()
        assert "Draft survives refresh" not in app.conversation_delivery_var.get()
        assert not app.conversation_awaiting.winfo_manager(), "Compact mode kept the expanded waiting area"
        nav.send_feedback.set(True)
        nav.changed()
        app.refresh_conversation_feedback()
        assert "Draft survives refresh" in app.conversation_delivery_var.get()
        assert "Draft survives refresh" not in app.conversation_text.get("1.0", "end-1c"), "Local display entry leaked into AI context"
        outbox = app.open_conversation_outbox()
        if hidden:
            outbox.withdraw()
        outbox.tree.selection_set(first_send)
        outbox.show_selected()
        assert first_send in outbox.details.get("1.0", "end-1c")
        app.conversation_composer.insert("1.0", "Existing draft must not be replaced")
        outbox.copy_draft()
        assert app.conversation_composer.get("1.0", "end-1c") == "Existing draft must not be replaced"
        original_append = panel.append_external_message
        def failed_send(*_args, **_kwargs):
            raise OSError("fixture write failure")
        panel.append_external_message = failed_send
        app.send_conversation_message()
        panel.append_external_message = original_append
        assert app.conversation_composer.get("1.0", "end-1c") == "Existing draft must not be replaced"
        assert next(reversed(app.conversation_outbox.rows.values()))["phase"] == "uncertain"
        app.refresh_conversation_feedback()
        assert "inspect before resending" in app.conversation_delivery_var.get()
        app.conversation_composer.delete("1.0", "end")
        outbox.copy_draft()
        assert app.conversation_composer.get("1.0", "end-1c") == "Draft survives refresh"
        assert "Copied" in outbox.notice.get()
        outbox.show_selected(object())
        assert "Closing this list" in outbox.notice.get(), "Old copy notice survived a selection change"
        app.conversation_composer.delete("1.0", "end")
        outbox.withdraw()
        app.state_cache["conversation"] = conversation_fixture
        app.render_conversation()
        chat = app.open_conversation_popout()
        if hidden:
            chat.withdraw()
        assert chat.text.get("1.0", "end-1c") == app.conversation_text.get("1.0", "end-1c")
        chat.composer.insert("1.0", "Independent popout draft")
        chat.withdraw()
        same_chat = app.open_conversation_popout()
        assert same_chat is chat and chat.composer.get("1.0", "end-1c") == "Independent popout draft"
        assert "Draft survives refresh" in chat.awaiting.text.get("1.0", "end-1c")
        chat.awaiting.toggle.invoke()
        assert not chat.awaiting.content.winfo_manager() and not app.conversation_awaiting.content.winfo_manager()
        chat.awaiting.toggle.invoke()
        app.show_tab("Dashboard")
        app.state_cache["conversation"] = build_conversation_snapshot({"history_store": [visible], "recent_prompt_history": [visible]})
        app.render_logs("Dashboard")
        assert "fixture-model" in chat.text.get("1.0", "end-1c"), "Visible popout stopped following state outside Conversation tab"
        app.send_conversation_message(composer=chat.composer)
        assert chat.composer.get("1.0", "end-1c") == ""
        pump()
        assert chat.awaiting.text.yview()[1] >= .98, "Newest queued message did not scroll into view"
        last_send = next(reversed(app.conversation_outbox.rows))
        until(lambda: app.conversation_outbox.rows[last_send]["phase"] == "received", "popout message receipt")
        if not hidden:
            chat.geometry(f"{round(500 * nav.scale)}x{round(420 * nav.scale)}")
            pump()
            chat.page.canvas.yview_moveto(1)
            pump()
            assert chat.send.winfo_rooty() + chat.send.winfo_height() <= chat.winfo_rooty() + chat.winfo_height(), "Compact popout clipped Send"
            assert chat.text.winfo_height() > 40 * nav.scale, "Compact popout lost its transcript"
            chat.page.canvas.yview_moveto(0)
            pump()
            outbox.deiconify()
            outbox.geometry(f"{round(500 * nav.scale)}x{round(360 * nav.scale)}")
            pump()
            assert outbox.details.winfo_height() > 40 * nav.scale, "Compact outbox lost details"
            assert outbox.tree.winfo_height() > 40 * nav.scale, "Compact outbox lost message list"
            outbox.withdraw()
        chat.withdraw()
        # Synthetic transport receipts exercise display transitions; the
        # separate offline_delivery_smoke drives the real model-turn path.
        from aurora_delivery_receipts import TurnDelivery
        def delivery_writer(event, **fields):
            record = dict(event=event, timestamp="fixture receipt", **fields)
            with (work / "aurora_external_bridge_log.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        delivery = TurnDelivery(delivery_writer, [app.conversation_outbox.rows[last_send]])
        for phase in ("preparing", "prepared", "submitted"):
            delivery.emit(phase, model="fixture-request-model")
            app.refresh_conversation_feedback()
            assert app.conversation_outbox.rows[last_send]["phase"] == phase
        delivery.emit("cancelled", reason="Fixture local cancellation; no remote proof")
        delivery.emit("responded", provider_model="late fixture model")
        app.refresh_conversation_feedback()
        assert "Cancelled locally" in chat.awaiting.text.get("1.0", "end-1c")
        assert app.conversation_outbox.rows[last_send]["provider_model"] == ""
        completed = TurnDelivery(delivery_writer, [app.conversation_outbox.rows[first_send]])
        completed.emit("responded", provider_model="fixture-reported-model")
        app.refresh_conversation_feedback()
        assert "Draft survives refresh" not in chat.awaiting.text.get("1.0", "end-1c")
        assert app.conversation_outbox.rows[first_send]["phase"] == "responded"
        app.conversation_awaiting.inspect_latest()
        assert outbox.tree.selection() == (last_send,)
        outbox.withdraw()
        old_toggle = app.toggle_chat_head_request
        legacy_calls = []
        app.toggle_chat_head_request = lambda: legacy_calls.append(True)
        nav.legacy_popout.set(True)
        nav.changed()
        app.open_conversation_popout()
        assert legacy_calls == [True]
        app.toggle_chat_head_request = old_toggle
        nav.reset_view()
        assert not app.ui_preferences["legacy_chat_popout"] and app.ui_preferences["conversation_send_feedback"]
        assert not snapshot()["modes"]["live"]
        app.send_raw("OPEN_CHAT_HEAD()")
        until(lambda: app._is_chat_head_strip_open(), "chat strip opened by runtime state")
        app.open_chat_head_history()
        if hidden:
            app.chat_head_strip_window.withdraw()
            app.chat_head_history_window.withdraw()
        pump()
        app.chat_head_strip_text.insert("1.0", "Legacy strip draft")
        app.apply_chat_head_window_settings()
        pump()
        assert app.chat_head_strip_text.get("1.0", "end-1c") == "Legacy strip draft"
        if not hidden:
            assert app.chat_head_strip_text.winfo_height() >= 20 * nav.scale
        app.send_raw("CLOSE_CHAT_HEAD()")
        until(lambda: not app._is_chat_head_strip_open(), "chat strip closed by runtime state")
        ledger.phase("visible layout and settings transactions")
        sizes = check_visible_layout(app, pump) if not hidden else []
        widths = {"settings": app.settings_view.winfo_width(), "workspace": app.workspace_frame.winfo_width()}
        views = list(app.page_views)
        app.show_tab("Dashboard")
        pump()
        print("Checking drafts and settings transactions", flush=True)
        field = app.interval_var
        old_value = float(field.get())
        new_value = old_value + 1
        field.set(str(new_value))
        command_result = command("SET_TIME_LOGGING(on)")
        until(lambda: snapshot().get("modes", {}).get("time_logging") is True, "raw command state")
        app.refresh_now()
        assert float(field.get()) == new_value, "Refresh overwrote an unfinished edit"
        transaction_results = []
        for operation in ("preview", "apply", "rollback"):
            print(f"Settings {operation}", flush=True)
            if operation == "rollback":
                request = app._submit_settings_transaction(operation,
                    rollback_handle=app.settings_transaction_last_rollback_handle)
            else:
                request = app._submit_settings_transaction(operation)
            assert request is not None, app.settings_transaction_status_var.get()
            pending_id = app.settings_transaction_pending["request_id"]
            until(lambda: app.settings_transaction_pending is None, operation)
            result = app.settings_transaction_last_receipt
            expected = {"preview": "previewed", "apply": "applied", "rollback": "rolled_back"}[operation]
            assert result.get("status") == expected, result
            assert receipt(pending_id), pending_id
            if app.settings_transaction_dialog is not None:
                app.settings_transaction_dialog.destroy()
                app.settings_transaction_dialog = None
            expected_value = new_value if operation == "apply" else old_value
            until(lambda: float(snapshot()["modes"]["screenshot_interval"]) == expected_value, f"{operation} state")
            app.refresh_now()
            transaction_results.append({"operation": operation, "status": expected, "request_id": pending_id})
        app.reload_observed_settings()
        assert float(field.get()) == old_value

        # Exercise the actual exported state contract, not a synthetic registry
        # fixture: an omitted setting blocks all GUI transactions, even unrelated
        # ones. Keep inference paused while testing auth-policy Preview/Apply/Undo.
        _status, effective = app._get_control_panel_settings_snapshot(require_effective=True)
        assert all(row["value_status"] == "effective" for row in effective["settings"])
        old_policy = snapshot()["models"]["subscription_policy"]
        new_policy = "bounded" if old_policy == "legacy" else "legacy"
        subscription_transactions = []
        for operation in ("preview", "apply", "rollback"):
            if operation == "rollback":
                request = app._submit_settings_transaction(operation,
                    rollback_handle=app.settings_transaction_last_rollback_handle)
            else:
                request = app._submit_settings_transaction(operation,
                    changes=[{"key": "auth.subscription_policy", "value": new_policy}])
            assert request is not None, app.settings_transaction_status_var.get()
            pending_id = app.settings_transaction_pending["request_id"]
            until(lambda: app.settings_transaction_pending is None, "subscription " + operation)
            result = app.settings_transaction_last_receipt
            expected = {"preview": "previewed", "apply": "applied", "rollback": "rolled_back"}[operation]
            assert result.get("status") == expected and receipt(pending_id), result
            expected_policy = new_policy if operation == "apply" else old_policy
            until(lambda: snapshot().get("models", {}).get("subscription_policy") == expected_policy,
                  "subscription policy export " + operation)
            assert not snapshot()["modes"]["live"]
            app.refresh_now()
            subscription_transactions.append({"operation": operation, "status": expected,
                                              "observed_policy": expected_policy})

        ledger.phase('message edits and policy')
        print("Checking selected-message edit/pin and stale-editor receipt", flush=True)
        command('PIN("Message editor fixture")')
        until(lambda: any('Message editor fixture' in row['text'] for row in snapshot()['conversation']['retained']['rows']), 'message editor seed')
        app.show_tab('Conversation')
        app.conversation_mode_var.set('Retained messages')
        app.conversation_system_var.set(True)
        app.refresh_now()
        target = next(row for row in app.conversation_navigator.rows if row.get('exemption') == 'Pinned' and 'Message editor fixture' in row['text'])
        target_id = target['message_id']
        app.conversation_navigator.selected_message_id = target_id
        app.conversation_navigator.highlight_selection()
        editor = app.edit_conversation_message()
        stale = app.edit_conversation_message()
        if hidden:
            editor.withdraw(); stale.withdraw()
        editor.text.delete('1.0', 'end')
        edited_fixture_text = 'GUI edited text; CLEAR() is literal, not a command.\nCommands: SHOW_RUNTIME()\nObservation: Second line.'
        editor.text.insert('1.0', edited_fixture_text)
        editor.pin.set(False)
        editor.apply()
        print('Message editor submission: ' + editor.status.get(), flush=True)
        until(lambda: editor.receipt is not None or not editor.status.get().startswith('Queued.'), 'message edit receipt')
        assert editor.status.get().startswith('Applied.'), editor.status.get()
        until(lambda: any(row['message_id']==target_id and row.get('edited_by')=='operator' for row in snapshot()['conversation']['retained']['rows']), 'message edit readback')
        observed = next(row for row in snapshot()['conversation']['retained']['rows'] if row['message_id']==target_id)
        assert not observed['pinned'] and observed['text'].startswith('GUI edited text;')
        stale.pin.set(True)
        stale.apply()
        until(lambda: stale.receipt is not None, 'stale edit rejection')
        assert 'changed since' in stale.status.get(), stale.status.get()
        editor.destroy(); stale.destroy()
        app.conversation_navigator.commands.set(False)
        app.refresh_now()
        displayed = next(row for row in app.conversation_navigator.rows if row['message_id']==target_id)
        assert 'Commands hidden' in displayed['text'] and 'SHOW_RUNTIME()' not in displayed['text']
        editor = app.edit_conversation_message()
        if hidden:
            editor.withdraw()
        assert editor.text.get('1.0', 'end-1c') == edited_fixture_text, 'Editor loaded display placeholders instead of source'
        editor.pin.set(True)
        editor.apply()
        until(lambda: editor.receipt is not None, 'repin receipt')
        assert editor.status.get().startswith('Applied.'), editor.status.get()
        until(lambda: any(row['message_id']==target_id and row['pinned'] for row in snapshot()['conversation']['retained']['rows']), 'repin readback')
        observed = next(row for row in snapshot()['conversation']['retained']['rows'] if row['message_id']==target_id)
        assert observed['text'] == edited_fixture_text, 'Pin-only edit destroyed hidden command text'
        editor.destroy()
        app.conversation_mode_var.set('Current context')
        app.conversation_system_var.set(False)

        print('Checking message policy receipts, mode restoration and view-only filters', flush=True)
        app.conversation_mode_var.set('Retained messages')
        app.refresh_now()
        nav=app.conversation_navigator
        nav.selected_message_id=target_id
        editor=app.edit_conversation_policy()
        if hidden:editor.withdraw()
        editor.fields['relevance'].set('99');editor.apply()
        assert editor.status.get().startswith('Invalid draft:') and not hasattr(editor,'request')
        editor.fields['relevance'].set('9')
        editor.fields['decay_minutes'].set('-1')
        editor.fields['inclusion'].set('always')
        editor.fields['placement'].set('prefix')
        editor.fields['protect_clear'].set('yes')
        editor.apply()
        until(lambda:editor.receipt is not None,'policy UI receipt')
        assert editor.status.get().startswith('Applied.'),editor.status.get()
        until(lambda:any(r['message_id']==target_id and r.get('context_policy',{}).get('placement')=='prefix' for r in snapshot()['conversation']['retained']['rows']),'policy export')
        editor.destroy()
        for operation in ('preview','apply','rollback'):
            if operation=='rollback':
                request=app._submit_settings_transaction(operation,rollback_handle=app.settings_transaction_last_rollback_handle)
            else:request=app._submit_settings_transaction(operation,changes=[{'key':'context.message_policy','value':'explicit'}])
            assert request is not None,app.settings_transaction_status_var.get()
            until(lambda:app.settings_transaction_pending is None,'policy mode '+operation)
            assert app.settings_transaction_last_receipt['status']=={'preview':'previewed','apply':'applied','rollback':'rolled_back'}[operation]
            expected='explicit' if operation=='apply' else 'legacy'
            until(lambda:snapshot()['modes']['message_policy']==expected,'policy mode effective '+operation)
            assert not snapshot()['modes']['live']
        app.refresh_now()
        before_ids=[r['message_id'] for r in snapshot()['conversation']['retained']['rows']]
        nav.facet.set('Pinned');nav.query.set('GUI edited text');nav.sort.set('Newest first');nav.mini_mode.set('Follow conversation')
        nav.changed()
        assert [r['message_id'] for r in nav.rows]==[target_id]
        assert [r['message_id'] for r in nav.map_rows]==[target_id]
        nav.selected_message_id=target_id;nav.show_surrounding()
        assert nav.facet.get()=='All' and nav.query.get()=='' and target_id in nav.line_ranges
        assert [r['message_id'] for r in snapshot()['conversation']['retained']['rows']]==before_ids
        editor=app.edit_conversation_policy()
        if hidden:editor.withdraw()
        editor.reset_draft();editor.apply()
        until(lambda:editor.receipt is not None,'policy reset receipt')
        assert editor.status.get().startswith('Applied.'),editor.status.get()
        editor.destroy()
        until(lambda:any(r['message_id']==target_id and not r.get('context_policy') for r in snapshot()['conversation']['retained']['rows']),'policy reset readback')
        nav.mini_mode.set('Overview history');nav.changed()
        app.conversation_mode_var.set('Current context')

        ledger.phase('switchboard settings')
        print("Checking Switchboard drafts, capture mode and receipts", flush=True)
        app.show_tab("The Switchboard")
        app.refresh_now()
        board = app.switchboard
        style = panel.ttk.Style(app)
        for toggle_style in ("TCheckbutton", "TRadiobutton"):
            assert style.lookup(toggle_style, "background", ("active",)) == panel.PANEL_2
            assert style.lookup(toggle_style, "foreground", ("active",)) == panel.TEXT
            assert style.lookup(toggle_style, "foreground", ("active", "disabled")) == panel.MUTED
        assert "game.scene_policy" in board.variables and "goals.save_format" in board.variables
        assert board.variables["game.scene_policy"].get() in {"evidence", "legacy"}
        assert board.variables["goals.save_format"].get() in {"versioned", "legacy"}
        from aurora_command_catalog import build_command_catalog
        assert board.rows == build_command_catalog(work)['commands'], 'Switchboard must retain every source-backed command and alias'
        assert "execution.recording" in board.variables
        assert board.level.get() == "Overview" and board.flow_section.expanded
        assert not board.controls.expanded and not board.commands_section.expanded
        for kind in ("init", "system", "memory", "current", "conversation", "screen"):
            board.show_contents(kind)
            pump(.05)
            assert board.init_text.get("1.0", "end-1c").strip()
        board.show_init_tip()
        assert board._init_tip is not None
        board.hide_init_tip()
        assert board._init_tip is None
        board.init_section.set_expanded(False)
        if not hidden:
            board.jump(board.flow_section)
            pump()
            page = app.page_views["The Switchboard"]
            offset = board.flow_section.winfo_rooty() - page.canvas.winfo_rooty()
            assert -30 <= offset < page.canvas.winfo_height(), "Flow-map heading must be reachable"
            board.jump(board.commands_section)
            pump()
            offset = board.commands_section.winfo_rooty() - page.canvas.winfo_rooty()
            assert -30 <= offset < page.canvas.winfo_height(), "Command-desk heading must be reachable"
        item = next(str(i) for i, row in enumerate(board.rows) if row["command"] == "SHOW_RUNTIME")
        board.tree.selection_set(item)
        board.prepare_selected()
        assert board.pending is None and board.editor.get("1.0", "end-1c") == "SHOW_RUNTIME()"
        board.run_text("SET_TIME_LOGGING(off)")
        until(lambda: board.pending is None, "Switchboard raw receipt")
        until(lambda: snapshot()["modes"]["time_logging"] is False, "Switchboard raw state")
        ledger.phase('context sources and summary controls')
        print('Checking Summary View source/import/attachment controls',flush=True)
        from aurora_summary_context import encode_command
        from types import SimpleNamespace
        summary=board.summary_panel
        assert summary.expanded and summary.project_only.get() and summary.drop_enabled
        assert summary.pack_info()['in'] is board, 'Collapsing the flow map must not hide context controls'
        assert any(button.cget('text')=='Context / summaries' for bar in board.winfo_children() for button in bar.winfo_children() if isinstance(button,panel.ttk.Button))
        summary.project_only.set(False); summary.update_state(); assert 'init' in summary.rows
        summary.project_only.set(True); summary.update_state(); assert 'init' not in summary.rows
        def context_ready():
            until(lambda: board.pending is None,'summary receipt')
            app.refresh_now(); summary.update_state()
        def summary_source(label):
            until(lambda: any(r['label']==label for r in snapshot()['context_workspace']['records']),'summary source '+label)
            app.refresh_now(); summary.update_state()
            return next(r for r in snapshot()['context_workspace']['records'] if r['label']==label)
        def buttons_under(widget,seen=None):
            seen=set() if seen is None else seen
            for child in dict.fromkeys(widget.winfo_children()+widget.pack_slaves()+widget.grid_slaves()):
                if str(child) in seen:continue
                seen.add(str(child))
                if isinstance(child,panel.ttk.Button):yield child
                yield from buttons_under(child,seen)
        def check_summary_dialog(window):
            if hidden:return
            window.geometry('620x460')
            pump(.15)
            footer=window.context_footer
            assert footer.winfo_y()+footer.winfo_height()<=window.winfo_height()+1
            for button in buttons_under(footer):
                assert button.winfo_ismapped() and button.winfo_height()>10
                assert button.winfo_rooty()+button.winfo_height()<=window.winfo_rooty()+window.winfo_height(), button.cget('text')
            assert window.context_pane.winfo_height()>80
        summary.pending_request='fixture-current'
        summary.status.set('Waiting for exact fixture receipt')
        summary.receive_receipt({'request_id':'fixture-other','status':'completed'})
        assert summary.pending_request=='fixture-current' and summary.status.get()=='Waiting for exact fixture receipt'
        summary.receive_receipt({'request_id':'fixture-current','status':'unknown','reason':'Fixture timeout'})
        assert summary.pending_request is None and 'unknown' in summary.status.get() and 'No automatic retry' in summary.status.get()
        editor=summary.editor()
        if hidden:editor.withdraw()
        check_summary_dialog(editor)
        editor.context_title.set('Summary GUI fixture')
        editor.context_description.set('Why the fixture matters')
        editor.context_keywords.set('fixture, context, roadmap')
        editor.context_text.insert('1.0','Source text for a linked sibling. '*5)
        next(b for b in buttons_under(editor) if b.cget('text')=='Save linked sibling').invoke()
        context_ready(); first=summary_source('Summary GUI fixture'); editor.destroy()
        assert summary.pending_request is None and not summary.status.get().startswith('Queued')
        assert first['destination']=='reference' and len(first['preview'])==50
        assert first['description']=='Why the fixture matters' and first['keywords']==['fixture','context','roadmap'] and first['created_at']
        summary.tree.selection_set(first['id'])
        search_window=summary.search_dialog()
        if hidden:search_window.withdraw()
        check_summary_dialog(search_window)
        search_window.search_query.set('roadmap')
        search_window.search_scope.set('selected')
        search_window.submit_search(); context_ready()
        assert search_window.search_result['hits'][0]['source_id']==first['id']
        assert search_window.search_result['coverage']['records_read']==0
        assert search_window.search_tree.get_children() and 'complete within scope' in search_window.search_summary.get()
        search_window.search_fields.set('text'); search_window.search_query.set('linked sibling')
        search_window.submit_search(); context_ready()
        assert search_window.search_result['hits'][0]['excerpt'] and search_window.search_result['coverage']['records_read']==1
        search_window.search_tree.selection_set('0')
        next(b for b in buttons_under(search_window) if b.cget('text')=='Copy source reference').invoke()
        assert app.clipboard_get()=='aurora-context://'+first['id']
        before_search=board.pending
        search_window.search_query.set(''); search_window.submit_search()
        assert board.pending==before_search and '1–256' in search_window.search_summary.get()
        search_window.destroy()
        summary.select_id(first['id'])
        workspace_preview=summary.navigation_card_dialog()
        assert workspace_preview is not None and workspace_preview.job is None and workspace_preview.result is None
        workspace_preview.preview();until(lambda:workspace_preview.job is None,'workspace navigation preview worker')
        assert workspace_preview.result['source']['kind']=='context_workspace'
        assert workspace_preview.result['selection']==[first['id']] and not workspace_preview.result['placement']['actual_inclusion']
        assert workspace_preview.result['coverage']['source_bodies_read']==0
        workspace_discovery=workspace_preview.open_search();workspace_discovery.query.set(first['label']);workspace_discovery.search()
        until(lambda:workspace_discovery.job is None,'workspace navigation search worker')
        assert workspace_discovery.result['candidate_ids']==[first['id']]
        workspace_discovery.tree.selection_set(first['id']);workspace_discovery.use_matches()
        assert workspace_preview.result is None and workspace_preview.tree.selection()==(first['id'],)
        workspace_preview.variables['max_tokens'].set('1');workspace_preview.preview()
        until(lambda:workspace_preview.job is None,'workspace small-budget preview')
        workspace_preview.recover('header')
        assert workspace_preview.job is None and workspace_preview.result is None and workspace_discovery.result is not None
        workspace_preview.preview();until(lambda:workspace_preview.job is None,'workspace header recovery preview')
        assert workspace_preview.result['status']=='preview' and workspace_preview.result['coverage']['included']==0
        workspace_preview.destroy()
        assert not workspace_discovery.winfo_exists()
        portal_card_path=work/'portal-profile-fixture.json'
        portal_card_path.write_text(json.dumps(dict(schema='aurora.portal.profile-card.v1',ok=True,room='agb-workshop',
            checked_at='2026-11-09T12:34:56.000Z',source='enrolled-room-membership',
            profile=dict(participant_id='participant:fixture-gui',kind='ai',display_name='GUI helper'),
            presence='not-observed',action_authority='not-conferred')),encoding='utf-8')
        import aurora_summary_panel
        choose_file=aurora_summary_panel.filedialog.askopenfilename
        try:
            aurora_summary_panel.filedialog.askopenfilename=lambda **kwargs:str(portal_card_path)
            next(b for b in buttons_under(summary) if b.cget('text')=='Import Portal profile…').invoke()
            context_ready(); portal_ref=summary_source('Portal profile: GUI helper')
            assert portal_ref['destination']=='reference' and portal_ref['id'] in summary.rows
            summary.select_id(portal_ref['id'])
            assert summary.record(summary.selected())['provenance']['validation']=='syntax_only'
            count=len(snapshot()['context_workspace']['records'])
            aurora_summary_panel.filedialog.askopenfilename=lambda **kwargs:''
            next(b for b in buttons_under(summary) if b.cget('text')=='Import Portal profile…').invoke()
            assert board.pending is None and len(snapshot()['context_workspace']['records'])==count
        finally:aurora_summary_panel.filedialog.askopenfilename=choose_file
        clipboard=[]
        clear,append=summary.clipboard_clear,summary.clipboard_append
        summary.clipboard_clear=clipboard.clear; summary.clipboard_append=clipboard.append
        try:
            summary.select_id(first['id']); summary.copy_reference()
            assert clipboard==['aurora-context://'+first['id']]
            summary.copy_path(); assert clipboard==[first['path']]
        finally:
            summary.clipboard_clear=clear; summary.clipboard_append=append
        summary.select_id(first['id']); summary.destination.set('pinned'); summary.attach(); context_ready()
        until(lambda: any(r['id']==first['id'] and r['destination']=='pinned' for r in snapshot()['context_workspace']['records']),'explicit pinned attachment')
        app.refresh_now(); summary.update_state()
        editor=summary.editor(summary.record(summary.rows[first['id']]),summary.rows[first['id']])
        if hidden:editor.withdraw()
        editor.context_title.set('Summary GUI sibling')
        editor.context_text.delete('1.0','end'); editor.context_text.insert('1.0','Short replacement')
        next(b for b in buttons_under(editor) if b.cget('text')=='Save linked sibling').invoke()
        context_ready(); second=summary_source('Summary GUI sibling'); editor.destroy()
        assert second['original_id']==first['id']
        summary.select_id(second['id']); summary.replace_original.set(True); summary.attach(); context_ready()
        until(lambda: any(r['id']==first['id'] and r['destination']=='reference' for r in snapshot()['context_workspace']['records']),'original retained as reference')
        app.refresh_now(); summary.update_state()
        assert summary.record(summary.rows[first['id']])['text'].startswith('Source text')
        drop_path=work/'summary drop fixture.txt'; drop_path.write_text('Imported fixture only.',encoding='utf-8')
        summary.drop(SimpleNamespace(data='{'+str(drop_path)+'}')); context_ready()
        imported=summary_source(drop_path.name)
        assert imported['destination']=='reference'
        summary.select_id(imported['id']); summary.replace_original.set(False); summary.destination.set('reference'); summary.attach(); context_ready()
        selected=[first['id'],second['id']]
        for slot in ('Init','System','Handoff'):
            summary.slot.set(slot); summary.tree.selection_set(selected); summary.apply_slot(); context_ready()
            until(lambda: set(summary.active_ids())==set(selected),'active candidate slot '+slot)
            summary.select_active_files()
            assert set(summary.tree.selection())==set(selected)
            assert all(slot in summary.rows[key]['active_tags'] for key in selected)
        summary.select_id(first['id']); summary.show_details()
        assert '.txt' in summary.details.get() and 'bytes UTF-8' in summary.details.get() and 'Init' in summary.details.get() and 'Handoff' in summary.details.get()
        assert summary.details_border.cget('highlightbackground')=='#71efd1'
        assert 'active' in summary.tree.item(first['id'],'tags')
        summary.slot.set('Init'); summary.apply_slot(clear=True); context_ready()
        until(lambda: summary.active_ids()==[],'clear selected Init')
        summary.slot.set('Handoff'); summary.apply_slot(clear=True); context_ready()
        until(lambda: summary.active_ids()==[],'clear handoff')
        summary.select_id(first['id'])
        assert summary.record(summary.rows[first['id']])['text'].startswith('Source text')
        assert summary.details_border.cget('highlightbackground')=='#445568'
        command('SET_TRANSCRIPT_RECORDING(metadata)')
        until(lambda: snapshot().get('transcript',{}).get('enabled'),'durable transcript setting visible')
        app.refresh_now();summary.update_state()
        assert 'Transcript: metadata' in summary.context_size.get()
        command('SET_TRANSCRIPT_RECORDING(legacy)')
        until(lambda: not snapshot().get('transcript',{}).get('enabled'),'legacy transcript behavior restored')
        targets=summary.edit_compaction_targets()
        if hidden:targets.withdraw()
        check_summary_dialog(targets)
        next(b for b in buttons_under(targets) if b.cget('text')=='Read broadly; keep latest 4').invoke()
        broad=json.loads(targets.target_text.get('1.0','end-1c'))
        assert broad['read_scope']=='filtered_history' and broad['keep_recent']==4 and broad['replace_message_ids'] is None
        next(b for b in buttons_under(targets) if b.cget('text')=='Current chat defaults').invoke()
        assert json.loads(targets.target_text.get('1.0','end-1c'))['read_scope']=='selected'
        targets.target_text.delete('1.0','end'); targets.target_text.insert('1.0','{"unsupported":true}')
        next(b for b in buttons_under(targets) if b.cget('text')=='Preview selection (no model)').invoke()
        assert board.pending is None and 'not applied' in summary.status.get()
        next(b for b in buttons_under(targets) if b.cget('text')=='Selected file only').invoke()
        next(b for b in buttons_under(targets) if b.cget('text')=='Preview selection (no model)').invoke()
        context_ready()
        until(lambda: snapshot()['context_workspace']['last_result'].get('effect_status')=='preview_only','no-model target preview')
        assert not summary.coordinated.get(), 'Independent summary remains default'
        summary.coordinated.set(True)
        next(b for b in buttons_under(targets) if b.cget('text')=='Preview selection (no model)').invoke()
        context_ready()
        until(lambda: snapshot()['context_workspace']['last_result'].get('planned_model_calls')==2,'paired no-model target preview')
        summary.coordinated.set(False)
        summary.select_id(first['id']);summary.apply_pair()
        assert board.pending is None and 'Select a complete' in summary.status.get()
        targets.destroy()
        config_editor=summary.configure_summary()
        if hidden:config_editor.withdraw()
        check_summary_dialog(config_editor)
        config_editor.summary_effort.set('high')
        save=next(b for b in buttons_under(config_editor) if b.cget('text')=='Save summary settings')
        reload_config=next(b for b in buttons_under(config_editor) if b.cget('text')=='Reload current settings')
        save.invoke(); context_ready()
        until(lambda: snapshot()['context_workspace']['config']['effort']=='high','summary config save')
        config_editor.summary_effort.set('low'); save.invoke(); context_ready()
        assert snapshot()['context_workspace']['config']['effort']=='high', 'Stale editor overwrote settings'
        assert summary.pending_request is None and 'not_applied' in summary.status.get(), summary.status.get()
        reload_config.invoke(); assert config_editor.summary_effort.get()=='high'
        config_editor.summary_effort.set('medium'); save.invoke(); context_ready()
        until(lambda: snapshot()['context_workspace']['config']['effort']=='medium','summary config reload/save')
        config_editor.destroy()
        summary.select_id(first['id']); editor=summary.new_reference_list()
        if hidden:editor.withdraw()
        editor.context_title.set('GUI reference index')
        next(b for b in buttons_under(editor) if b.cget('text')=='Save linked sibling').invoke()
        context_ready(); index=summary_source('GUI reference index'); editor.destroy()
        assert index['reference_count']==1 and index['destination']=='reference'
        locations=summary.reference_locations(summary.record(summary.rows[index['id']]))
        if hidden:locations.withdraw()
        check_summary_dialog(locations)
        assert locations.reference_tree.cget('xscrollcommand'), 'Reference locations need horizontal scrolling'
        locations.reference_tree.selection_set('0')
        opened=[]; open_id=summary.open_id; summary.open_id=opened.append
        try:next(b for b in buttons_under(locations) if b.cget('text')=='Open selected Aurora source').invoke()
        finally:summary.open_id=open_id; locations.destroy()
        assert opened==[first['id']]
        assert 'Auto-compaction off' in summary.context_size.get(), summary.context_size.get()
        assert any(b.cget('text')=='Aurora_Compaction' for b in buttons_under(summary))
        summary.set_expanded(False); assert not summary.expanded
        summary.set_expanded(True); assert summary.expanded
        board.variables["capture.mode"].set("request_only")
        assert "Draft: request_only" in board.readbacks["capture.mode"].get()
        assert "not applied" in board.readbacks["capture.mode"].get()
        assert "Observed: heartbeat" in board.readbacks["capture.mode"].get()
        assert str(board.readback_labels["capture.mode"].cget("style")) == "Draft.TLabel"
        assert "1 edited switches" in board.hint.get(), "Draft feedback must not wait for polling"
        app.refresh_now()
        assert board.variables["capture.mode"].get() == "request_only"
        # A boolean switch and the numeric dial must remain drafts until Apply,
        # and reverting the draft must clear its badge without a runtime write.
        board.variables["capture.demand_enabled"].set("false")
        board.variables["capture.screenshot_interval"].set("4.50")
        assert "Draft: false" in board.readbacks["capture.demand_enabled"].get()
        assert board.sliders["capture.screenshot_interval"][0].get() == 4.5
        assert snapshot()["scheduler"]["demand_capture_enabled"] is True
        assert snapshot()["modes"]["screenshot_interval"] == 30.0
        board.variables["capture.demand_enabled"].set(board.observed["capture.demand_enabled"])
        board.variables["capture.screenshot_interval"].set(board.observed["capture.screenshot_interval"])
        assert "Draft:" not in board.readbacks["capture.demand_enabled"].get()
        assert str(board.readback_labels["capture.demand_enabled"].cget("style")) == "Muted.TLabel"
        original_primary = snapshot()["models"]["text"]
        board.variables["model.text"].set("gpt-6.1-terra")
        request = board.submit_settings("apply", keys=board.model_keys)
        assert request is not None
        until(lambda: app.settings_transaction_pending is None, "model choices apply")
        until(lambda: snapshot()["models"]["text"] == "gpt-6.1-terra", "primary model observed")
        assert snapshot()["modes"]["capture_mode"] == "heartbeat", "Model-only apply applied an unrelated draft"
        assert board.variables["capture.mode"].get() == "request_only"
        assert board.rollback() is not None
        until(lambda: app.settings_transaction_pending is None, "model choices undo")
        until(lambda: snapshot()["models"]["text"] == original_primary, "primary model restored")
        board.variables["capture.geometry_policy"].set("verified")
        board.variables["capture.target"].set("foreground")
        board.variables["capture.request_timeout_seconds"].set("15")
        board.variables["capture.request_max_attempts"].set("3")
        board.variables["scheduler.readback_scope"].set("reviewed")
        board.variables["execution.recording"].set("boundaries")
        for operation in ("preview", "apply", "rollback"):
            request = board.rollback() if operation == "rollback" else board.submit_settings(operation)
            assert request is not None, app.settings_transaction_status_var.get()
            until(lambda: app.settings_transaction_pending is None, "Switchboard " + operation)
            expected = "request_only" if operation == "apply" else "heartbeat"
            until(lambda: snapshot()["modes"]["capture_mode"] == expected, "capture mode " + operation)
            until(lambda: snapshot()["modes"]["capture_geometry_policy"] == ("verified" if operation == "apply" else "legacy"), "geometry policy " + operation)
            until(lambda: snapshot()["modes"]["capture_target"] == ("foreground" if operation == "apply" else "legacy_options"), "capture target " + operation)
            until(lambda: snapshot()["modes"]["capture_request_timeout_seconds"] == (15.0 if operation == "apply" else 0.0), "capture timeout " + operation)
            until(lambda: snapshot()["modes"]["capture_request_max_attempts"] == (3 if operation == "apply" else 0), "capture attempts " + operation)
            until(lambda: snapshot()["scheduler"]["readback_scope"] == ("reviewed" if operation == "apply" else "discovery"), "readback scope " + operation)
            until(lambda: snapshot()["continuation"]["recording"]["mode"] == ("boundaries" if operation == "apply" else "off"), "recording mode " + operation)
            if operation == "apply":
                until(lambda: snapshot()["continuation"]["recording"]["state"] == "recording", "recording writer attached")
                assert "effective boundaries" in board.readbacks["execution.recording"].get()
            elif operation == "rollback":
                until(lambda: snapshot()["continuation"]["recording"]["state"] == "closed", "recording writer drained")
            assert app.settings_transaction_last_receipt["status"] == {"preview": "previewed", "apply": "applied", "rollback": "rolled_back"}[operation]
            app.refresh_now()
            assert ("not applied" in board.readbacks["capture.mode"].get()) is (operation == "preview")
            if app.settings_transaction_dialog is not None:
                app.settings_transaction_dialog.destroy()
                app.settings_transaction_dialog = None
        board.reload()
        board.open_defaults()
        assert board.defaults_section.expanded
        assert "runtime.live" in board.defaults_preview.get("1.0", "end-1c")
        for operation in ("preview", "apply", "rollback"):
            request = board.rollback() if operation == "rollback" else board.submit_defaults(operation)
            assert request is not None, app.settings_transaction_status_var.get()
            until(lambda: app.settings_transaction_pending is None, "preview defaults " + operation)
            assert app.settings_transaction_last_receipt["status"] == {"preview": "previewed", "apply": "applied", "rollback": "rolled_back"}[operation]
            until(lambda: snapshot()["modes"]["capture_mode"] == ("request_only" if operation == "apply" else "heartbeat"), "reset capture mode")
            assert not snapshot()["modes"]["live"]
        board.defaults_section.set_expanded(False)
        board.reload()
        ledger.phase('agent models and task flow')
        print("Checking compact Agent controls and command-driven preset", flush=True)
        mini = app.agent_controls
        mini.set_expanded(True)
        app.show_tab("Conversation")
        pump()
        app.refresh_now()
        assert mini.pane.winfo_height() > 1 or hidden
        if not hidden:
            from aurora_panel_layout import ui_scale
            assert mini.pane.winfo_height() <= round(136 * ui_scale(app)), "Compact pane ignored its height bound"
            nav.dock("right")
            if nav.collapsed:
                nav.toggle_collapse()
            pump()
            assert nav.canvas.winfo_height() >= nav.px(32), f"Expanded controls squeezed the minimap: graph={nav.canvas.winfo_height()} transcript={nav.winfo_height()} scale={nav.scale}"
        mini.variables["model.text"].set("gpt-6.1-terra")
        app.refresh_now()
        assert mini.variables["model.text"].get() == "gpt-6.1-terra", "Refresh overwrote a model draft"
        original_primary = snapshot()["models"]["text"]
        mini.scope.set("Next turn only")
        mini.variables["inference.reasoning_effort"].set("medium")
        until(lambda: board._fresh and board.pending is None, "compact next-turn availability")
        assert mini.apply_primary() is not None, mini.feedback.get()
        until(lambda: board.pending is None, "compact next-turn receipt")
        assert snapshot()["models"]["text"] == original_primary, "Next-turn plan changed session model"
        until(lambda: ((snapshot().get("planning") or {}).get("next_inference") or {}).get("reasoning_effort") == "medium", "compact next-turn state")
        mini.command("CLEAR_NEXT_INFERENCE()")
        until(lambda: board.pending is None, "compact clear override receipt")
        mini.scope.set("Hold for session")
        mini.apply_primary()
        until(lambda: app.settings_transaction_pending is None, "compact hold receipt")
        until(lambda: snapshot()["models"]["text"] == "gpt-6.1-terra", "compact hold state")
        board.rollback()
        until(lambda: app.settings_transaction_pending is None, "compact hold rollback")
        before_flow = snapshot()["scheduler"]
        before_execution = snapshot()["modes"]["execution"]
        before_policy = snapshot()["modes"]["assistant_policy"]
        assert set(mini.selectors["runtime.execution"]["values"]) == {"safe", "assist", "auto"}
        assert set(mini.selectors["runtime.assistant_policy"]["values"]) == {"legacy", "task_flow"}
        mini.demand_preset()
        until(lambda: app.settings_transaction_pending is None, "compact flow receipt")
        until(lambda: snapshot()["scheduler"]["heartbeat_seconds"] == 0, "heartbeat disabled")
        assert snapshot()["modes"]["capture_mode"] == "request_only"
        assert snapshot()["scheduler"]["mode"] == "per_capture"
        assert snapshot()["modes"]["assistant_policy"] == "task_flow"
        assert snapshot()["modes"]["execution"] == before_execution, "Flow preset enabled Auto"
        assert not snapshot()["modes"]["live"], "Flow preset enabled model spending"
        board.rollback()
        until(lambda: app.settings_transaction_pending is None, "compact flow rollback")
        until(lambda: snapshot()["scheduler"]["heartbeat_seconds"] == before_flow["heartbeat_seconds"], "heartbeat restored")
        assert snapshot()["modes"]["assistant_policy"] == before_policy
        from aurora_dynamic_flow import dynamic_preset_changes
        from aurora_settings_registry import build_setting_readback
        preset_before = {row['key']: build_setting_readback(row['key'], snapshot(), runtime_active=True)['value'] for row in dynamic_preset_changes()}
        mini.dynamic_preset('preview')
        until(lambda: app.settings_transaction_pending is None, 'dynamic preset preview')
        assert preset_before == {key: build_setting_readback(key, snapshot(), runtime_active=True)['value'] for key in preset_before}
        mini.dynamic_preset('apply')
        until(lambda: app.settings_transaction_pending is None, 'dynamic preset apply')
        until(lambda: snapshot()['continuation']['quiet_recovery'] == 'once', 'dynamic quiet policy')
        for change in dynamic_preset_changes():
            assert build_setting_readback(change['key'], snapshot(), runtime_active=True)['value'] == change['value'], change['key']
        assert not snapshot()['modes']['live'] and snapshot()['modes']['execution'] == before_execution
        assert set(mini.selectors['task.quiet_recovery']['values']) == {'off', 'once'}
        board.rollback()
        until(lambda: app.settings_transaction_pending is None, 'dynamic preset rollback')
        until(lambda: snapshot()['continuation']['quiet_recovery'] == preset_before['task.quiet_recovery'], 'quiet rollback readback')
        assert preset_before == {key: build_setting_readback(key, snapshot(), runtime_active=True)['value'] for key in preset_before}
        mini.reload()
        mini.variables["runtime.execution"].set("auto")
        mini.variables["runtime.assistant_policy"].set("task_flow")
        mini.apply_flow()
        until(lambda: app.settings_transaction_pending is None, "compact execution/policy receipt")
        until(lambda: snapshot()["modes"]["execution"] == "auto", "compact execution state")
        assert snapshot()["modes"]["assistant_policy"] == "task_flow"
        assert not snapshot()["modes"]["live"]
        board.rollback()
        until(lambda: app.settings_transaction_pending is None, "compact execution/policy rollback")
        until(lambda: snapshot()["modes"]["execution"] == before_execution, "compact execution restored")
        mini.reload()
        from aurora_agent_controls import CONTINUATION_KEYS
        before_task = snapshot()["continuation"]
        mini.variables["task.continuation_mode"].set("bounded")
        mini.variables["task.max_model_turns"].set("4")
        mini.variables["task.max_seconds"].set("60")
        mini.variables["task.outcome_reporting"].set("true")
        mini.variables["task.max_commands"].set("7")
        mini.variables["task.max_reported_tokens"].set("500")
        mini.variables["task.unknown_usage_policy"].set("stop")
        mini.variables["task.plan_carry_policy"].set("discard_previous")
        mini.variables["task.pending_carry_policy"].set("hold_previous")
        mini.variables["task.objective_mode"].set("operator")
        mini.variables["scheduler.readback_wake_enabled"].set("true")
        mini.variables["context.init_delivery"].set("system_once")
        mini.apply_keys(CONTINUATION_KEYS)
        until(lambda: app.settings_transaction_pending is None, "compact task settings receipt")
        until(lambda: snapshot()["continuation"]["mode"] == "bounded", "bounded task settings observed")
        assert snapshot()["continuation"]["max_model_turns"] == 4
        assert snapshot()["continuation"]["max_seconds"] == 60
        assert snapshot()["continuation"]["outcome_reporting"] is True
        assert snapshot()["continuation"]["objective_mode"] == "operator"
        assert "Operator context:" in mini.task_status.get()
        assert snapshot()["continuation"]["max_commands"] == 7
        assert snapshot()["continuation"]["max_reported_tokens"] == 500
        assert snapshot()["continuation"]["unknown_usage_policy"] == "stop"
        assert snapshot()["continuation"]["plan_carry_policy"] == "discard_previous"
        assert snapshot()["continuation"]["pending_carry_policy"] == "hold_previous"
        assert snapshot()["modes"]["init_delivery"] == "system_once"
        assert snapshot()["scheduler"]["readback_wake_enabled"]
        assert not snapshot()["modes"]["live"], "Task controls enabled model spending"
        board.rollback()
        until(lambda: app.settings_transaction_pending is None, "compact task settings rollback")
        until(lambda: snapshot()["continuation"]["mode"] == before_task["mode"], "task settings restored")
        assert snapshot()["continuation"]["max_model_turns"] == before_task["max_model_turns"]
        assert snapshot()["continuation"]["outcome_reporting"] == before_task["outcome_reporting"]
        assert snapshot()["continuation"]["max_commands"] == before_task["max_commands"]
        assert snapshot()["continuation"]["max_reported_tokens"] == before_task["max_reported_tokens"]
        assert snapshot()["continuation"]["unknown_usage_policy"] == before_task["unknown_usage_policy"]
        assert snapshot()["continuation"]["plan_carry_policy"] == before_task["plan_carry_policy"]
        assert snapshot()["continuation"]["pending_carry_policy"] == before_task["pending_carry_policy"]
        mini.reload()
        observed_state = app.state_cache
        app.state_cache = dict(observed_state, continuation=dict(observed_state.get("continuation") or {},
            mode="bounded", outcome_reporting=True, active_task=dict(status="stopped", turns=1, max_turns=4,
                stop_reason="reported_approval", outcome_reporting=True,
                reported_outcome=dict(outcome="approval", actor="model:fixture", reason="Need operator decision"))))
        mini.update_state()
        board.update_state()
        from aurora_conversation_delivery import conversation_activity
        assert "Reported approval by model:fixture (unverified)" in mini.task_status.get()
        assert "Reported approval by model:fixture (unverified)" in board.running_summary.get()
        assert "Reported approval by model:fixture (unverified)" in conversation_activity(app.state_cache)
        app.state_cache = observed_state
        mini.reload()
        mini.set_expanded(False)
        app.show_tab("Dashboard")

        app.refresh_dashboard(app.state_cache)
        ledger.phase('dashboard and refresh recovery')
        print("Checking Dashboard and refresh recovery", flush=True)
        app.open_dashboard_popout()
        if hidden:
            app.dashboard_popout_window.withdraw()
        pump()
        assert app.dashboard_text.get("1.0", "end-1c") == app.dashboard_popout_text.get("1.0", "end-1c")
        assert "RUNNING" in app.dashboard_popout_summary_var.get()
        item = app.dashboard_events_tree.get_children()[0]
        app.dashboard_events_tree.selection_set(item)
        app._show_dashboard_receipt()
        assert app._dashboard_events_by_iid[item]["request_id"] in app.dashboard_receipt_text.get("1.0", "end-1c")
        app.dashboard_wrap_var.set(False)
        app._update_dashboard_wrap()
        assert app.dashboard_text.cget("wrap") == app.dashboard_popout_text.cget("wrap") == app.dashboard_receipt_text.cget("wrap") == "none"
        app.dashboard_wrap_var.set(True)
        app._update_dashboard_wrap()
        dashboard_refresh = check_dashboard_refresh_stability(app, pump, hidden)
        execution_inspector = check_execution_inspector(app)
        app.close_dashboard_popout()

        # Force a paint failure while a periodic refresh is due; the same file
        # revision must be retried and the periodic callback must survive.
        original_render = app.render_state
        failed = [False]
        def fail_once():
            if not failed[0]:
                failed[0] = True
                raise RuntimeError("injected one-time render failure")
            return original_render()
        app.render_state = fail_once
        app.refresh_loop()
        assert app._refresh_after_id and app._last_refresh_perf["consecutive_errors"] == 1
        until(lambda: app._last_refresh_perf.get("recoveries", 0) >= 1, "automatic refresh recovery")
        app.render_state = original_render

        ledger.phase("workspace and refresh timing")
        workspace_validation=check_open_workspace(app,pump,until,snapshot,command,work)
        timings = []
        for _ in range(15):
            until(app.refresh_now, "bounded refresh sample after transient file contention", timeout=3)
            timings.append(app._last_refresh_perf["last_refresh_ms"])
            pump(0.03)
        ledger.finish()
        transcript_browser=archive_adoption=attachment_views=None
        if group == 'full':
            transcript_browser=ledger.run('transcript-browser',lambda:check_transcript_browser(app,work,pump,until))
            archive_adoption=ledger.run('archive-adoption',lambda:check_archive_adoption_controls(app,work,pump,until))
            attachment_views=ledger.run('attachments',lambda:check_attachment_controls(app,work,pump,until))
        result = {"status": "passed", "attachment_views":attachment_views, "archive_adoption":archive_adoption, "transcript_browser":transcript_browser, "displayed_layout_checked": not hidden, "hidden_tk": hidden, "views": views, "window_sizes": sizes, "pane_widths": widths,
                  "execution_inspector": execution_inspector, "open_workspace": workspace_validation,
                  "work_areas": monitor_work_areas(), "raw_command": command_result,
                  "settings_transactions": transaction_results, "draft_preserved": True,
                  "subscription_policy_transactions": subscription_transactions,
                  "all_registered_settings_effective": True,
                  "summary_context_controls": {"portal_profile_reference_import_and_cancel": True, "source_create_and_metadata": True, "immutable_sibling_swap": True, "file_drop_import_reference_only": True, "copy_reference_and_path": True, "collapse_expand": True, "candidate_multiselection_and_slots": True, "active_tags_and_details": True, "clear_slots_preserves_candidates": True, "target_preview_without_model": True, "reference_index_navigation": True, "native_drop_gesture_tested": False},
                  "context_hardening": {"independent_summary_navigation": True, "dialog_footer_geometry_checked": not hidden,
                      "exact_and_foreign_receipts": True, "unknown_receipt_no_retry": True,
                      "invalid_target_no_submission": True, "config_stale_reject_reload_save": True,
                      "reference_horizontal_scroll": True},
                  "switchboard_feedback": {"boolean_and_numeric_drafts_nonmutating": True,
                      "draft_badges_immediate_and_preserved_by_refresh": True,
                      "preview_apply_undo_badges_match_readback": True,
                      "reverted_draft_clears_badge": True,
                      "dark_toggle_active_disabled_contrast": True},
                  "conversation_delivery": {"visible_queued_text": True, "exact_ingestion_receipt": True,
                      "awaiting_reply_shared_collapse": True, "newest_send_scrolled_into_view": True,
                      "synthetic_model_receipt_stages": True, "cancelled_late_reply_ignored": True,
                      "responded_removed_from_waiting_only": True, "inspect_latest_selection": True,
                      "no_provider_delivery_claim": True, "no_context_insertion": True,
                      "write_failure_keeps_draft": True, "copy_does_not_replace_draft": True,
                      "popout_current_view_and_send": True, "popout_close_retains_draft": True,
                      "popout_updates_off_main_tab": True, "legacy_shortcut_option": True},
                  "signin_controls": {"fallback_openai": True, "saved_registration": True,
                      "duplicate_click_coalesced": True, "cancellation": True,
                      "closing_window_reopen": True, "billing_and_inference_unchanged": True,
                      "provider_mocked": True},
                  "conversation_navigator": {"left_right_dock": True, "collapse_expand": True,
                      "popout_close_redocks_right": True, "archive_click_navigation": True,
                      "mini_selects_exact_target": True, "filtered_reveal_preserves_source_scope": True,
                      "missing_preview_clears_old_selection": True, "removed_preview_read_only": True,
                      "redock_reveals_current_message": not hidden,
                      "metadata_refresh_keeps_selection_and_scroll": True,
                      "original_order_and_metadata": True, "view_options_and_reset": True,
                      "readable_minimum_and_scrollable_composer": not hidden},
                  "message_policy": {"invalid_draft_no_submission": True, "policy_receipt_and_reset": True,
                      "mode_preview_apply_rollback": True, "inference_stays_paused": True,
                      "facets_sort_query_view_only": True, "mini_follows_filters": True, "surrounding_view": True},
                  "message_editor": {"literal_text_edit_and_unpin": True,
                      "repin": True, "stale_revision_rejected": True,
                      "hidden_commands_preserved_by_pin_only_edit": True,
                      "editor_attribution": True, "exact_runtime_receipt": True},
                  "task_flow_controls": {"policy_and_execution_selectors": True,
                      "preset_leaves_execution_and_inference_unchanged": True,
                      "policy_execution_apply_and_rollback": True,
                      "bounded_task_and_init_apply_rollback": True,
                      "task_controls_do_not_enable_inference": True},
                  "automatic_refresh_recovered": True, "dashboard_tab_popout_match": True,
                  "header_layout": getattr(app, "_header_layout_proof", []), "dashboard_refresh": dashboard_refresh,
                  "readable_preview_and_legacy_map": True,
                  "flow_text_contained_all_detail_levels": not hidden,
                  "refresh_ms": {"samples": len(timings), "p50": statistics.median(timings),
                                 "p95": sorted(timings)[-1]}, "callback_errors": errors}
        (work / "panel-proof.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        ledger.begin("layout-persistence")
        if not hidden and os.getenv("AURORA_PANEL_EVIDENCE_PATH"):
            from PIL import ImageGrab
            app._apply_settings_mode("hidden")
            app.geometry("1180x640+20+20")
            app.show_tab("Conversation")
            app.attributes("-topmost", True)
            pump(.4)
            app.lift()
            app.focus_force()
            pump(.2)
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
            hwnd = user32.GetAncestor(app.winfo_id(), 2)
            capture_result = ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
            assert capture_result == 0
            ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom)).save(os.environ["AURORA_PANEL_EVIDENCE_PATH"])
            app.show_tab("Dashboard")
        if interactive:
            watchdog.close()
            # A persistent synthetic transcript lets native QA exercise archive,
            # viewport and metadata controls without reading personal history.
            interactive_render = app.render_conversation
            def render_fixture_conversation():
                app.state_cache["conversation"] = conversation_fixture
                interactive_render()
            if not os.getenv('AURORA_PANEL_INTERACTIVE_REAL'):
                app.render_conversation = render_fixture_conversation
            else:
                app.conversation_mode_var.set('Retained messages')
                app.conversation_system_var.set(True)
            app.title("Aurora 2 - isolated viewer QA (synthetic conversation)")
            app.state("normal")
            from aurora_panel_layout import clamp_window_geometry
            area = monitor_work_areas()[0]
            geometry = clamp_window_geometry({"width": round(1180*nav.scale), "height": round(760*nav.scale), "x": area[0]+40, "y": area[1]+40}, [area])
            app.geometry(f"{geometry['width']}x{geometry['height']}+{max(0, geometry['x'])}+{max(0, geometry['y'])}")
            app.show_tab("Conversation")
            app.render_conversation()
            app.conversation_delivery_var.set("Offline walkthrough: inference is locked off; messages queue locally.")
            app.after(15 * 60 * 1000, app.on_close)
            app.mainloop()
        else:
            app.on_close()
        saved = panel.load_layout_preferences(panel.LAYOUT_PATH)
        assert saved["active_view"] in (views if interactive else ["Conversation"]) and saved["version"] == 1
        assert saved["compact_header"] is True
        result["layout_saved"] = True
        ledger.finish()
        (work / "panel-proof.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result
    finally:
        if not app._closing:
            app.on_close()


def run_smoke(interactive=False, hidden=False, group=None):
    group = resolve_group(group)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".aurora-panel-smoke-") as folder:
        work = Path(folder).resolve()
        assert ROOT.resolve() in work.parents
        for name in COPY_FILES:
            shutil.copy2(ROOT / name, work / name)
        fixture = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE
        if group == 'memory-cockpit':
            from offline_memory_cockpit import SEED, seed_store
            seed_store(work)
            fixture = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + SEED
        if group == 'annotations':
            from offline_annotation_lifecycle import SEED
            fixture = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + SEED
        (work / "panel_runtime_fixture.py").write_text(fixture, encoding="utf-8")
        env = dict(os.environ, AURORA_ENABLE_TEXT_INPUT_PROCESS="0", AURORA_AUTH_MODE="api_key", AURORA_READBACK_SCOPE="discovery",
                   PYTHONUNBUFFERED="1", AURORA_PYTHON=sys.executable)
        flags = ["--offline", "--lock-live", "--no-ui", "--no-live-init", "--init-mode", "skip",
                 "--no-chat-log-echo", "--no-smoke-test", "--no-sound", "--action-mode", "none",
                 "--screenshot-interval", "30"]
        if group == 'annotations':
            env.update(AURORA_TRANSCRIPT_RECORDING='metadata', AURORA_ANNOTATION_RESTART='0')
        with (work / "runtime.log").open("w", encoding="utf-8") as log:
            runtime_started=time.time()
            runtime = subprocess.Popen([sys.executable, str(work / "panel_runtime_fixture.py"), *flags], cwd=work, env=env,
                stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            worker = None
            try:
                launch = [sys.executable, str(Path(__file__).resolve()), "--worker", str(work), "--group", group]
                if interactive:
                    launch.append("--interactive")
                if hidden:
                    launch.append("--hidden")
                with (work / "panel.log").open("w", encoding="utf-8") as panel_log:
                    panel_started=time.time()
                    worker = subprocess.Popen(launch, cwd=work, env=env, stdout=panel_log, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if interactive:
                        print(json.dumps({"interactive_workspace": str(work), "runtime_pid": runtime.pid,
                                          "panel_pid": worker.pid}), flush=True)
                    try:
                        worker.wait(timeout=1000 if interactive else 300)
                    except subprocess.TimeoutExpired as error:
                        raise AssertionError((work / "panel.log").read_text(errors="replace")[-6000:]) from error
                assert worker.returncode == 0, f"Panel worker exit {worker.returncode}: " + (work / "panel.log").read_text(errors="replace")[-6000:]
                result = json.loads((work / "panel-proof.json").read_text())
                sys.path.insert(0, str(ROOT))
                from aurora_control_plane import append_bridge_request
                append_bridge_request(work, "SHUTDOWN_RUNTIME()", raw=True, client_id="panel_smoke_cleanup")
                runtime.wait(timeout=12)
                assert runtime.returncode == 0
                result["runtime_exit"] = runtime.returncode
                result['ownership']={'fixture_path':str(work),'runtime_pid':runtime.pid,'runtime_started_at_epoch':runtime_started,
                                     'panel_pid':worker.pid,'panel_started_at_epoch':panel_started}
            except BaseException as error:
                progress=work / 'panel-groups.json'
                saved=json.loads(progress.read_text(encoding='utf-8')) if progress.exists() else {'requested_group':group,'status':'not_started'}
                error.panel_group_report=parent_failure_report(saved,error)
                if group == 'memory-cockpit' and (work / 'memory-progress.json').exists():
                    error.panel_group_report['memory_progress']=json.loads((work / 'memory-progress.json').read_text(encoding='utf-8'))
                raise
            finally:
                for process in (worker, runtime):
                    if process is not None and process.poll() is None:
                        try:
                            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                                           capture_output=True, timeout=10)
                        finally:
                            # A restricted host can refuse taskkill while the fixture
                            # still owns a process handle and the runtime log is open.
                            if process.poll() is None:
                                process.kill()
                            process.wait(timeout=10)
    result['fixture_removed']=not work.exists()
    result['owned_processes_stopped']=all(process is None or process.poll() is not None for process in (worker,runtime))
    return result


if __name__ == "__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker',type=Path)
    parser.add_argument('--interactive',action='store_true')
    parser.add_argument('--hidden',action='store_true')
    parser.add_argument('--group',choices=tuple(GROUPS),help='Named scope; default preserves the legacy full run. Existing focused environment flags remain supported.')
    parser.add_argument('--list-groups',action='store_true',help='List scopes without launching any fixture.')
    args=parser.parse_args()
    if args.list_groups:
        print(json.dumps({'groups':GROUPS,'default':'full','deadline_seconds':300},indent=2))
    elif args.worker:
        check_panel(args.worker,args.interactive,args.hidden,args.group)
    else:
        print(json.dumps(run_smoke(args.interactive,args.hidden,args.group),indent=2))
