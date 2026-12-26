"""Matched GUI discovery/read/setting transactions in the guarded full panel."""
import json
import tkinter as tk
from unittest.mock import patch
from aurora_navigation_context import configuration_from_preview,prepare_navigation
from offline_selective_read_panel import fixture


def check_discovery_workflow(app,work,pump,until,snapshot,command):
    checks=[];comparisons=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)
    def wait_read(window,label):until(lambda:window.job is None,label)
    def wait_setting(d,label):
        until(lambda:app.settings_transaction_pending is None and d.pending is None,label)
        app.refresh_now();d.refresh()
        return (d.receipt or {}).get('transaction') or {}
    original_show=tk.Toplevel.deiconify
    def transparent(window):window.attributes('-alpha',0);return original_show(window)
    with patch.object(tk.Toplevel,'deiconify',transparent):
        for kind in ('workspace','archive'):
            owner,parent,store=fixture(app,work/('workflow-'+kind),kind)
            before={str(p):p.read_bytes() for p in store.root.rglob('*') if p.is_file()}
            try:
                target=next(iter(parent.rows));parent.tree.selection_set(target);parent.changed()
                parent.preview();wait_read(parent,kind+' manual preview')
                manual=configuration_from_preview(parent.result);manual_text=parent.result['text']
                parent.tree.selection_set(list(parent.rows));parent.changed()
                search=parent.open_search();search.query.set('reader');search.search();wait_read(search,kind+' discovery')
                check(kind+' selected roots searched exactly',set(search.result['candidate_ids'])==set(parent.rows))
                search.tree.selection_set(target);search.controls();reader=search.open_read()
                check(kind+' read opening does not change selection',len(parent.tree.selection())==2 and reader.result is None and reader.job is None)
                reader.read();wait_read(reader,kind+' selected read')
                check(kind+' verified content is visible but unincluded',reader.result is not None and not reader.result['actual_inclusion'] and json.loads(snapshot()['modes']['context_navigation'])['mode']=='off')
                # Two simultaneously open readers retain independent source and cancellation ownership.
                other=next(identity for identity in parent.rows if identity!=target)
                second=parent.open_read(other);second.read();reader.read();cancelled=reader.job;reader.cancel();wait_read(second,kind+' other source')
                check(kind+' cancelling one reader leaves another intact',cancelled.process.poll() is not None and reader.result is None and second.result['handle'].get('source_id',second.result['handle'].get('segment_id'))==other)
                reader.read();wait_read(reader,kind+' explicit retry')
                search.use_matches();parent.preview();wait_read(parent,kind+' discovered preview')
                check(kind+' manual and discovered cards/config match',configuration_from_preview(parent.result)==manual and parent.result['text']==manual_text)
                d=parent.open_inclusion();d.preview();tx=wait_setting(d,kind+' settings preview')
                check(kind+' inclusion preview is nonmutating',tx['status']=='previewed' and d.prepared and json.loads(snapshot()['modes']['context_navigation'])['mode']=='off')
                reader.halve_range()
                check(kind+' body range edits preserve metadata inclusion draft',reader.result is None and d.prepared is not None)
                d.apply();tx=wait_setting(d,kind+' settings apply')
                until(lambda:snapshot()['modes']['context_navigation']==manual,kind+' exact readback')
                check(kind+' exact shared apply receipt',tx['status']=='applied' and tx['changes'][0]['after_value']==manual)
                prepared=prepare_navigation(snapshot()['modes']['context_navigation'])
                check(kind+' applied configuration assembles only exact card',prepared['messages']==[dict(role='user',content=manual_text)])
                check(kind+' UI receipt does not claim inference',not snapshot()['modes']['live'] and not prepared['audit']['assembled'])
                d.undo();tx=wait_setting(d,kind+' rollback')
                until(lambda:json.loads(snapshot()['modes']['context_navigation'])['mode']=='off',kind+' restored off')
                check(kind+' exact owned rollback restores old behavior',tx['status']=='rolled_back')
                reader.destroy();reopened=search.open_read()
                check(kind+' reopening has no actionable old read',reopened is not reader and reopened.result is None and reopened.job is None)
                reopened.read();owned=reopened.job;parent.destroy()
                check(kind+' parent closes all source readers and worker',owned.process.poll() is not None and not reopened.winfo_exists() and not second.winfo_exists())
                check(kind+' all source files preserved',before=={str(p):p.read_bytes() for p in store.root.rglob('*') if p.is_file()})
                comparisons.append(dict(kind=kind,configuration=json.loads(manual),matched=True))
            finally:
                if parent.winfo_exists():parent.destroy()
                owner.destroy()
    return dict(checks=checks,count=len(checks),comparisons=comparisons,provider_calls=0,native_input_capture_calls=0,
                scope='Real panel/settings/receipts and read workers. Actual wire/accounting matched separately in offline_discovery_workflow.')
