"""Operator-only controller access to existing scoped Chat owners and receipts."""
import base64
from copy import deepcopy
import json
import math
import multiprocessing
import os
from pathlib import Path
import re
import threading
import uuid

from aurora_agent_manifest import _unique_object, _root
from aurora_chat_catalog import ChatCatalog, ID, _request_id, _title
from aurora_chat_inputs import checked_identity
from aurora_chat_settings import ChatSettingsPlan, normalized_overrides
from aurora_chat_context import normalize_context, context_reference
from aurora_chat_context_sharing import (ACTIONS as COPY_ACTIONS, READ_ACTIONS as COPY_READS,
    checked_copy_plan, share_references)
from aurora_chat_project_shelves import MAX_PAGE as PROJECT_PAGE, checked_plan as checked_shelf_plan, curator
from aurora_chat_project_copy import checked_project_copy
from aurora_chat_project_references import (ACTIONS as PROJECT_ACTIONS, LISTS as PROJECT_LISTS,
    READS as PROJECT_READS, project_request)
from aurora_chat_reviewer_handoff import (ACTIONS as HANDOFF_ACTIONS, READS as HANDOFF_READS,
    checked_handoff, reviewer_handoff)
from aurora_chat_reader_policy import checked_reader_policy
from aurora_chat_console import ChatReadConsole, parse_console_request, RESULT as CONSOLE_RESULT
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled

COMMAND='CHAT_WORKSPACE'
SIGNATURE='CHAT_WORKSPACE(request_json_base64url)'
SUMMARY=('Operator-only scoped Chats: catalog/preferences/context, frozen inputs, exact FIFO text or opt-in '
         'own-history/selected-workspace reads, temporary reviewers, approved result excerpts, edit proposals, bounded originals, recovery overview and confirmed owner inspection, context previews, reviewed reference copies, project shelves and a read-only console. No automatic wake/replay or general command execution.')
