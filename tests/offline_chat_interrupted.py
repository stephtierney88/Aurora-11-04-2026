"""Offline-only mixed Chat/reviewer interruptions on disposable scripted owners.

Run directly with --report NEW.json. No external root, PID, command or transport.
The two deliberate abnormal exits exercise a lost controller, not graceful Stop.
"""
import argparse
from pathlib import Path
import time

import psutil

from offline_temporary_reviewers import ROOT, fixture, same_process, worker_spec
from aurora_chat_recovery_overview import owner_target


def interrupt_fixture(f, packets):
    """Interrupt only this exact fixture after the synthetic request reached transport."""
    started=f.work/'transport-started'
    deadline=time.monotonic()+18
    while not started.exists() and time.monotonic()<deadline:
        if f.process.poll() is not None:raise AssertionError('Unexpected early exit')
        time.sleep(.025)
    f.check('Scripted request reached transport before interruption '+str(packets),
            started.is_file() and len(f.packets())==packets)
    proc,row=f.process,f.runtime_info
    runtime=f.work.resolve(strict=True)
    if (runtime.parent!=f.root or runtime.parent.parent!=ROOT.resolve() or
            runtime.name!='runtime' or not f.root.name.startswith('.aurora-tw-')
            or proc.pid!=row['pid'] or proc.poll() is not None or not same_process(row)):
        raise AssertionError('Expected only the active synthetic runtime owned by this fixture')
    owned=psutil.Process(proc.pid)
    cmd=owned.cmdline()
    if (Path(owned.cwd()).resolve()!=runtime or str(runtime/'reviewer_fixture.py') not in cmd
            or not {'--offline','--lock-live','--no-ui','--no-live-init','--no-sound'}<=set(cmd)
            or '--action-mode' not in cmd or cmd[cmd.index('--action-mode')+1]!='none'):
        raise AssertionError('Offline runtime identity or launch guards changed')
    f.track(row)
    if not same_process(row) or proc.poll() is not None:raise AssertionError('Fixture ownership changed')
    row['intentional_interruption']=True
    f.save()
    proc.terminate()
    proc.wait(timeout=10)
    f.check('Verified interrupted fixture exit '+str(packets),
            proc.returncode!=0 and not same_process(row) and not (runtime/'forbidden-native-input.txt').exists())
    started.unlink()


