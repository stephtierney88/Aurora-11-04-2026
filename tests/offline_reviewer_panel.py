"""Actual guarded Control Panel and reviewer window over an isolated real controller."""
import argparse
import json
import os
from pathlib import Path
import sys
import time


def panel_worker(work, *, interactive=False, resume=False):
    from offline_runtime_smoke import CONTRACT_IMPORT_GUARD
    os.chdir(work)
    sys.path.insert(0,str(work))
    exec(CONTRACT_IMPORT_GUARD,globals())
    import aurora2_control_panel as panel
    app=panel.AuroraControlPanel()
    app.title('Aurora 391 · isolated reviewer fixture')
    if not interactive:app.withdraw()
    pane=app.open_workspace.chats
    p=work/('reopened.json' if resume else 'first-panel.json')
    target=work/'synthetic-requests.jsonl'
    seed=json.loads((work/'parents.json').read_bytes())
    report=dict(checks=[],errors=[],interactive=interactive)
    def save():p.write_text(json.dumps(report,indent=2),encoding='utf8')
    def check(label,result):
        if not result:raise AssertionError(label)
        report['checks'].append(label)
        save()
    def wait(condition,label,seconds=50):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            app.update()
            if report['errors']:raise AssertionError(report['errors'])
            if condition():return
            time.sleep(.025)
        raise AssertionError(label+' / '+pane.status.get())
    def count():return len(target.read_bytes().splitlines()) if target.exists() else 0
    def ready(d):return not (d.pending or d.stopping or pane.pending)
    def drain(d):wait(lambda:ready(d),'reviewer receipt')
    def select(chat):
        pane.tree.selection_set(chat)
        pane.select_tree()
        app.update()
    def dialog():
        d=pane.open_reviewers()
        if not interactive:d.withdraw()
        return d
    app.report_callback_exception=lambda cls,err,tb:report['errors'].append(str(err))
    try:
        app.refresh_now()
        wait(pane.available,'fresh controller')
        app.open_workspace.set_layout('open')
        app.show_tab('Chats')
        pane.refresh()
        wait(lambda:not pane.pending,'initial catalog page')
        select(seed[0])
        check('Fresh state and reviewer control available',pane.reviewers_available())
        if resume:
            check('Reopened panel has no draft, run or automatic activation',
                  not pane.composer.editor.get('1.0','end-1c') and count()==2 and not pane.reviewer_views)
            children={r['managed_reviewer']['parent_id']:key for key,r in pane.rows.items() if r.get('managed_reviewer')}
            check('Both temporary children appear under the correct parent',
                  len(children)==2 and all(pane.tree.parent(child)==parent for parent,child in children.items()))
            select(children[seed[0]])
            check('Generic Send disabled for managed child',pane.composer.send_button.instate(['disabled']))
            d=dialog()
            drain(d)
            check('Selecting a child reopens its parent result',d.selected['status']=='accepted_result')
            d.read_button.invoke()
            drain(d)
            check('Reopened window reads exact answer without another call',
                  d.output.get('1.0','end-1c').startswith('Verified selected evidence.') and count()==2)
            d.output.tag_add('sel','1.0','1.0+27c')
            d.handoff.inspect_button.invoke()
            drain(d)
            check('Reopened handoff finds the original parent receipt with no dispatch',
                  d.handoff.state()['handoff_receipt']['receipt']['context_revision']==2 and count()==2)
            d.close_button.invoke()
            drain(d)
            check('Close preserves result reference',d.selected['status']=='closed' and d.selected['result_reference'])
            d.destroy()
            return
        c=pane.composer
        c.editor.insert('1.0','Unsent parent draft')
        app.update()
        d=dialog()
        check('Opening is inert and nonmodal',not d.pending and d.grab_current() is None and count()==0)
        d.material.latest_button.invoke()
        drain(d)
        check('Explicitly chosen saved version only',d.material.snapshot['revision']==1)
        d.objective.insert('1.0','TW_LONG · Review the selected instructions. List any open questions.')
        d.route.set('Subscription')
        app.update()
        if interactive:
            app.geometry('1120x800+70+60')
            d.title('Aurora 391 · Review walkthrough')
            d.geometry('560x580+120+16')
            d.deiconify()
            d.lift()
            d.objective.focus_force()
            app.update()
            (work/'walkthrough.json').write_text(json.dumps(dict(pid=os.getpid(),title=d.title(),phase='setup')))
            wait(lambda:d.closed or (d.created and ready(d)),'Native Preview and Create',360)
            check('Visible narrow setup confirmed with the keyboard',not d.closed and d.created)
            check('Keyboard focus after Create landed on the row, never on Run',app.focus_get() is d.tree)
            report['dialog_size']=[d.winfo_width(),d.winfo_height()]
            (work/'walkthrough.json').write_text(json.dumps(dict(pid=os.getpid(),title=d.title(),phase='queued')))
            wait(lambda:d.closed,'Native dismiss while queued',300)
            check('Dismiss leaves the queue inert and the parent draft intact',not pane.reviewer_views and count()==0)
            app.withdraw()
            interactive=False
            d=dialog()
            d.tabs.select(d.reviews)
            d.refresh()
            drain(d)
        else:
            d.preview_button.invoke()
            drain(d)
            check('Preview states route and does not contact a model',
                  d.ticket and 'Subscription' in d.preview_output.get('1.0','end') and count()==0)
            d.create_button.invoke()
            d.create_button.invoke()
            drain(d)
        check('One managed child and one queued input',len(pane.rows)==3 and d.selected['status']=='queued'
              and d.selected['reference_count']==1 and count()==0)
        check('Panel selection and unsent draft retained',pane.selected==seed[0] and c.editor.get('1.0','end-1c')=='Unsent parent draft')
        if not interactive:
            child=d.selected['child_id']
            recovery=pane.open_recovery()
            recovery.withdraw();recovery.refresh.invoke();drain(d)
            idx=next(i for i,r in enumerate(recovery.page['rows']) if r['kind']=='reviewer')
            recovery.table.selection_set(str(idx));recovery.select()
            recovery.open_button.invoke()
            check('Review disclosure is inert',not pane.pending and count()==0)
            recovery.target_frame.open_button.invoke();drain(d)
            check('Recovering a queued reviewer selects the same child without starting it',
                  pane.recovery_view is None and d.selected['child_id']==child and d.selected['status']=='queued'
                  and d.tabs.select()==str(d.reviews) and count()==0)
        d.run_button.invoke()
        d.run_button.invoke()
        drain(d)
        check('Run reaches one synthetic Subscription request and accepts a linked answer',
              d.selected['status']=='accepted_result' and d.selected['result_reference'] and count()==1)
        d.read_button.invoke()
        drain(d)
        check('Exact bounded first page',len(d.output.get('1.0','end-1c'))==2048)
        d.later.invoke()
        drain(d)
        check('Bounded continuation preserves answer and parent',d.answer['offset']==2048 and
              not d.answer['omitted_after'] and c.editor.get('1.0','end-1c')=='Unsent parent draft')
        d.earlier.invoke()
        drain(d)
        d.output.tag_add('sel','1.0','1.0+27c')
        d.handoff.preview_button.invoke()
        drain(d)
        check('Only the highlighted text is reviewed and no follow-up was sent',
              d.handoff.preview['handoff']['length']==27 and d.handoff.text=='Verified selected evidence.'
              and d.handoff.preview['target_revision']==1 and count()==1)
        d.handoff.save_button.invoke()
        d.handoff.save_button.invoke()
        drain(d)
        check('One parent context revision and no draft replacement or automatic selection',
              d.handoff.state()['handoff_receipt']['receipt']['context_revision']==2
              and c.editor.get('1.0','end-1c')=='Unsent parent draft' and not c.use_context.get() and count()==1)
        d.destroy()
        select(seed[1])
        second=dialog()
        second.route.set('API')
        second.objective.insert('1.0','TW_BLOCK · Test exact Stop during an in-flight request.')
        app.update()
        second.preview()
        drain(second)
        second.create()
        drain(second)
        check('Second parent has separate API review and no saved material',
              second.selected['route']=='api_key' and not second.selected['selected_snapshot'] and len(pane.rows)==4)
        second.run()
        wait(lambda:(work/'transport-started').exists(),'Synthetic request starts')
        select(seed[0])
        check('Stop remains attached to original reviewer across parent selection',
              second.parent_id==seed[1] and second.stop_button.instate(['!disabled']))
        try:
            second.stop_button.invoke()
            drain(second)
            check('Stop acknowledges drain without claiming success',second.selected['status']=='draining' and not second.selected['can_close'])
        finally:(work/'transport-release').touch()
        for _ in range(4):
            second.inspect()
            drain(second)
            if second.selected['status']!='draining':break
        check('Late answer ignored and no retry',second.selected['status']=='cancelled' and
              not second.selected['can_run'] and not second.selected['result_reference'])
        check('A stopped reviewer cannot hand off an answer',
              second.handoff.preview_button.instate(['disabled']) and second.handoff.save_button.instate(['disabled']))
        second.destroy()
        check('Selection stays with the original parent draft',c.editor.get('1.0','end-1c')=='Unsent parent draft')
        packets=[json.loads(line) for line in target.read_bytes().splitlines()]
        check('Only requested billing choices and selected parent bytes',
              [v['route'] for v in packets]==['openai_chatgpt','api_key'] and 'TW_GUI_EXPLICIT' in str(packets[0])
              and 'TW_GUI_EXPLICIT' not in str(packets[1]))
        check('No leftover reviewer windows or automatic sends',not pane.reviewer_views and count()==2)
    finally:
        app.on_close()
        save()