SCHEMA='aurora.chat-operator.v1'
MAX_REQUEST_BYTES=24576
COMMON=('session_id','owner_id')
FIELDS={
    'status':(), 'open':('session_id','root'), 'close':COMMON,
    'list':(*COMMON,'offset','limit'), 'create':(*COMMON,'title','request_id'),
    'preview_reviewer':(*COMMON,'chat_id','spec'),
    'create_reviewer':(*COMMON,'chat_id','spec','review_sha256'),
    'reviewers':(*COMMON,'chat_id','offset','limit'),
    'reviewer_status':(*COMMON,'chat_id','worker_id'),
    'sync_reviewer':(*COMMON,'chat_id','worker_id','version'),
    'run_reviewer':(*COMMON,'chat_id','worker_id','version','timeout'),
    'stop_reviewer':(*COMMON,'chat_id','worker_id','version'),
    'requeue_reviewer':(*COMMON,'chat_id','worker_id','version'),
    'close_reviewer':(*COMMON,'chat_id','worker_id','version'),
    'read_reviewer_result':(*COMMON,'chat_id','worker_id','version','offset','limit'),
    'preview_reviewer_handoff':(*COMMON,'chat_id','handoff','version'),
    'save_reviewer_handoff':(*COMMON,'chat_id','handoff','version','review_sha256'),
    'inspect_reviewer_handoff':(*COMMON,'chat_id','handoff'),
    'preferences':(*COMMON,'chat_id'),
    'save_preferences':(*COMMON,'chat_id','overrides','version','request_id'),
    'inspect_preferences_save':(*COMMON,'chat_id','overrides','version','request_id'),
    'plan':(*COMMON,'chat_id','request_overrides'),
    'enqueue':(*COMMON,'chat_id','identity','text','plan'),
    'inputs':(*COMMON,'chat_id','offset','limit'), 'history':(*COMMON,'chat_id','after','limit'),
    'recovery_overview':(*COMMON,'chat_id','offset','limit','version'),
    'open_recovery_target':(*COMMON,'chat_id','offset','version','target','acknowledge_open'),
    'read_original':(*COMMON,'chat_id','event_id','event_hash','offset','limit'),
    'run':(*COMMON,'chat_id','entry_id','version','timeout'),
    'cancel_input':(*COMMON,'chat_id','entry_id','version'),
    'retry_input':(*COMMON,'chat_id','entry_id','version','allow_uncertain'),
    'cancel_run':(*COMMON,'chat_id','entry_id'),
    'context':(*COMMON,'chat_id'),
    'context_shelf':(*COMMON,'chat_id','context_reference','offset','limit','version'),
    'preview_context':(*COMMON,'chat_id','selection','offset','limit','version'),
    'read_context_preview':(*COMMON,'chat_id','selection','version','message_index','offset','limit'),
    'context_request_evidence':(*COMMON,'chat_id','turn_id'),
    'project_chats':(*COMMON,'chat_id','offset','limit','version'),
    'project_shelves':(*COMMON,'chat_id','offset','limit','version'),
    'project_sources':(*COMMON,'chat_id','source_chat_id'),
    'read_project_source':(*COMMON,'chat_id','source_chat_id','context_reference','reference_index','offset','limit'),
    'preview_project_shelf':(*COMMON,'chat_id','shelf_plan','request_id'),
    'save_project_shelf':(*COMMON,'chat_id','shelf_plan','request_id','review_sha256'),
    'inspect_project_shelf_save':(*COMMON,'chat_id','shelf_plan','request_id','review_sha256'),
    'project_shelf':(*COMMON,'chat_id','shelf_id','version'),
    'read_project_reference':(*COMMON,'chat_id','shelf_id','version','side','context_reference','reference_index','offset','limit'),
    'preview_project_copy':(*COMMON,'chat_id','project_copy_plan','request_id'),
    'apply_project_copy':(*COMMON,'chat_id','project_copy_plan','request_id','review_sha256'),
    'inspect_project_copy':(*COMMON,'chat_id','project_copy_plan','request_id','review_sha256'),
    'shared_references':(*COMMON,'chat_id','source_chat_id'),
    'read_shared_reference':(*COMMON,'chat_id','source_chat_id','side','context_reference','reference_index','offset','limit'),
    'preview_context_copy':(*COMMON,'chat_id','copy_plan','request_id'),
    'apply_context_copy':(*COMMON,'chat_id','copy_plan','review_sha256','request_id'),
    'inspect_context_copy':(*COMMON,'chat_id','copy_plan','review_sha256','request_id'),
    'save_context':(*COMMON,'chat_id','config','version','request_id'),
    'inspect_context_save':(*COMMON,'chat_id','config','version','request_id'),
    'enqueue_context':(*COMMON,'chat_id','identity','text','plan','context_reference'),
    'enqueue_reader':(*COMMON,'chat_id','identity','text','plan','context_reference','reader_policy'),
    'run_reader':(*COMMON,'chat_id','entry_id','version','timeout'),
    'reader_status':(*COMMON,'chat_id','entry_id','version'),
    'prepare_workspace':(*COMMON,'chat_id','sources','workspace_policy','selection_revision'),
    'enqueue_workspace':(*COMMON,'chat_id','identity','text','plan','context_reference','workspace_selection'),
    'run_workspace':(*COMMON,'chat_id','entry_id','version','timeout'),
    'workspace_status':(*COMMON,'chat_id','entry_id','version'),
    'prepare_edit':(*COMMON,'chat_id','sources','workspace_policy','selection_revision','target_id','editor_policy','max_target_bytes','max_replacement_bytes'),
    'enqueue_edit':(*COMMON,'chat_id','identity','text','plan','context_reference','workspace_selection','edit_selection'),
    'run_edit':(*COMMON,'chat_id','entry_id','version','timeout'),
    'edit_status':(*COMMON,'chat_id','entry_id','version'),
    'preview_edit':(*COMMON,'chat_id','candidate_reference','editor_policy'),
    'read_edit_preview':(*COMMON,'chat_id','preview_id','section','offset','limit'),
    'discard_edit_preview':(*COMMON,'chat_id','preview_id'),
    'apply_edit':(*COMMON,'chat_id','preview_id','review_sha256'),
    'edit_application_status':(*COMMON,'chat_id','candidate_reference'),
    'sync_edit_application':(*COMMON,'chat_id','candidate_reference'),
    'browse_workspace':(*COMMON,'chat_id','anchor','directory'),
    'discover_workspace':(*COMMON,'chat_id','anchor','paths'),
    'responses':(*COMMON,'chat_id'),
    'reset_responses':(*COMMON,'chat_id','version','acknowledge_uncertain'),
    'console_open':COMMON,
    'console_state':(*COMMON,'console_id'),
    'console_request':(*COMMON,'console_id','request_id','request'),
    'console_result':(*COMMON,'console_id','result_id'),
    'console_request_status':(*COMMON,'console_id','request_id'),
    'console_close':(*COMMON,'console_id'),
}
READS={'status','list','preferences','inspect_preferences_save','plan','inputs','history','read_original','context','inspect_context_save','responses','reader_status'}
READS.update(('console_open','console_state','console_request','console_result','console_request_status','console_close'))
READS.update(('prepare_workspace','workspace_status','prepare_edit','edit_status'))
READS.update(('browse_workspace','discover_workspace','preview_edit','read_edit_preview','discard_edit_preview','edit_application_status'))
READS.update(('context_shelf','preview_context','read_context_preview','context_request_evidence'))
READS.update(COPY_READS)
READS.update(PROJECT_READS)
READS.update(HANDOFF_READS)
READS.update(('recovery_overview','open_recovery_target'))
READS.update(('preview_reviewer','reviewers','reviewer_status','read_reviewer_result'))


