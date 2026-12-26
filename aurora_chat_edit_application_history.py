"""Typed application linkage in ChatHistory; execution authority remains the direct journal."""
from copy import deepcopy
import hashlib
import json

from aurora_chat_workspace_results import _event
from aurora_chat_workspace_lifecycle import _life,_ref
from aurora_direct_contract import prepare_direct_request
from aurora_direct_write_guard import target_key
from aurora_execution_history import canonical

INTENT='chat_workspace_edit_application'
RESULT='chat_workspace_edit_application_result'


def completed_candidate(state,scope,reference):
    event=_event(state,reference,'chat_workspace_edit_candidate');p=event['payload'];binding=p['binding']
    if binding['scope']!=scope:raise ValueError('Foreign proposal scope.')
    life=_life(state,binding)
    if not life or not life['terminal'] or life['terminal']['payload']['outcome']!='proposed' or life['terminal']['payload']['final_reference']!=reference:
        raise ValueError('Complete proposed terminal required, not a staged candidate.')
    source=state['inputs'][binding['entry_id']]['payload']['input'];selection=source['workspace_task']['selection'];candidate=p['candidate']
    plan=prepare_direct_request(canonical(candidate['direct_request']),binding_raw=canonical(selection['direct_binding']))
    if hashlib.sha256(plan.wire).hexdigest()!=candidate['intent_sha256']:raise ValueError('Candidate intent mismatch.')
    return event,selection,plan


def admission_identity(plan):
    from aurora_control_plane import mutation_admission_id,mutation_command_digest
    from aurora_direct_routes import CLIENT_ID
    request=json.loads(plan.wire)['request']
    return dict(client_id=CLIENT_ID,request_id=request['request_id'],admission_id=mutation_admission_id(CLIENT_ID,request['request_id']),
                command_digest=mutation_command_digest(plan.admission_text()))


def verified_outcome(record,plan,key):
    """Validate an exact direct snapshot; missing terminal stays uncertain, never inferred."""
    expected=admission_identity(plan)
    if record is None:return 'not_attempted'
    admission=record.get('admission',{})
    if any(admission.get(k)!=v for k,v in expected.items()):raise ValueError('Direct reservation conflicts with this candidate.')
    stages=record.get('progress',[])
    guards=[p['payload'].get('target') for p in stages if p['progress_id']=='scoped_write_target']
    if guards and guards!=[key]:raise ValueError('Direct target fence differs from reviewed target.')
    terminal=record.get('terminal_receipt')
    if not terminal:return 'uncertain'
    if len(canonical(record))>32768:raise ValueError('Application evidence exceeds its metadata bound.')
    request=json.loads(plan.wire)['request']
    if (terminal.get('direct_intent')!=plan.review() or terminal.get('request_id')!=request['request_id']
            or terminal.get('message_id')!=request['job_id'] or terminal.get('client_id')!=expected['client_id']
            or terminal.get('command_digest')!=expected['command_digest'] or terminal.get('mutation_admission_id')!=expected['admission_id']
            or terminal.get('terminal') is not True or terminal.get('durable_completion') is not True):
        raise ValueError('Exact durable direct terminal required.')
    from aurora_direct_evidence import direct_evidence_identity,evaluate_direct_evidence
    review=terminal.get('direct_evidence',{});status=terminal.get('status')
    kind='file_written' if status=='file_written' else 'not_started' if status=='not_dispatched' else None
    if kind is None:return 'uncertain'
    evidence=dict(**direct_evidence_identity(plan),kind=kind,output=None,details=review.get('observed_details'))
    checked=evaluate_direct_evidence(plan,canonical(evidence),current_binding_raw=canonical(json.loads(plan.wire)['binding']),
                                    dispatch_state='sent' if kind=='file_written' else 'not_sent')
    if checked!=review:raise ValueError('Terminal evidence differs from exact application intent.')
    if kind=='file_written':
        observed=[p['payload'].get('observation') for p in stages if p['progress_id']=='direct_result_observed']
        if (guards!=[key] or len(observed)!=1 or not observed[0] or observed[0].get('mutation_verified') is not True
                or observed[0].get('cleanup_complete') is not True or observed[0].get('original_preserved') is not True
                or (observed[0].get('backup') or {}).get('verified') is not True
                or observed[0].get('target_identity')!=dict(volume=key['file']['volume_serial'],file_id=key['file']['file_id'])):
            raise ValueError('Verified original/target/cleanup observations required.')
    return 'applied' if kind=='file_written' else 'not_dispatched'


def apply_application_event(state,event,scope):
    p=event['payload'];kind=event['kind'];common={'schema','scope','application_id','candidate_reference'}
    fields={'target','direct_admission','review_sha256','editor_policy','source_head'} if kind==INTENT else {'application_reference','direct_record','outcome'}
    if set(p)!=common|fields:raise ValueError('Closed application event required.')
    candidate,selection,plan=completed_candidate(state,scope,p['candidate_reference']);c=candidate['payload']['candidate']
    app=c['application_id'];key=target_key(plan,selection['workspace_identity'],c['target_identity'])
    if p['application_id']!=app:raise ValueError('Application identity changed.')
    applications=state.setdefault('edit_applications',{})
    if kind==INTENT:
        if app in applications or p['source_head']!=state['events'][-1]['event_hash']:raise ValueError('Application repeated or history changed.')
        from aurora_input_recovery import is_digest
        if (p['target']!=key or p['direct_admission']!=admission_identity(plan) or not is_digest(p['review_sha256'])
                or p['editor_policy']!='disk_only_authorized' or c['status']=='no_change'):
            raise ValueError('Application differs from reviewed replacement/policy.')
        applications[app]=dict(intent=event,result=None)
    else:
        prior=applications.get(app)
        if not prior or prior['result'] is not None or p['application_reference']!=_ref(prior['intent']):raise ValueError('Exact unfinished application required.')
        outcome=verified_outcome(p['direct_record'],plan,key)
        if outcome not in ('applied','not_dispatched') or p['outcome']!=outcome:raise ValueError('No verified application terminal; preserve uncertainty.')
        prior['result']=event
    return app,app
