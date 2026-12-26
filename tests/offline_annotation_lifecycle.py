"""Guarded real panel/inbox annotation lifecycle, recording and same-folder restart."""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
MID='annotation-lifecycle-288'
STAMP='2026-11-13 12:00:00'

SEED = r'''
import json, os
_original_setup = runtime.initialize_turn_scheduler_runtime_state
def setup_annotation_fixture():
    _original_setup()
    if os.getenv('AURORA_ANNOTATION_RESTART') != '1':
        runtime.publish_chat_history([dict(message_id='annotation-lifecycle-288',role='assistant',
            timestamp='2026-11-13 12:00:00',timestamp_iso='2026-11-13T12:00:00+00:00',
            content={'type':'text','text':'Original annotation lifecycle evidence.'},Exemption='None',
            description='Original short description',summary='Original detailed summary',
            preferred_view='description',importance=6,relevance=8,decay_minutes=-1)],
            'fixture_seed',actor='fixture')
runtime.initialize_turn_scheduler_runtime_state=setup_annotation_fixture
_original_journal=runtime.get_mutation_admission_journal
def journal_with_ack_fault():
    journal=_original_journal()
    if not getattr(journal,'_annotation_fault_hook',False):
        journal._annotation_fault_hook=True
        terminal=journal.record_terminal
        def recorded(receipt):
            flag=Path('lose-next-card-ack')
            if receipt.get('client_id')=='aurora-message-card' and flag.exists():
                flag.unlink()
                raise OSError('Fixture lost acknowledgement before terminal append')
            return terminal(receipt)
        journal.record_terminal=recorded
    return journal
runtime.get_mutation_admission_journal=journal_with_ack_fault
runtime.main()
Path('annotation-runtime-ended.json').write_text(json.dumps(dict(
    transcript=runtime.transcript_runtime.snapshot(runtime),live=runtime.SEND_TO_MODEL,
    model_responses=runtime.ENABLE_MODEL_RESPONSES)))
'''