def validate_request(value):
    if type(value) is not dict or type(value.get('action')) is not str or value['action'] not in FIELDS:raise ValueError('Unknown Chat action.')
    action=value['action']
    if set(value)!={'action',*FIELDS[action]}:raise ValueError('Fields must exactly match the Chat action.')
    if len(canonical(value))>MAX_REQUEST_BYTES:raise ValueError('Chat operator request exceeds24 KiB.')
    for key in FIELDS[action]:
        item=value[key]
        if key in ('offset','after','limit','message_index'):
            if action in PROJECT_LISTS and key=='limit':
                if type(item) is not int or not 1<=item<=PROJECT_PAGE:raise ValueError('Project page limit is 1 to 20.')
                continue
            if action=='recovery_overview' and key=='limit':
                from aurora_chat_recovery_overview import PAGE_LIMIT
                if type(item) is not int or not 1<=item<=PAGE_LIMIT:raise ValueError('Recovery page limit is 1 to 25.')
                continue
            high=2048 if key=='limit' and action in ('read_original','read_edit_preview','read_context_preview','read_reviewer_result','read_shared_reference','read_project_source','read_project_reference') else 50 if key=='limit' and action in ('context_shelf','preview_context') else 20 if key=='limit' and action=='reviewers' else 100 if key=='limit' else 2**31-1
            if type(item) is not int or not (1 if key=='limit' else 0)<=item<=high:raise ValueError('Invalid page bounds.')
        elif key=='target' and action=='open_recovery_target':
            from aurora_chat_recovery_overview import checked_owner_target
            checked_owner_target(item)
        elif key=='acknowledge_open':
            if item is not True:raise ValueError('Explicit consent to open this recovery owner is required.')
        elif key=='spec':
            from aurora_chat_worker_material import checked_spec
            checked_spec(item)
        elif key=='worker_id':
            from aurora_chat_worker_material import WORKER_ID
            if type(item) is not str or not WORKER_ID.fullmatch(item):raise ValueError('Select an exact reviewer ID.')
        elif key=='selection':
            from aurora_chat_context_preview import validate_selection
            validate_selection(item)
        elif key=='turn_id':
            if type(item) is not str or not re.fullmatch('turn-[0-9a-f]{32}',item):raise ValueError('Exact ordinary turn ID required.')
        elif key=='timeout':
            if type(item) not in (int,float) or not math.isfinite(item) or not .05<=item<=120:raise ValueError('Use timeout .05..120.')
        elif key in ('allow_uncertain','acknowledge_uncertain'):
            if type(item) is not bool:raise ValueError('Uncertainty acknowledgement must be Boolean.')
        elif key in ('overrides','request_overrides'):normalized_overrides(item)
        elif key=='config':normalize_context(item)
        elif key=='context_reference':
            if not (action in ('enqueue_reader','enqueue_workspace','enqueue_edit','context_shelf') and item is None):context_reference(item)
        elif key=='target_id':
            from aurora_chat_workspace_policy import _handle
            _handle(item)
        elif key=='editor_policy':
            if item not in ('unknown','disk_only_authorized'):raise ValueError('Choose unknown or explicit disk-only editor policy.')
        elif key in ('max_target_bytes','max_replacement_bytes'):
            if not (key=='max_replacement_bytes' and item is None):
                if type(item) is not int or not 1<=item<=8192:raise ValueError('Edit bounds must be1..8192 bytes.')
        elif key=='edit_selection':
            from aurora_chat_workspace_edit_policy import checked_edit_selection
            checked_edit_selection(item,value['workspace_selection'])
        elif key=='candidate_reference':
            if type(item) is not dict or set(item)!={'event_id','event_hash'} or not re.fullmatch('h-[0-9a-f]{64}',str(item.get('event_id'))) or not re.fullmatch('[0-9a-f]{64}',str(item.get('event_hash'))):raise ValueError('Exact candidate reference required.')
        elif key=='preview_id':
            if type(item) is not str or not re.fullmatch('[0-9a-f]{32}',item):raise ValueError('Exact current preview ID required.')
        elif key=='review_sha256':
            if type(item) is not str or not re.fullmatch('[0-9a-f]{64}',item):raise ValueError('Exact review digest required.')
        elif key=='section':
            if item not in ('before','after','diff'):raise ValueError('Choose before/after/diff.')
        elif key=='reader_policy':checked_reader_policy(item)
        elif key=='workspace_policy':
            from aurora_chat_workspace_policy import checked_workspace_policy
            checked_workspace_policy(item)
        elif key=='sources':
            from aurora_chat_workspace_policy import workspace_manifest
            workspace_manifest(item)
        elif key=='anchor':
            from aurora_chat_workspace_discovery import checked_anchor
            if not (action=='browse_workspace' and item is None):checked_anchor(item)
        elif key=='directory':
            from aurora_chat_workspace_discovery import relative_path
            relative_path(item,directory=True)
        elif key=='paths':
            from aurora_chat_workspace_discovery import checked_paths
            checked_paths(item)
        elif key=='selection_revision':
            if type(item) is not int or not 1<=item<=2**53-1:raise ValueError('Positive bounded selection revision required.')
        elif key=='workspace_selection':
            from aurora_chat_workspace_policy import checked_workspace_selection
            if type(item) is not dict:raise ValueError('Exact prepared workspace selection required.')
            checked_workspace_selection(item,item.get('scope'))
        elif key=='request':parse_console_request(item)
        elif key=='console_id':
            if type(item) is not str or not re.fullmatch('[0-9a-f]{32}',item):raise ValueError('Exact console session required.')
        elif key=='result_id':
            if type(item) is not str or not CONSOLE_RESULT.fullmatch(item):raise ValueError('Exact console result ID required.')
        elif key=='identity':checked_identity(item)
        elif key=='plan':
            if type(item) is not dict:raise ValueError('Supply the exact frozen plan object.')
        elif key=='handoff':checked_handoff(item)
        elif key=='shelf_plan':checked_shelf_plan(item,value['chat_id'])
        elif key=='shelf_id':curator(item)
        elif key=='project_copy_plan':checked_project_copy(item)
        elif key=='copy_plan':checked_copy_plan(item,value['chat_id'])
        elif key=='side':
            if item not in ('source','destination'):raise ValueError('Choose source or destination.')
        elif key=='reference_index':
            if type(item) is not int or not 0<=item<8:raise ValueError('Reference index must be 0 to 7.')
        elif key=='source_chat_id':
            if (type(item) is not str or not ID.fullmatch(item)
                    or (item==value['chat_id'] and action not in ('project_sources','read_project_source'))):
                raise ValueError('Choose another ordinary Chat in this catalog.')
        elif key=='chat_id':
            if type(item) is not str or not ID.fullmatch(item):raise ValueError('Exact Chat ID required.')
        elif key in ('version','event_hash','entry_id'):
            if key=='version' and action in ('context_shelf','preview_context','recovery_overview',*PROJECT_LISTS) and item is None:
                if value['offset']!=0:raise ValueError('Continuation pages require an exact version.')
                continue
            if type(item) is not str or not re.fullmatch('[0-9a-f]{64}',item):raise ValueError('Exact digest required: '+key)
        elif key=='root':_root(item)
        elif key=='title':_title(item)
        elif key=='request_id':
            if action in ('console_request','console_request_status'):
                from aurora_worker_admission import identifier
                identifier(item,'console request_id')
            else:_request_id(item)
        elif key=='text':
            if type(item) is not str or not item.strip() or len(item)>8192:raise ValueError('Use nonempty text up to8192 characters.')
        elif type(item) is not str or not 1<=len(item)<=200 or any(ord(c)<32 for c in item):
            raise ValueError('Invalid Chat owner/event identity.')
    return deepcopy(value)