def run(report_path,interactive):
    from offline_temporary_reviewers import fixture
    with fixture(report_path) as f:
        f.start('panel')
        seed=[f.call('create',**f.ids,title='Review '+name,request_id='seed-'+name)['chat']['chat_id'] for name in ('notes','plan')]
        parent=dict(f.ids,chat_id=seed[0])
        current=f.call('context',**parent)
        f.call('save_context',**parent,request_id='example',version=current['version'],
               config=dict(instructions='TW_GUI_EXPLICIT',references=[dict(label='Example',text='Offline example')]))
        (f.work/'parents.json').write_text(json.dumps(seed))
        for mode in ('first-panel','reopened'):
            args=[str(Path(__file__).resolve()),'--worker',str(f.work)]
            if mode=='reopened':args.append('--resume')
            elif interactive:args.append('--interactive')
            child=f.spawn(mode,args)
            if interactive and mode=='first-panel':
                print(json.dumps(dict(panel_pid=child.pid,fixture=str(f.work))),flush=True)
            child.wait(timeout=820 if interactive and mode=='first-panel' else 210)
            record=f.work/(mode+'.json')
            if record.exists():
                f.report[mode]=json.loads(record.read_bytes())
                f.save()
            if child.returncode:
                raise AssertionError((f.work/(mode+'.log')).read_text('utf8',errors='replace')[-1500:])
            f.check(mode+' callbacks clean',not f.report[mode]['errors'])
        context=f.call('context',**parent)
        f.check('Independent receipt check sees one exact excerpt in its own parent',
                context['revision']==2 and context['config']['instructions']=='TW_GUI_EXPLICIT'
                and len(context['config']['references'])==2
                and context['config']['references'][0]['text']=='Offline example'
                and context['config']['references'][1]['text']=='Verified selected evidence.')
        f.check('Unrelated parent retained empty context after Stop',
                f.call('context',**f.ids,chat_id=seed[1])['revision']==0 and len(f.packets())==2)
        f.shutdown()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',type=Path)
    parser.add_argument('--worker',type=Path)
    parser.add_argument('--interactive',action='store_true')
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    if args.worker:
        panel_worker(args.worker,interactive=args.interactive,resume=args.resume)
    elif args.report:
        run(args.report,args.interactive)
    else:
        parser.error('Use --report with a fresh path.')