def check_annotations(app,work,pump,until,snapshot,command):
    from aurora_control_plane import wait_for_command_receipt,read_jsonl_from
    from aurora_message_card_publication import encode_publication_command
    checks=[]
    def check(value,label):
        if not value:raise AssertionError(label)
        checks.append(label)
    def result(text):
        sent=app.send_raw(text)
        box=[]
        def read():
            r=wait_for_command_receipt(work,sent['request_id'],client_id=sent['client_id'],timeout_seconds=0)
            if r.get('terminal'):box.append(r);return True
        until(read,'receipt '+text.split('(')[0])
        values=box[-1].get('history_command_results',[])
        check(len(values)==1,'one typed receipt: '+text.split('(')[0])
        return values[0]
    def row():
        app.refresh_now();app.render_conversation()
        return next((r for r in app.state_cache.get('conversation',{}).get('retained',{}).get('rows',[]) if r['message_id']==MID),None)
    def open_editor():
        until(lambda:row() is not None,'retained source')
        app.conversation_navigator.selected_message_id=MID
        inspector=app.inspect_conversation_card();inspector.withdraw()
        editor=inspector.open_annotations();editor.withdraw();pump()
        check(editor.writable,'exact retained revision is writable')
        return inspector,editor
    def set_field(editor,name,value):
        editor.selected[name].set(True)
        editor.inputs[name].delete('1.0','end');editor.inputs[name].insert('1.0',value)
        editor.inputs[name].edit_modified(False);editor.changed()
    def apply(editor):
        editor.preview();check(editor.review is not None,'local preview valid')
        editor.apply();until(lambda:editor.job.done,'annotation receipt')
        return editor.job
    def requests():return read_jsonl_from(work/'aurora_external_inbox.jsonl')[0]
    app.show_tab('Conversation');app.conversation_mode_var.set('Retained messages')
    until(lambda:row() is not None,'first state source')
    initial=row();revision=initial['card']['revision'];before=requests()
    inspector,editor=open_editor()
    set_field(editor,'comment','Old route correction')
    set_field(editor,'tags','route\nverified')
    set_field(editor,'keywords','east')
    editor.preview();check(requests()==before,'preview sends no inbox command')
    first=apply(editor)
    check(first.result.get('success') is True and 'saved' in first.status,'GUI publication saved through inbox')
    until(lambda:row()['card']['revision']!=revision,'publication snapshot refresh')
    changed=row();check(changed['card']['fields']['comment']['value']=='Old route correction','export contains exact annotation')
    check(changed['text']=='Original annotation lifecycle evidence.','original body preserved through publication')
    check(changed['card']['fields']['preferred_view']['value']=='description','preferred view preserved')
    publication=encode_publication_command(first.result['freeze_id'],first.publication_id,first.metadata)
    duplicate=result(publication);check(duplicate.get('duplicate_suppressed') is True,'same-session duplicate suppressed')
    # Retain an old editor while another real command changes the row.
    editor.destroy();inspector.destroy()
    inspector,editor=open_editor();set_field(editor,'comment','Stale draft must survive')
    frozen=result('FREEZE_MESSAGE_CARD('+MID+','+row()['card']['revision']+',message)')['readback']
    newer=encode_publication_command(frozen['freeze_id'],'newer-288',{'comment':'New route correction'})
    check(result(newer)['success'],'independent source update succeeds')
    stale=apply(editor);check(not stale.result.get('success'),'stale editor rejects')
    check(editor.inputs['comment'].get('1.0','end-1c')=='Stale draft must survive','stale draft retained')
    editor.destroy();inspector.destroy()
    until(lambda:row()['card']['fields']['comment'].get('value')=='New route correction','new source refresh')
    inspector,editor=open_editor();set_field(editor,'tags','will-not-publish')
    editor.preview();before=requests()
    from aurora_conversation_card_panel import MetadataPublication
    job=MetadataPublication(editor.row,editor.review,root=work,send=app.send_raw)
    editor.job=job;job.start();editor.cancel();pump(.4)
    check(len(requests())==len(before)+1 and job.done,'stop after freeze sends no publication')
    editor.destroy();inspector.destroy()
    # Loss after mutation but before durable terminal acknowledgement remains uncertain.
    inspector,editor=open_editor();set_field(editor,'comment','Final uncertain correction')
    (work/'lose-next-card-ack').write_text('owned fault flag')
    uncertain=apply(editor)
    check(uncertain.result.get('effect_status')=='uncertain' and not uncertain.result.get('success'),'lost acknowledgement is uncertain')
    check('Not confirmed' in uncertain.status,'GUI never claims uncertain write saved')
    uncertain_command=encode_publication_command(uncertain.result['freeze_id'],uncertain.publication_id,uncertain.metadata)
    until(lambda:row()['card']['fields']['comment'].get('value')=='Final uncertain correction','actual uncertain effect visible')
    check(result(uncertain_command).get('reason')=='duplicate_uncertain','uncertain operation cannot replay')
    editor.destroy();inspector.destroy()
    # Deliberate production delete, not fixture list mutation.
    command('DELETE_MSG('+STAMP+')')
    until(lambda:row() is None,'deleted source removed from exported conversation')
    check(True,'normal delete observed by panel refresh')
    stale=result('FREEZE_MESSAGE_CARD('+MID+','+revision+',message)')
    check(not stale['success'],'removed source cannot freeze or rewrite old history')
    check(not (work/'forbidden-native-input.txt').exists(),'no native/provider guard triggered')
    proof=dict(checks=checks,commands=dict(terminal=publication,uncertain=uncertain_command),
               message_id=MID,initial_revision=revision,displayed_layout_checked=False)
    (work/'annotation-panel-proof.json').write_text(json.dumps(proof,indent=2))
    return proof