def parse_arguments(args):
    if type(args) not in (tuple,list) or len(args)!=1 or type(args[0]) is not str or len(args[0])>32768:
        raise ValueError(SIGNATURE)
    try:
        raw=base64.b64decode(args[0]+'='*(-len(args[0])%4),altchars=b'-_',validate=True)
        if len(raw)>MAX_REQUEST_BYTES:raise ValueError('Oversized request.')
        return validate_request(json.loads(raw,object_pairs_hook=_unique_object))
    except (UnicodeError,TypeError) as error:raise ValueError('Invalid Chat request encoding.') from error


def encode_request(action, **fields):
    value=validate_request(dict(action=action,**fields))
    token=base64.urlsafe_b64encode(canonical(value)).decode().rstrip('=')
    return f'{COMMAND}({token})'


def contract():
    return dict(parameter_validation='pre_dispatch',min_arguments=1,max_arguments=1,actor='operator_only',
        parameters=[dict(name='request_json_base64url',type='string',required=True,max_bytes=32768,
            guidance='status first; all later actions bind runtime session and exact selected owner. Actions: '+', '.join(FIELDS))],
        effects=SUMMARY,argument_style='positional',failure_stops_batch=True,
        batch_policy='Standalone controller command; no pending wrappers.',
        result=dict(protocol='aurora_memory_command_result_v1',receipt_field='memory_command_results',
            failure_policy='Preserve uncertain outcomes and duplicates; never retry automatically.'))