def run(report_path):
    with fixture(report_path) as f:
        (f.work/'scripted-ordinary.enabled').touch()
        f.start('mixed-first')
        chat=f.call('create',**f.ids,title='Synthetic recovery',request_id='parent')['chat']['chat_id']
        def parent():return dict(**f.ids,chat_id=chat)
        def inputs():
            rows=f.call('inputs',**parent(),offset=0,limit=10)['entries']
            return {r['entry_id']:r for r in rows}
        def observe():
            return f.cli('recovery_overview',**parent(),version=None,offset=0,limit=25)
        def queue(key,text):
            return dict(identity=dict(client_id='interrupted',request_id=key,message_id=key),
                        text=text,plan=plan)
        def exact(row):return dict(entry_id=row['entry_id'],version=row['version'])
        def retry(row,ack,*,success=False):
            return f.call('retry_input',**parent(),**exact(row),allow_uncertain=ack,success=success)
        def document(cid):
            path=f.root/'catalog'/cid/'queue'/'chat-input-recovery.json'
            if (path.resolve(strict=True)!=path or path.is_symlink() or path.stat().st_nlink!=1
                    or f.root not in path.parents):
                raise AssertionError('Expected one owned recovery document')
            return path

        before=f.call('context',**parent())
        saved=f.call('save_context',**parent(),version=before['version'],request_id='unselected',
                     config=dict(instructions='NEVER_SENT',references=[]))['context']
        plan=f.call('plan',**parent(),request_overrides={})['plan']
        fields=[queue('recorded','CONFIRMED'),queue('in_flight','TW_BLOCK'),queue('waiting','UNSENT')]
        success,uncertain,held=[f.call('enqueue',**parent(),**x)['receipt'] for x in fields]
        source=document(chat)
        earlier=source.read_bytes()
        f.call('run',**parent(),**exact(success),timeout=15)
        spec=worker_spec(client_id='fixture',request_id='mixed',objective='TW_BLOCK CHILD')
        preview=f.call('preview_reviewer',**parent(),spec=spec)
        worker=f.call('create_reviewer',**parent(),spec=spec,review_sha256=preview['review_sha256'])
        child=document(worker['child_id'])
        initial=parent()
        f.begin('run',**parent(),**exact(uncertain),timeout=30)
        interrupt_fixture(f,2)
        first,second=source.read_bytes(),child.read_bytes()

        f.start('after-ordinary')
        cold=observe()
        f.check('First cold snapshot distinguishes reply, possible submission, queued input and isolated child',
                cold['counts']==dict(response_confirmed=1,uncertain_on_open=1,held_on_open=1,
                                     review_ready=1,saved_context=1)
                and not cold['queue']['input_owner_open'] and not cold['child_queues_opened'])
        f.check('Cold inspection changes neither document and starts no work',
                source.read_bytes()==first and child.read_bytes()==second and len(f.packets())==2)
        f.call('recovery_overview',**initial,version=None,offset=0,limit=25,success=False)
        selected=next(r for r in cold['rows'] if r.get('entry_id')==uncertain['entry_id'])
        opening=dict(**parent(),version=cold['version'],offset=cold['rows'].index(selected),target=owner_target(selected))
        link=f.cli('open_recovery_target',**opening,acknowledge_open=True)
        f.check('Confirmed opening acquires only this parent and never sends',
                link['input']['phase']=='uncertain' and not link['was_open'] and link['is_open']
                and link['input']['entry_id']==uncertain['entry_id'] and child.read_bytes()==second and len(f.packets())==2)
        f.call('open_recovery_target',**opening,acknowledge_open=True,success=False)
        rows=inputs()
        pending=rows[uncertain['entry_id']]
        f.check('Actual open matches both predictions without automatic FIFO restoration',
                pending['phase']=='uncertain' and pending['request_started']
                and rows[held['entry_id']]['phase']=='held' and not any(x['in_session_queue'] for x in rows.values()))
        f.call('recovery_overview',**parent(),version=cold['version'],offset=0,limit=25,success=False)
        retry(pending,False)
        retry(rows[success['entry_id']],True)
        f.call('run',**parent(),**exact(uncertain),timeout=3,success=False)
        f.check('Duplicate enqueue, stale owner and unacknowledged retry cannot repeat delivery',
                f.call('enqueue',**parent(),**fields[1])['duplicate_suppressed'] and len(f.packets())==2)
        def reviewer():return dict(**parent(),worker_id=worker['worker_id'])
        view=f.call('reviewer_status',**reviewer())
        f.check('Only a never-claimed reviewer can be queued again',view['status']=='held' and view['can_requeue'])
        again=f.call('requeue_reviewer',**reviewer(),version=view['version'])
        f.begin('run_reviewer',**reviewer(),version=again['version'],timeout=30)
        interrupt_fixture(f,3)
        first,second=source.read_bytes(),child.read_bytes()

        f.start('after-reviewer')
        cold=observe()
        f.check('Parent journal records interrupted review without opening the child',
                cold['counts']==dict(response_confirmed=1,uncertain=1,held=1,review_dispatch=1,saved_context=1)
                and not cold['queue']['input_owner_open'] and not cold['child_queues_opened']
                and source.read_bytes()==first and child.read_bytes()==second)
        record=next(r for r in cold['rows'] if r['kind']=='reviewer')
        link=f.call('open_recovery_target',**parent(),offset=cold['rows'].index(record),
                    target=owner_target(record),version=cold['version'],acknowledge_open=True)
        view=link['reviewer']
        f.check('Reviewer inspection leaves its parent queue unopened',
                source.read_bytes()==first and not observe()['queue']['input_owner_open'] and not link['was_open'])
        f.check('Interrupted child cannot be rerun or mistaken for a result',
                view['status']=='uncertain' and not view['can_run'] and not view['can_requeue']
                and not view['result_reference'])
        f.call('run_reviewer',**reviewer(),version=view['version'],timeout=3,success=False)
        f.call('requeue_reviewer',**reviewer(),version=view['version'],success=False)
        rows=inputs()
        wait=rows[held['entry_id']]
        retried=retry(wait,False,success=True)
        retry(wait,False)
        f.check('Fresh held retry changes one attempt only and still does not run',
                retried['attempt']==2 and retried['in_session_queue'] and len(f.packets())==3)
        f.check('Saved context remains unselected and unchanged throughout',
                f.call('context',**parent())==saved and 'NEVER_SENT' not in str(f.packets()))
        f.shutdown()

        # Exact earlier bytes from this same disposable catalog only. Its transcript
        # still retains the successful terminal and the interrupted submission.
        document(chat).write_bytes(earlier)
        f.start('after-rollback')
        rollback=observe()
        f.check('Older document conflicts with a completed reply and a missing submission',
                rollback['counts'].get('delivery_conflict')==1 and rollback['counts'].get('submission_gap')==1
                and source.read_bytes()==earlier and not rollback['queue']['input_owner_open'])
        rows=inputs()
        prior=source.read_bytes()
        retry(rows[success['entry_id']],False)
        retry(rows[success['entry_id']],True)
        retry(rows[uncertain['entry_id']],False)
        f.check('Rejected retries leave durable evidence unmodified',source.read_bytes()==prior)
        f.check('Only the three explicit simulated submissions reached transport',
                len(f.packets())==3 and 'UNSENT' not in str(f.packets()))
        f.shutdown()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',required=True,type=Path)
    run(parser.parse_args().report)