def run_smoke(report_path):
    from offline_panel_smoke import COPY_FILES
    from offline_runtime_smoke import CONTRACT_IMPORT_GUARD,CONTRACT_FIXTURE
    from direct_process_lifecycle_fixture import identity
    from aurora_control_plane import append_bridge_request,wait_for_command_receipt
    from aurora_transcript_archive import TranscriptArchive
    from aurora_transcript_message_search import search_archive_messages
    flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip',
           '--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
    proof=dict(checks=[],processes=[],runs=[],success=False)
    report_path=Path(report_path).resolve()
    def save():report_path.write_text(json.dumps(proof,indent=2),encoding='utf-8')
    def check(value,label):
        if not value:raise AssertionError(label)
        proof['checks'].append(label);save()
    temp=tempfile.TemporaryDirectory(prefix='.aurora-annotations-288-',dir=ROOT)
    root=Path(temp.name);proof['root']=str(root);save()
    try:
        for mode in ('metadata','full_text'):
            work=root/mode;work.mkdir()
            for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
            script=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+SEED
            (work/'fixture.py').write_text(script,encoding='utf-8')
            env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',
                     AURORA_TRANSCRIPT_RECORDING=mode,PYTHONUNBUFFERED='1')
            for phase in ('initial','restart'):
                child_env=dict(env,AURORA_ANNOTATION_RESTART='1' if phase=='restart' else '0')
                runtime=None;panel=None
                with (work/(phase+'.log')).open('w',encoding='utf-8') as log:
                    try:
                        runtime=subprocess.Popen([sys.executable,'-X','utf8',str(work/'fixture.py'),*flags],
                            cwd=work,env=child_env,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
                        proof['processes'].append(dict(kind=mode+' '+phase,**identity(runtime._handle,runtime.pid)));save()
                        if phase=='initial':
                            with (work/'panel.log').open('w',encoding='utf-8') as plog:
                                panel=subprocess.Popen([sys.executable,str(ROOT/'tests/offline_panel_smoke.py'),
                                    '--worker',str(work),'--group','annotations','--hidden'],cwd=work,env=child_env,
                                    stdout=plog,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
                                proof['processes'].append(dict(kind=mode+' panel',**identity(panel._handle,panel.pid)));save()
                                panel.wait(timeout=240)
                            check(panel.returncode==0,(work/'panel.log').read_text(errors='replace')[-4500:] if panel.returncode else mode+' panel workflow passed')
                            panel_proof=json.loads((work/'annotation-panel-proof.json').read_text())
                            proof['runs'].append(dict(mode=mode,panel=panel_proof));save()
                        else:
                            for name,text in panel_proof['commands'].items():
                                req=append_bridge_request(work,text,raw=True,client_id='annotation-restart',request_id=mode+'-'+name)
                                receipt=wait_for_command_receipt(work,req['request_id'],client_id=req['client_id'],timeout_seconds=40)
                                values=receipt.get('history_command_results',[])
                                check(len(values)==1,mode+' restart typed '+name)
                                value=values[0]
                                check(value.get('duplicate_suppressed') is True,mode+' restart duplicate '+name)
                                check(value.get('reason')=='duplicate_uncertain' if name=='uncertain' else value.get('success') is True,
                                      mode+' restart preserves '+name+' outcome')
                            state=json.loads((work/'aurora_control_panel_state.json').read_text(encoding='utf-8-sig'))
                            check(not any(r['message_id']==MID for r in state.get('conversation',{}).get('retained',{}).get('rows',[])),mode+' restart does not restore deleted message')
                        append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='annotation-cleanup')
                        runtime.wait(timeout=15);check(runtime.returncode==0,mode+' '+phase+' clean shutdown')
                        ended=json.loads((work/'annotation-runtime-ended.json').read_text())
                        check(not ended['live'] and not ended['model_responses'],mode+' '+phase+' inference remained paused')
                        if phase=='initial':cid=ended['transcript']['conversation_id']
                    finally:
                        for proc in (panel,runtime):
                            if proc is not None and proc.poll() is None:proc.kill();proc.wait(timeout=8)
                check(not (work/'forbidden-native-input.txt').exists(),mode+' '+phase+' no forbidden I/O')
            archive=TranscriptArchive(work/'aurora_transcripts');segment=archive.seal(cid)['segment'];h=segment['handle']
            archive=TranscriptArchive(work/'aurora_transcripts');catalog=archive.catalog(cid)
            original={str(p):p.read_bytes() for p in (work/'aurora_transcripts').rglob('*') if p.is_file()}
            for semantics,query in [('at_removal','Final uncertain correction'),('recorded_revision','Old route correction')]:
                found=search_archive_messages(archive,cid,h['segment_id'],expected_version=catalog['version'],
                    start_seq=h['start_seq'],end_seq=h['end_seq'],options=dict(semantics=semantics,
                        filters={'annotation_query':query,'tags_all':['route'],'keywords_all':['east']}))
                check(found['matched']>0,mode+' searchable '+semantics+' annotations')
                check(all(r['body_available_in_record']==(mode=='full_text') for r in found['hits']),mode+' exact body availability '+semantics)
            check(original=={str(p):p.read_bytes() for p in (work/'aurora_transcripts').rglob('*') if p.is_file()},mode+' archive reads preserve originals')
        proof['success']=True
    except BaseException as error:
        proof['error']=type(error).__name__+': '+str(error);raise
    finally:
        temp.cleanup();proof['root_exists']=root.exists();save()
    return proof


if __name__=='__main__':
    run_smoke(sys.argv[1])