class ChatOperator:
    """One explicit catalog per controller; reuses runtime model/settings owners."""
    def __init__(self, runtime):
        self.runtime=runtime;self.pid=os.getpid();self.owner=None;self.owner_id=None;self.active=None;self.console=None;self.edit_applications=None

    def _controller(self):
        if self.pid!=os.getpid() or multiprocessing.current_process().name!='MainProcess' or threading.current_thread() is not threading.main_thread():
            raise ValueError('Chat workspace belongs to the runtime controller, not a command process.')

    def status(self):
        self._controller()
        return dict(schema=SCHEMA,session_id=self.runtime.COMMAND_LOG_SESSION_ID,owner_id=self.owner_id,
            root=str(self.owner.root) if self.owner else None,
            catalog_id=self.owner._marker['catalog_id'] if self.owner else None,
            owner_faulted=bool(self.owner and self.owner._faulted),
            active={k:v for k,v in self.active.items() if k!='token'} if self.active else None,
            source='operator_selection',scope='controller_session',capabilities=['text_chat','bounded_original_reads','frozen_context','api_retained_responses','own_chat_history_reader','reader_turn_inspection','readonly_chat_console','selected_workspace_reader','workspace_turn_inspection','workspace_file_discovery','selected_workspace_edit_generation','readonly_context_preview','reviewed_reference_copy','project_shelves','recovery_overview','open_recovery_target','temporary_reviewer_setup','reviewer_result_handoff','temporary_reviewer_run'],
            console_id=self.console.console_id if self.console is not None else None,
            command_execution='not_enabled',reader_execution='explicit_run_reader_only',workspace_execution='explicit_run_workspace_only',edit_execution='explicit_run_edit_proposal_only',edit_application='explicit_preview_apply_only',automatic_dispatch=False,restores_queue=False)

    def close(self):
        self._controller()
        if self.active is not None:raise ValueError('Cancel the exact active run and wait for its receipt before Close.')
        if self.owner and self.owner._worker_control:
            self.owner._worker_control._idle()
        if self.edit_applications is not None:self.edit_applications.close();self.edit_applications=None
        if self.owner is not None:self.owner.close()
        if self.console is not None:self.console.close()
        self.console=None
        self.owner=None;self.owner_id=None

    def execute(self,value,check,*,command_token=None):
        self._controller();check();rt=self.runtime;action=value['action']
        if action=='status':return self.status()
        if value['session_id']!=rt.COMMAND_LOG_SESSION_ID:raise ValueError('Runtime changed; refresh Chat status.')
        if action=='open':
            if self.owner is not None:raise ValueError('Close the selected catalog before opening another.')
            reserved=[];direct=getattr(rt,'DIRECT_TOOLS',None)
            if direct is not None:reserved=[str(direct.directory),direct.binding['workspace_root']]
            self.owner=ChatCatalog(value['root'],legacy_root=rt.script_directory,reserved_roots=reserved,allow_settings=True)
            self.owner_id=uuid.uuid4().hex
            return self.status()
        if self.owner is None or value['owner_id']!=self.owner_id:raise ValueError('Catalog owner changed; refresh Chat status.')
        if action=='cancel_run':
            if self.active and 'worker_id' in self.active:
                raise ValueError('Use Stop on the exact temporary reviewer and its original version.')
            if self.active is None or any(self.active[k]!=value[k] for k in ('chat_id','entry_id')):
                raise ValueError('No matching active Chat run; no unrelated work cancelled.')
            token=self.active['token']
            domain=rt.COMMAND_WORK if self.active.get('domain')=='command' else rt.MODEL_WORK
            domain.cancel_if_current(token,'Operator cancelled exact scoped Chat input.')
            return dict(self.status(),remote_cancellation_confirmed=False)
        if self.active is not None and action not in READS and action!='stop_reviewer':raise ValueError('Scoped Chat run is active; inspect or cancel it first.')
        if self.active is not None and action=='stop_reviewer' and self.active.get('worker_id')!=value['worker_id']:
            raise ValueError('Another Chat owns the active run.')
        if action=='close':self.close();return self.status()
        if action=='list':return self.owner.list_chats(offset=value['offset'],limit=value['limit'])
        if action=='create':return self.owner.create(value['title'],request_id=value['request_id'],check=check)
        if action.startswith('console_'):
            if action=='console_open':
                if self.console is None:self.console=ChatReadConsole(self.owner,prepare_plan=rt.prepare_scoped_chat_plan)
                return self.console.state()
            if self.console is None or value['console_id']!=self.console.console_id:raise ValueError('Console changed or closed; no automatic reopening.')
            if action=='console_state':return self.console.state()
            if action=='console_request':return self.console.run(value['request_id'],value['request'],check=check)
            if action=='console_result':return self.console.result(value['result_id'])
            if action=='console_request_status':return self.console.request_status(value['request_id'])
            if action=='console_close':
                console_id=self.console.console_id;self.console.close();self.console=None
                return dict(console_id=console_id,closed=True,persistent=False)
            raise ValueError('Unknown console action.')
        chat=value['chat_id']
        if action=='open_recovery_target':
            from aurora_chat_recovery_overview import open_recovery_target
            return open_recovery_target(rt,self.owner,chat,offset=value['offset'],version=value['version'],
                target=value['target'],acknowledge_open=value['acknowledge_open'],
                controller=dict(session_id=value['session_id'],owner_id=value['owner_id']),
                token=command_token or rt.COMMAND_WORK.current())
        if action=='recovery_overview':
            from aurora_chat_recovery_overview import recovery_overview
            return recovery_overview(self.owner,chat,offset=value['offset'],limit=value['limit'],
                version=value['version'],controller=dict(session_id=value['session_id'],owner_id=value['owner_id']),
                token=rt.COMMAND_WORK.current())
        if action in PROJECT_ACTIONS:
            return project_request(self.owner,chat,action,value,
                controller=dict(session_id=value['session_id'],owner_id=value['owner_id']),
                check=check,token=command_token or rt.COMMAND_WORK.current())
        if action in HANDOFF_ACTIONS:
            from aurora_chat_workers import TemporaryReviewers
            workers=self.owner._worker_control or TemporaryReviewers(rt,self.owner)
            return reviewer_handoff(workers,chat,action,value,
                controller=dict(session_id=value['session_id'],owner_id=value['owner_id']),
                check=check,work_token=rt.COMMAND_WORK.current())
        if action in ('preview_reviewer','create_reviewer','reviewers','reviewer_status','sync_reviewer',
                      'run_reviewer','stop_reviewer','requeue_reviewer','close_reviewer','read_reviewer_result'):
            from aurora_chat_workers import TemporaryReviewers
            workers = self.owner._worker_control or TemporaryReviewers(rt, self.owner)
            if action=='preview_reviewer':return workers.preview(chat, value['spec'])
            if action=='create_reviewer':return workers.create(chat, value['spec'], value['review_sha256'], check=check)
            if action=='reviewers':return workers.list(chat, offset=value['offset'], limit=value['limit'])
            if action=='reviewer_status':return workers.inspect(chat, value['worker_id'])
            args = (chat, value['worker_id'], value['version'])
            if action=='read_reviewer_result':return workers.read_result(*args, offset=value['offset'], limit=value['limit'])
            if action=='run_reviewer':
                selected = workers.inspect(chat, value['worker_id'])
                self.active = dict(chat_id=selected['child_id'], parent_id=chat, worker_id=value['worker_id'],
                                   entry_id=selected['entry_id'], stop_version=value['version'], token=rt.MODEL_WORK.current())
                try:return workers.run(*args, timeout=value['timeout'], check=check)
                finally:self.active=None
            operation = {'sync_reviewer':workers.reconcile, 'stop_reviewer':workers.stop,
                         'requeue_reviewer':workers.requeue, 'close_reviewer':workers.close}[action]
            return operation(*args, check=check)
        if action not in READS or action in ('prepare_workspace','prepare_edit','browse_workspace','discover_workspace','preview_edit'):
            self.owner.require_ordinary(chat)
        if action in ('preview_edit','read_edit_preview','discard_edit_preview','apply_edit','edit_application_status','sync_edit_application'):
            from aurora_chat_edit_applications import ChatEditApplications
            if self.edit_applications is None:self.edit_applications=ChatEditApplications(rt,self.owner)
            app=self.edit_applications
            if action=='preview_edit':return app.preview(chat,value['candidate_reference'],editor_policy=value['editor_policy'],check=check)
            if action=='edit_application_status':return app.status(chat,value['candidate_reference'])
            if action=='sync_edit_application':return app.sync(chat,value['candidate_reference'])
            ticket=app._ticket(value['preview_id'])
            if ticket['history'].chat_id!=chat:raise ValueError('Preview belongs to a different Chat.')
            if action=='read_edit_preview':return app.read_preview(value['preview_id'],value['section'],value['offset'],value['limit'])
            if action=='discard_edit_preview':return app.discard(value['preview_id'])
            self.active=dict(chat_id=chat,entry_id=ticket['event']['payload']['binding']['entry_id'],token=rt.COMMAND_WORK.current(),domain='command')
            try:return app.apply(value['preview_id'],value['review_sha256'],check=check)
            finally:self.active=None
        if action in COPY_ACTIONS:
            return share_references(self.owner,chat,action,value,
                owner=dict(session_id=value['session_id'],owner_id=value['owner_id']),
                check=check,work_token=rt.COMMAND_WORK.current())
        if action in ('context_shelf','preview_context','read_context_preview','context_request_evidence'):
            from aurora_chat_context_preview import observe_context
            return observe_context(rt,self.owner,chat,action,{k:value[k] for k in FIELDS[action] if k not in (*COMMON,'chat_id')},
                controller_scope=dict(session_id=value['session_id'],owner_id=value['owner_id']),check=check)
        if action=='responses':return self.owner.open_history(chat).responses_owner().snapshot()
        if action=='reset_responses':return self.owner.open_history(chat).responses_owner().reset(value['version'],
            acknowledge_uncertain=value['acknowledge_uncertain'],check=check)
        if action=='context':return self.owner.open_history(chat).context()
        if action=='inspect_context_save':return self.owner.open_history(chat).inspect_context_save(value['config'],expected_version=value['version'],request_id=value['request_id'])
        if action=='save_context':return self.owner.open_history(chat).save_context(value['config'],
            expected_version=value['version'],request_id=value['request_id'],check=check)
        if action=='preferences':return self.owner.settings.inspect(chat)
        if action=='inspect_preferences_save':return self.owner.settings.inspect_save(chat,value['overrides'],expected_version=value['version'],request_id=value['request_id'])
        if action=='save_preferences':return self.owner.settings.save(chat,value['overrides'],expected_version=value['version'],request_id=value['request_id'],check=check)
        if action=='plan':
            plan=rt.prepare_scoped_chat_plan(self.owner,chat,request_overrides=value['request_overrides'])
            return dict(plan=plan.to_dict(),plan_sha256=plan.sha256,provider_access='not_checked')
        if action in ('history','read_original'):
            history=self.owner.open_history(chat)
            if action=='history':return history.inspect(after=value['after'],limit=value['limit'])
            return history.read_excerpt(value['event_id'],value['event_hash'],offset=value['offset'],limit=value['limit'])
        channel=self.owner.open_inputs(chat)
        if action in ('browse_workspace','discover_workspace'):
            from aurora_chat_workspace_discovery import execute_observation
            return execute_observation(rt,self.owner,chat,action,{k:value[k] for k in ('anchor','directory') if k in value} if action=='browse_workspace' else
                dict(anchor=value['anchor'],paths=value['paths']),check=check)
        if action=='inputs':return channel.inspect(offset=value['offset'],limit=value['limit'])
        if action=='prepare_edit':
            from aurora_chat_workspace_edit_runtime import prepare_workspace_edit_selection
            return prepare_workspace_edit_selection(rt,self.owner,chat,sources=value['sources'],policy=value['workspace_policy'],revision=value['selection_revision'],
                **{k:value[k] for k in ('target_id','editor_policy','max_target_bytes','max_replacement_bytes')},check=check)
        if action=='enqueue_edit':
            from aurora_chat_workspace_edit_runtime import enqueue_workspace_edit
            return enqueue_workspace_edit(rt,self.owner,chat,value,check=check,work_token=command_token)
        if action=='edit_status':
            from aurora_chat_workspace_edit_runtime import inspect_workspace_edit
            return inspect_workspace_edit(self.owner,chat,value['entry_id'],value['version'])
        if action=='prepare_workspace':
            from aurora_chat_workspace_runtime import prepare_workspace_selection
            return prepare_workspace_selection(rt,self.owner,chat,sources=value['sources'],policy=value['workspace_policy'],revision=value['selection_revision'],check=check)
        if action=='enqueue_workspace':
            from aurora_chat_workspace_policy import checked_workspace_selection
            from aurora_chat_workspace_runtime import _selected_service,check_workspace_association
            selected=checked_workspace_selection(value['workspace_selection'],channel.scope)
            check_workspace_association(rt,self.owner,_selected_service(rt),selected)
            return channel.enqueue(value['text'],identity=value['identity'],plan=ChatSettingsPlan(canonical(value['plan'])),
                context=value['context_reference'],workspace_selection=selected,check=check,work_token=command_token)
        if action=='workspace_status':
            from aurora_chat_workspace_lifecycle import inspect_workspace_turn
            with self.owner._lock:
                original=channel.read(value['entry_id'],value['version']);row=channel._row(value['entry_id'],value['version'])
                if 'workspace_task' not in original or 'workspace_edit_task' in original:raise ValueError('Select a read-only workspace input; use edit_status for proposals.')
                history=self.owner.open_history(chat);state=history._load();key=(original['workspace_task']['task_id'],row['attempt'])
                life=state.get('workspace_lifecycle',{}).get(key)
                selection=deepcopy(original['workspace_task']['selection'])
                if life is None:
                    return dict(scope=deepcopy(channel.scope),selection=selection,status='not_recorded',entry_id=value['entry_id'],input_version=value['version'],input_phase=row['phase'],request_count=0,
                        submission_count=0,tool_call_count=0,recorded_results=0,pending_calls=0,emitted_result_bytes=0,call_evidence=[],replay_attempted=False,runtime_activation=False)
                view=inspect_workspace_turn(history,life['binding']);view.pop('output_text')
                calls=[e for (attempt,_),e in state.get('workspace_calls',{}).items() if attempt==key]
                results=[state['workspace_results'][e['event_id']] for e in calls if e['event_id'] in state.get('workspace_results',{})]
                evidence=[]
                for event in calls:
                    result=state.get('workspace_results',{}).get(event['event_id']);ref=lambda e:{k:e[k] for k in ('event_id','event_hash')}
                    evidence.append(dict(call_id=event['payload']['call']['call_id'],operation=event['payload']['call']['operation'],
                        response_reference=deepcopy(event['payload']['response_reference']),call_reference=ref(event),
                        result_reference=ref(result) if result else None,status='saved' if result else 'publication_gap'))
                return dict(view,selection=selection,entry_id=value['entry_id'],input_version=value['version'],input_phase=row['phase'],tool_call_count=len(calls),
                    recorded_results=len(results),pending_calls=len(calls)-len(results),call_evidence=evidence,emitted_result_bytes=sum(len(canonical(e['payload']['result'])) for e in results))
        if action=='reader_status':
            from aurora_chat_reader_lifecycle import inspect_reader_turn
            with self.owner._lock:
                original=channel.read(value['entry_id'],value['version'])
                if 'reader_task' not in original:raise ValueError('Select a reader input.')
                row=channel._row(value['entry_id'],value['version']);history=self.owner.open_history(chat);state=history._load()
                key=(original['reader_task']['task_id'],row['attempt']);life=state.get('reader_lifecycle',{}).get(key)
                binding=life['binding'] if life else channel.reader_binding(value['entry_id'],value['version'])
                view=inspect_reader_turn(history,binding);view.pop('output_text')
                calls=[e for (attempt,_),e in state.get('reader_calls',{}).items() if attempt==key]
                results=[state['reader_results'][e['event_id']] for e in calls if e['event_id'] in state.get('reader_results',{})]
                return dict(view,entry_id=value['entry_id'],input_version=value['version'],input_phase=row['phase'],
                    tool_call_count=len(calls),recorded_results=len(results),pending_calls=len(calls)-len(results),
                    emitted_result_bytes=sum(len(canonical(e['payload']['result'])) for e in results))
        if action=='enqueue':return channel.enqueue(value['text'],identity=value['identity'],plan=ChatSettingsPlan(canonical(value['plan'])),check=check,work_token=command_token)
        if action=='enqueue_context':return channel.enqueue(value['text'],identity=value['identity'],
            plan=ChatSettingsPlan(canonical(value['plan'])),context=value['context_reference'],check=check,work_token=command_token)
        if action=='enqueue_reader':return channel.enqueue(value['text'],identity=value['identity'],
            plan=ChatSettingsPlan(canonical(value['plan'])),context=value['context_reference'],reader_policy=value['reader_policy'],check=check,work_token=command_token)
        if action=='cancel_input':return channel.cancel(value['entry_id'],value['version'],work_token=command_token)
        if action=='retry_input':return channel.retry(value['entry_id'],value['version'],allow_uncertain=value['allow_uncertain'],work_token=command_token)
        if action in ('run','run_reader','run_workspace','run_edit'):
            self.active=dict(chat_id=chat,entry_id=value['entry_id'],token=rt.MODEL_WORK.current())
            try:
                run=(rt.run_scoped_workspace_edit_input if action=='run_edit' else rt.run_scoped_workspace_input if action=='run_workspace' else rt.run_scoped_reader_input if action=='run_reader' else rt.run_scoped_chat_input)
                result=run(self.owner,chat,value['entry_id'],value['version'],timeout=value['timeout'])
                result.pop('output_text')  # Original text is available only via an explicit bounded read.
                if action=='run':
                    context=result['context'];context['source_reference_count']=len(context.pop('sources'))
                    context['omitted_input_count']=len(context.pop('omitted_input_ids'))
                return result
            finally:self.active=None
        raise ValueError('Unknown Chat action.')


