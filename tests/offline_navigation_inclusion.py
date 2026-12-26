"""Real Control Panel settings/receipt flow for optional navigation inclusion."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_navigation_card_panel import NavigationCardDialog
from aurora_workspace_navigation_panel import WorkspaceNavigationDialog


def check_navigation_inclusion(app,work,pump,until,snapshot,command):
    checks=[];sizes=[]
    def check(name,value):
        checks.append(name)
        assert value,name
    def wait(d,operation):
        until(lambda:app.settings_transaction_pending is None and d.pending is None,'navigation '+operation)
        app.refresh_now();d.refresh()
        return (d.receipt or {}).get('transaction') or {}
    original_show=tk.Toplevel.deiconify
    def transparent(d):d.attributes('-alpha',0);return original_show(d)
    with patch.object(tk.Toplevel,'deiconify',transparent):
        for kind in ('workspace','archive'):
            owner=ttk.Frame(app);owner.app=app;owner.panel=SimpleNamespace(app=app);owner.tree=ttk.Treeview(owner);owner.job=None;owner.offset=0
            parent=None
            try:
                if kind=='workspace':
                    store=SummaryWorkspace(work/'inclusion-qa'/'aurora_context')
                    records=[store.create('PRIVATE_BODY_'+str(n),'Source '+str(n),description='Wayfinding') for n in range(2)]
                    owner.board=SimpleNamespace(root=store.root.parent);owner.version=store.snapshot()['version'];owner.state=lambda:dict(version=owner.version)
                    owner.rows={r['id']:dict(kind='record',id=r['id'],label=r['label']) for r in records}
                    source_root=store.root
                else:
                    store=TranscriptStore(work/'inclusion-archive');archive=TranscriptArchive(store.root)
                    for n in range(2):store.append('fixture','test',dict(text='PRIVATE_ARCHIVE_BODY'));archive.seal('fixture',n+1,n+1)
                    owner.path=archive.catalog_path('fixture');value=archive.catalog('fixture');owner.version=value['version']
                    owner.rows={r['segment_id']:dict(title=r['title']) for r in value['catalog']['segments']};source_root=store.root
                for key in owner.rows:owner.tree.insert('','end',iid=key)
                owner.tree.selection_set(list(owner.rows))
                parent=WorkspaceNavigationDialog(owner) if kind=='workspace' else NavigationCardDialog(owner)
                before={str(p):p.read_bytes() for p in source_root.rglob('*') if p.is_file()}
                d=parent.open_inclusion();pump()
                check(kind+' opening changes nothing',app.settings_transaction_pending is None and d.pending is None and parent.open_inclusion() is d)
                d.preview();check(kind+' missing card preview rejects',d.pending is None and 'preview' in d.status.get().lower())
                parent.preview();until(lambda:parent.job is None,'source metadata preview');assert parent.result
                d.preview();check(kind+' setting preview queues through shared authority',bool(d.pending and app.settings_transaction_pending))
                tx=wait(d,'preview');check(kind+' nonmutating exact preview',tx['status']=='previewed' and d.prepared and json.loads(snapshot()['modes']['context_navigation'])['mode']=='off')
                text=d.detail.text.get('1.0','end');check(kind+' preview explains before and proposed values','BEFORE' in text and 'PROPOSED' in text and 'Mode: selected' in text)
                check(kind+' receipt exposes before after and timing',tx['changes'][0]['before_value']=='{"mode":"off"}' and tx['changes'][0]['apply_timing']=='next_model_request')
                parent.variables['max_chars'].set('6100');pump();check(kind+' changed parent choices revoke apply',d.prepared is None)
                parent.preview();until(lambda:parent.job is None,'changed source preview');d.preview();wait(d,'preview')
                d.preview();d.omission.set('allow');wait(d,'changed draft preview')
                check(kind+' late preview cannot enable a changed draft',d.prepared is None)
                d.omission.set('reject');d.preview();wait(d,'restored draft preview')
                owner.version='f'*64;d.apply();check(kind+' changed exported source blocks apply',d.pending is None and d.prepared is None and 'source changed' in d.status.get().lower())
                owner.version=parent.version;d.preview();wait(d,'preview');d.apply();tx=wait(d,'apply')
                check(kind+' apply exact receipt and own undo handle',tx['status']=='applied' and d.rollback_handle==tx['rollback_handle']['handle_id'])
                check(kind+' apply explains confirmed after value','AFTER' in d.detail.text.get('1.0','end'))
                until(lambda:json.loads(snapshot()['modes']['context_navigation'])['mode']=='selected','navigation effective');app.refresh_now();d.refresh()
                selected=snapshot()['modes']['context_navigation']
                check(kind+' inclusion setting does not enable inference',not snapshot()['modes']['live'])
                d.undo();tx=wait(d,'rollback');check(kind+' undo restores off',tx['status']=='rolled_back' and not d.rollback_handle)
                until(lambda:snapshot()['modes']['context_navigation']=='{"mode":"off"}','off restored')
                # Frozen settings version cannot be silently refreshed between preview and apply.
                d.preview();wait(d,'preview');old_seconds=snapshot()['modes']['screenshot_interval']
                changed_seconds=float(old_seconds)+1
                command('SET_SCREENSHOT_INTERVAL('+str(changed_seconds)+')')
                # Command receipts can precede the next state export. This check
                # specifically exercises local rejection before submission.
                until(lambda:float(app.state_cache.get('modes',{}).get('screenshot_interval',-1))==changed_seconds
                      and app.state_cache.get('settings',{}).get('version')!=d.prepared['version'],
                      kind+' exported settings change')
                d.apply()
                check(kind+' changed settings reject old preview without submission',d.pending is None and 'Settings changed' in d.status.get())
                command('SET_SCREENSHOT_INTERVAL('+str(old_seconds)+')')
                # Explicit partial policy is required before selecting an omitted subset.
                parent.variables['max_cards'].set('1');parent.preview();until(lambda:parent.job is None,'partial card preview')
                d.preview();check(kind+' strict omission is visible',d.pending is None and 'omitted' in d.status.get())
                d.refresh();check(kind+' exact omitted identity remains readable',parent.result['coverage']['omissions'][0]['source_id'] in d.detail.text.get('1.0','end'))
                d.omission.set('allow');d.preview();wait(d,'partial preview');d.apply();wait(d,'partial apply')
                until(lambda:json.loads(snapshot()['modes']['context_navigation']).get('omission_policy')=='allow','partial state')
                app.refresh_now();d.action.set('Off (keep selection)');d.preview();wait(d,'off preview');d.apply();wait(d,'off apply')
                until(lambda:json.loads(snapshot()['modes']['context_navigation'])['mode']=='off','off retained')
                retained=json.loads(snapshot()['modes']['context_navigation']);check(kind+' off retains exact selected identities',retained['selection']==sorted(owner.rows) and retained['omission_policy']=='allow')
                d.action.set('Off (clear selection)');d.preview();wait(d,'clear preview');d.apply();wait(d,'clear apply')
                until(lambda:snapshot()['modes']['context_navigation']=='{"mode":"off"}','off cleared')
                d.preview();wait(d,'legacy policy preview')
                d.responses_policy.set('fresh_chain_on_change');pump()
                check(kind+' changing Responses policy invalidates old draft',d.prepared is None)
                d.preview();tx=wait(d,'explicit Responses off preview')
                check(kind+' policy preview explains the deliberate change','fresh_chain_on_change' in d.detail.text.get('1.0','end'))
                d.apply();wait(d,'explicit Responses off apply')
                until(lambda:json.loads(snapshot()['modes']['context_navigation']).get('responses_policy')=='fresh_chain_on_change','Responses policy readback')
                check(kind+' Responses policy does not enable inference',not snapshot()['modes']['live'])
                d.undo();wait(d,'Responses policy rollback')
                until(lambda:snapshot()['modes']['context_navigation']=='{"mode":"off"}','legacy policy restored')
                d.responses_policy.set('reject')
                # Rejection evidence is distinct from earlier accounted inclusion.
                state=deepcopy(app.state_cache)
                app.state_cache['navigation_context']=dict(status='rejected',reason='source_unavailable_or_changed',inference_request_id='new-failure')
                app.state_cache['context_accounting']={'latest':dict(request_id='old-success',assembled={'navigation_context':dict(status='assembled',reason='selected_metadata',assembled=True)})}
                d.refresh();text=d.detail.text.get('1.0','end')
                check(kind+' latest failure and older accounted request are separate','new-failure' in text and 'old-success' in text and 'LAST ACCOUNTED REQUEST' in text)
                app.state_cache=state
                d.detail.mode.set('Raw JSON');d.refresh();d.detail.render();check(kind+' raw evidence remains available',json.loads(d.detail.text.get('1.0','end'))==d.detail.value)
                d.detail.mode.set('Readable');d.detail.render()
                for size in ('360x400','520x420','1100x800'):
                    d.geometry(size);pump(.08);d.viewport.canvas.yview_moveto(1);pump(.02)
                    sizes.append(dict(kind=kind,size=size,window=d.winfo_width(),inner=d.viewport.inner.winfo_width(),viewport=d.viewport.canvas.winfo_width()))
                    check(kind+size+' bounded scrollable view',d.viewport.inner.winfo_width()<=d.viewport.canvas.winfo_width()+3 and bool(d.viewport.canvas.cget('scrollregion')))
                check(kind+' keyboard traversal leaves evidence',d.detail._advance_focus(False)=='break')
                # Closing after admission leaves the common receipt authority alive.
                d.action.set('Use current preview');d.preview();request_id=d.pending;d.destroy()
                until(lambda:app.settings_transaction_pending is None,'receipt after close')
                check(kind+' admitted preview survives closed inspector',app.settings_transaction_last_receipt['status']=='previewed')
                d=parent.open_inclusion();check(kind+' reopen has no old actionable draft',not d.prepared and not d.pending and not d.rollback_handle)
                parent.destroy();parent=None;check(kind+' parent closes inclusion inspector',not d.winfo_exists())
                check(kind+' originals unchanged',before=={str(p):p.read_bytes() for p in source_root.rglob('*') if p.is_file()})
            finally:
                if parent is not None and parent.winfo_exists():parent.destroy()
                owner.destroy()
    return dict(checks=checks,count=len(checks),sizes=sizes,provider_calls=0,native_input_capture_calls=0,scope='Transparent synthetic Tk with real shared settings/receipt bridge; no native pixel/input qualification.')
