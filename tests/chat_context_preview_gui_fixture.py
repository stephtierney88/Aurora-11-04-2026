"""384 actual Control Panel worker; only the explicit Run uses synthetic inference."""
import json,os,sys,time


def worker(work,interactive=False,resume=False):
    from offline_runtime_smoke import CONTRACT_IMPORT_GUARD
    os.chdir(work);sys.path.insert(0,str(work));exec(CONTRACT_IMPORT_GUARD,globals())
    import aurora2_control_panel as panel
    app=panel.AuroraControlPanel();app.title('Aurora 384 — isolated context shelf fixture')
    if not interactive:app.withdraw()
    pane=app.open_workspace.chats;c=pane.composer;seed=json.loads((work/'seed.json').read_text())
    checks=[];errors=[];app.report_callback_exception=lambda kind,error,tb:errors.append(str(error))
    report=work/('panel-reopen.json' if resume else 'panel-proof.json')
    def save():report.write_text(json.dumps(dict(checks=checks,errors=errors,interactive=interactive,status=pane.status.get()),indent=2))
    def check(label,test):assert test,label;checks.append(label);save()
    def wait(predicate,label,seconds=60):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            app.update();assert not errors,errors
            if predicate():return
            time.sleep(.025)
        raise AssertionError(label+' | '+pane.status.get())
    def drain():wait(lambda:not pane.pending,'receipt timeout')
    def select(chat):pane.tree.selection_set(chat);pane.select_tree();app.update()
    def calls():return len((work/'synthetic-requests.jsonl').read_text().splitlines()) if (work/'synthetic-requests.jsonl').exists() else 0
    def text(value):c.editor.delete('1.0','end');c.editor.insert('1.0',value);app.update()
    def dialog(mode):
        d=pane.open_context_preview(mode)
        if not interactive:d.withdraw()
        return d
    def observe(status,requests):
        d=pane.open_recovery()
        if not interactive:d.withdraw()
        d.refresh.invoke();drain()
        check('Restart overview shows '+status+' and saved copy without dispatch',
              d.page and d.page['counts']=={status:1,'copy_saved':1,'saved_context':1}
              and calls()==requests and 'SHARE_403' not in str(d.page) and 'GUI_384_DRAFT' not in str(d.page))
        key='copy_saved' if status=='queued' else status
        idx=next(i for i,r in enumerate(d.page['rows']) if r['status']==key)
        d.table.selection_set(str(idx));d.select()
        link=d.selected()['history_link']
        d.locate_button.invoke();drain()
        h=pane.history
        check('Locate '+key+' selects only the exact historical metadata',
              h.selected()['event_hash']==link['event_hash'] and not h.view()['loaded']
              and pane.recovery_view is None and calls()==requests)
        if status=='response_confirmed':
            h.read_button.invoke();drain()
            check('Read original is explicit and independent from the location',
                  h.view()['loaded'] and h.view()['body'] and calls()==requests)
        pane.tabs.select(c)
    try:
        app.refresh_now();wait(pane.available,'runtime freshness');app.open_workspace.set_layout('open');app.show_tab('Chats');pane.refresh();drain();select(seed['chat'])
        if resume:
            check('reopened panel restores no preview or draft',pane.shelf_view is None and not c.editor.get('1.0','end-1c'))
            observe('response_confirmed',1)
            pane.inspect_selected();drain()
            check('copy survives panel reopen without activating a selection',pane.context['revision']==2
                and pane.context['config']==dict(instructions='CONTEXT_384',references=[dict(label='Handoff',text='SHARE_403')])
                and not c.use_context.get())
            c.inspect_queue(0);drain();row=next(iter(c.chat_state()['rows'].values()));c.queue.selection_set(row['entry_id']);app.update()
            d=dialog('Recorded turn');d.refresh();drain()
            check('historical body remains unavailable after panel reopen',d.page['phase']=='responded' and not d.page['request_body_recorded'])
            d.read(0);drain();check('exact historical input remains readable',d.output.get('1.0','end-1c')=='GUI_384_DRAFT')
            check('reopen and historical read add no request',calls()==1)
            if not interactive:
                d.destroy()
                text('Fixture recovery input');c.send(False);drain()
                text('Keep this unsent draft')
                def open_input(phase):
                    view=pane.open_recovery()
                    view.withdraw();view.refresh.invoke();drain()
                    idx=next(i for i,r in enumerate(view.page['rows']) if r['status']==phase)
                    view.table.selection_set(str(idx));view.select();view.open_button.invoke()
                    owner=view.target_frame
                    owner.open_button.invoke();drain()
                    return owner
                target=open_input('queued')
                entry=target.row['entry_id']
                target.cancel.invoke();target.confirm.invoke();target.commit();drain()
                check('Confirmed local cancellation targets one input',
                      target.stage=='done' and target.row['phase']=='cancelled' and calls()==1)
                target.leave()
                target=open_input('cancelled')
                target.retry.invoke();target.confirm.invoke();target.commit();drain()
                check('Retry queues once and retains the separate draft',
                      target.row['entry_id']==entry and target.row['attempt']==2 and target.row['phase']=='queued'
                      and calls()==1 and c.editor.get('1.0','end-1c')=='Keep this unsent draft')
                target.leave()
                # Only saved snapshots travel through this deliberately separate
                # publication and adoption. The previous queue stays frozen.
                select(seed['other'])
                pane.tabs.select(pane.context_editor)
                projects=pane.context_editor.open_projects()
                projects.withdraw()
                check('Opening projects does not read the catalog or send a message',
                      projects.listing is None and not pane.pending and calls()==1)
                projects.new_button.invoke()
                draft=projects.draft
                draft.name.set('Shared handoff')
                draft.members_button.invoke();drain()
                projects.select(draft.people,seed['chat']);app.update()
                draft.toggle_button.invoke();draft.done_button.invoke()
                draft.add_button.invoke();draft.load_button.invoke();drain()
                check('Publisher loads two reference labels without bodies or instructions',
                    len(draft.source['members'])==2 and 'SHARE_403' not in str(draft.source)
                    and 'PRIVATE_403' not in str(draft.source))
                for slot in (0,1):
                    projects.select(draft.refs,slot);app.update();draft.pin_button.invoke()
                draft.done_button.invoke()
                projects.select(draft.tree,0);app.update()
                draft.edit_button.invoke();app.update()
                draft.exclude_button.invoke();draft.done_button.invoke()
                draft.review_button.invoke();drain()
                check('Membership and exclusions require a separate publication',
                    projects.stage=='review' and projects.review['save_available']
                    and projects.review['plan']['items'][0]['exclude']==[seed['chat']])
                projects.confirm.invoke();projects.commit();drain()
                check('Publication returns one exact revision',projects.stage=='receipt' and
                      pane.context_editor.view()['project_receipt']['receipt']['revision']==1)
                projects.destroy()
                select(seed['chat'])
                projects=pane.context_editor.open_projects();projects.withdraw()
                projects.refresh.invoke();drain()
                projects.open_button.invoke();drain()
                check('Recipient sees just the eligible reference and its own local match state',
                    projects.stage=='detail' and list(projects.items)==[1]
                    and projects.detail['plan'] is None and projects.detail['excluded_count']==1)
                projects.read_button.invoke();drain()
                check('Only explicit project Read returns the selected body',
                      'UNSELECTED_403' in projects.text.get('1.0','end') and calls()==1)
                projects.back.invoke();app.update()
                projects.include_button.invoke();projects.review_button.invoke();drain()
                check('Reviewed project transfer adds one reference to local saved context',
                      projects.review['copy_available'] and projects.review['reference_count_after']==2)
                projects.confirm.invoke();projects.commit();drain()
                check('Only one saved revision and no retargeting of the unsent message',
                    projects.stage=='receipt' and pane.context_editor.view()['project_receipt']['revision']==3
                    and c.editor.get('1.0','end-1c')=='Keep this unsent draft' and not c.use_context.get())
                projects.destroy()
                pane.inspect_selected();drain()
                check('Saved project copy retains local rules and requires separate Send selection',
                    pane.context['config']['instructions']=='CONTEXT_384'
                    and [r['text'] for r in pane.context['config']['references']]==['SHARE_403','UNSELECTED_403']
                    and not c.use_context.get() and calls()==1)
                c.inspect_queue(0);drain()
                check('Earlier recovered input remains queued exactly once without new context',
                    c.chat_state()['rows'][entry]['phase']=='queued'
                    and c.chat_state()['rows'][entry]['attempt']==2
                    and not c.chat_state()['rows'][entry].get('context_reference') and calls()==1)
            app.on_close();save();return
        check('fresh state and preview capability exported',pane.context_preview_available() and calls()==0)
        pane.inspect_selected();drain();c.use_context.set(True)
        pane.context_editor.load();drain();pane.context_editor.instructions.insert('end',' UNSAVED_LOCAL');app.update()
        text('GUI_384_DRAFT');before_context=pane.context['reference'];d=dialog('Draft preview')
        check('opening preview is inert and nonmodal',d.page is None and pane.pending is None and d.grab_current() is None)
        d.refresh();d.refresh();drain();check('draft preview returns exact chosen snapshot',d.page is not None and d.page['selected_context_reference']==before_context)
        d.read(0);drain();check('explicit bounded expansion reads selected instructions',d.output.get('1.0','end-1c')=='CONTEXT_384')
        check('preview preserves both drafts and selection','UNSAVED_LOCAL' in pane.context_editor.instructions.get('1.0','end') and c.editor.get('1.0','end-1c')=='GUI_384_DRAFT' and c.use_context.get())
        check('all preview reads leave provider idle',calls()==0)
        if interactive:
            app.geometry('1120x820');d.geometry('560x660');d.deiconify();d.lift();app.update()
            (work/'interactive-ready.json').write_text(json.dumps(dict(pid=os.getpid(),title=app.title(),dialog=d.title(),phase='preview')))
            wait(lambda:d.closed,'native narrow preview walkthrough and Escape',seconds=300)
            check('native preview walkthrough closed only its dialog',pane.shelf_view is None and calls()==0)
            d=dialog('Draft preview');d.withdraw()
        d.destroy();c.send(False);c.send(False);drain();row=next(iter(c.chat_state()['rows'].values()));c.queue.selection_set(row['entry_id']);app.update()
        check('explicit GUI Queue uses one existing identity',len(c.chat_state()['rows'])==1 and calls()==0)
        text('Keep this later draft');d=dialog('Selected input');d.refresh();drain()
        check('queued preview uses frozen queued selection',d.page['selected']['entry_id']==row['entry_id'] and d.page['selected_context_reference']==before_context)
        select(seed['other']);check('Chat switch retires old view',d.retired);select(seed['chat']);d.destroy()
        view=pane.context_editor.open_copy()
        if not interactive:view.withdraw()
        check('copy starts with no source read or selection',view.page is None and not view.chosen and not pane.pending)
        view.load();drain()
        check('reference list has labels but no bodies or source instructions',len(view.page['source']['members'])==2
            and all(s not in str(view.page) for s in ('SHARE_403','UNSELECTED_403','PRIVATE_403')))
        view.read_source.invoke();drain()
        check('explicit reference excerpt travels through the receipt client',view.text.get('1.0','end-1c')=='SHARE_403')
        view.back();view.include.invoke();view.preview_button.invoke();drain()
        check('preview preserves the queued snapshot and shows the exception',view.review['copy_available']
            and view.review['excluded']==[1] and view.review['saved_bytes_delta']>0 and calls()==0)
        view.save();view.save();drain()
        check('one confirmed copy and no change to either draft',pane.context_editor.view()['copy_receipt']['revision']==2
            and 'UNSAVED_LOCAL' in pane.context_editor.instructions.get('1.0','end')
            and c.editor.get('1.0','end-1c')=='Keep this later draft' and calls()==0)
        view.destroy()
        observe('queued',0)
        pane.inspect_selected();drain()
        check('receiving Chat preserves its own instructions and excludes other material',pane.context['reference']!=before_context
            and pane.context['config']==dict(instructions='CONTEXT_384',references=[dict(label='Handoff',text='SHARE_403')]))
        c.inspect_queue(0);drain()
        check('original queue identity survives the copy',list(c.chat_state()['rows'])==[row['entry_id']])
        c.queue.selection_set(row['entry_id']);app.update()
        d=dialog('Selected input');d.refresh();drain()
        check('saved copy does not retarget an older queued request',d.page is not None
              and d.page['selected']['entry_id']==row['entry_id'] and d.page['selected_context_reference']==before_context)
        d.destroy()
        c.queue.selection_set(row['entry_id']);app.update()
        c.run_selected();c.run_selected();drain();check('explicit GUI Run sends once',calls()==1 and bool(c.chat_state()['reply']))
        packet=json.loads((work/'synthetic-requests.jsonl').read_text().splitlines()[0])
        check('actual payload preserves exact selected instructions and input',[m['content'] for m in packet['messages']]==['CONTEXT_384','GUI_384_DRAFT'])
        check('Run preserves later unsent draft',c.editor.get('1.0','end-1c')=='Keep this later draft')
        d=dialog('Recorded turn');d.refresh();drain();check('recorded evidence labels missing body truthfully',d.page['phase']=='responded' and 'not recorded' in d.message.get())
        d.read(0);drain();check('recorded original remains separate from reconstructed body',d.output.get('1.0','end-1c')=='GUI_384_DRAFT' and not d.page['request_body_recorded'])
        app.on_close();save()
    finally:
        try:app.destroy()
        except Exception:pass