def execute(runtime,args,is_user):
    result=dict(schema_version='aurora_memory_command_result_v1',command=COMMAND,success=False,effect_status='not_applied')
    entered=False;action=None
    try:
        if not is_user or not runtime.is_operator_authorized():raise ValueError('Chat workspace controls are operator-only.')
        value=parse_arguments(args);action=value['action'];result['action']=action
        token=runtime.COMMAND_WORK.current()
        if action not in READS and action not in ('close','cancel_input','cancel_run','stop_reviewer','close_reviewer'):
            runtime.require_runtime_setting_unlocked('execution','Chat workspace')
        service=getattr(runtime,'CHAT_OPERATOR',None)
        if service is None:service=ChatOperator(runtime);runtime.CHAT_OPERATOR=service
        entered=True;view=service.execute(value,token.check,command_token=token)
        decision=view.get('decision');success=decision not in ('request_conflict','duplicate_uncertain','rejected') and not (action in ('apply_edit','sync_edit_application') and view.get('status')=='uncertain')
        result.update(success=success,effect_status='observed' if success else 'uncertain',readback=view)
    except WorkCancelled:raise
    except Exception as error:
        result.update(error_type=type(error).__name__,reason=str(error)[:500] if isinstance(error,ValueError) else
            'Chat operation unavailable; inspect its original input/receipt before any retry.',
            effect_status='uncertain' if entered and (action not in READS or action=='open_recovery_target') else 'not_applied')
    return result


def close_runtime_chats(runtime):
    try:
        service=getattr(runtime,'CHAT_OPERATOR',None)
        if service is not None:service.close()
        return True
    except Exception:return False
