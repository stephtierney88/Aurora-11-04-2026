"""Opt-in selected metadata cards for one request; existing preview services own reads."""
import copy
import hashlib
import json
from pathlib import Path
import re

from aurora_navigation_card import normalize_options, preview_archive_navigation, preview_workspace_navigation

DEFAULT_CONFIG='{"mode":"off"}'
MAX_CONFIG_CHARS=12000


def _unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate navigation setting key.')
        result[key]=value
    return result


def normalize_navigation(value):
    """Canonical shared setting; validation never touches storage or follows a source."""
    if not isinstance(value,str) or len(value)>MAX_CONFIG_CHARS:
        raise ValueError('Navigation context requires JSON of at most 12000 characters.')
    try:config=json.loads(value,object_pairs_hook=_unique_object)
    except (ValueError,TypeError) as error:raise ValueError('Invalid navigation-context JSON (duplicate keys are rejected).') from error
    if not isinstance(config,dict) or set(config)-{'mode','source','selection','options','omission_policy','responses_policy'}:
        raise ValueError('Navigation context accepts mode, source, selection, options, omission_policy and responses_policy only.')
    if config.get('mode') not in {'off','selected'}:raise ValueError('Navigation mode must be off or selected.')
    policy=config.get('responses_policy','reject')
    if policy not in {'reject','fresh_chain_on_change'}:raise ValueError('Responses policy must be reject or fresh_chain_on_change.')
    if config['mode']=='off' and set(config)<={'mode','responses_policy'}:
        return DEFAULT_CONFIG if policy=='reject' else json.dumps(dict(mode='off',responses_policy=policy),sort_keys=True,separators=(',',':'))
    source=config.get('source');selected=config.get('selection')
    if not isinstance(source,dict) or set(source)!={'kind','location','version'}:
        raise ValueError('Use the exact preview source kind, location and version.')
    if source['kind'] not in {'context_workspace','transcript_catalogue'}:raise ValueError('Unsupported navigation source kind.')
    location=source['location'];version=source['version']
    if not isinstance(location,str) or not 1<=len(location)<=4096 or '\x00' in location or not Path(location).is_absolute():
        raise ValueError('Navigation source location must be an explicit absolute file path.')
    location=Path(location).absolute()
    if source['kind']=='context_workspace':valid_name=location.name=='index.json'
    else:valid_name=bool(re.fullmatch(r'catalog-[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.json',location.name))
    if not valid_name:raise ValueError('Source must name index.json or an exact catalogue file for its kind.')
    if not isinstance(version,str) or not re.fullmatch('[0-9a-f]{64}',version):raise ValueError('Use an exact preview source version.')
    pattern='[0-9a-f]{32}' if source['kind']=='context_workspace' else '[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}'
    if (not isinstance(selected,list) or not 1<=len(selected)<=16 or
        any(not isinstance(s,str) or not re.fullmatch(pattern,s) for s in selected) or len(set(selected))!=len(selected)):
        raise ValueError('Select 1–16 unique exact source IDs; empty never means all.')
    omission=config.get('omission_policy','reject')
    if omission not in {'reject','allow'}:raise ValueError('Omission policy must be reject or allow.')
    config=dict(mode=config['mode'],source=dict(source,location=str(location)),selection=sorted(selected),
        options=normalize_options(config.get('options')),omission_policy=omission)
    if policy!='reject':config['responses_policy']=policy
    result=json.dumps(config,sort_keys=True,separators=(',',':'),ensure_ascii=False)
    if len(result)>MAX_CONFIG_CHARS:raise ValueError('Normalized navigation setting exceeds its bound.')
    return result


def configuration_from_preview(preview,*,mode='selected',omission_policy='reject',responses_policy='reject'):
    """Convert explicit preview identities/limits to a setting; no activation or disk read."""
    if preview.get('status') not in {'preview','budget_too_small'}:raise ValueError('A completed preview is required.')
    return normalize_navigation(json.dumps(dict(mode=mode,source=preview['source'],selection=preview['selection'],
        options=preview['options'],omission_policy=omission_policy,responses_policy=responses_policy)))


class NavigationContextError(ValueError):
    def __init__(self,reason,audit):
        self.audit=dict(audit,status='rejected',reason=reason,assembled=False)
        recovery=('Inspect Model Status. Uncertain/blocked chains require explicit RESET_RESPONSES_SESSION(); '
            'otherwise choose fresh_chain_on_change for replacement/removal.' if reason=='responses_context_transition_blocked' else
            'Refresh/re-preview the selected source, adjust its limits, or explicitly turn it off.')
        super().__init__('Navigation context rejected ('+reason+'). '+recovery+' No automatic retry.')


def navigation_preparation_audit(value):
    """Describe this request's frozen configuration before cancellable source work; no I/O."""
    canonical=normalize_navigation(value);config=json.loads(canonical)
    audit=dict(schema='aurora_navigation_inclusion_v1',mode=config['mode'],
        configuration_sha256=hashlib.sha256(canonical.encode('utf-8')).hexdigest(),
        status='preparing',reason='configuration_frozen',assembled=False,body_reads=0,provider_use='unknown',
        responses_policy=config.get('responses_policy','reject'),
        scope='Frozen navigation metadata; no body verification, stored-history insertion or proof of provider receipt/use.')
    if config['mode']=='selected':
        audit.update(source=copy.deepcopy(config['source']),selection=list(config['selection']),
            options=dict(config['options']),omission_policy=config['omission_policy'])
    return audit


def prepare_navigation(value,*,check=lambda:None,full_context=True):
    """Freeze metadata under existing gates; strict rejection never silently drops a source."""
    check();audit=navigation_preparation_audit(value)
    if audit['mode']=='off':
        audit.update(status='off',reason='disabled')
        return dict(messages=[],audit=audit)
    if not full_context and audit['responses_policy']!='fresh_chain_on_change':
        raise NavigationContextError('requires_full_context_transport',audit)
    path=Path(audit['source']['location']);version=audit['source']['version']
    try:
        if audit['source']['kind']=='context_workspace':
            from aurora_summary_context import SummaryWorkspace
            preview=preview_workspace_navigation(SummaryWorkspace(path.parent),audit['selection'],
                expected_version=version,options=audit['options'],check=check)
        else:
            from aurora_transcript_archive import TranscriptArchive
            preview=preview_archive_navigation(TranscriptArchive(path.parent.parent,archive_root=path.parent),
                path.name[len('catalog-'):-len('.json')],audit['selection'],expected_version=version,
                options=audit['options'],check=check)
    except (OSError,ValueError) as error:
        audit['error_type']=type(error).__name__
        raise NavigationContextError('source_unavailable_or_changed',audit) from error
    check();audit.update(source=copy.deepcopy(preview['source']),coverage=copy.deepcopy(preview['coverage']),
        usage=dict(preview['usage']),text_sha256=preview['text_sha256'],
        handles=[copy.deepcopy(card['handle']) for card in preview['cards']],
        shortening=[dict(handle=copy.deepcopy(card['handle']),fields=copy.deepcopy(card['display_shortening']))
                    for card in preview['cards'] if card.get('display_shortening')])
    if preview['status']=='budget_too_small':raise NavigationContextError('header_exceeds_budget',audit)
    if not preview['cards']:raise NavigationContextError('no_cards_fit',audit)
    if preview['coverage']['omitted'] and audit['omission_policy']=='reject':raise NavigationContextError('selected_sources_omitted',audit)
    audit.update(status='prepared',reason='selected_metadata',role='user',
        placement='after_base_system_init_before_explicit_attachments_and_history')
    return dict(messages=[dict(role='user',content=preview['text'])],audit=audit)


def with_retained_attachments(audit,messages,sources):
    """Bind exact prepared attachments to the opt-in retained-context identity; no I/O."""
    result=copy.deepcopy(audit)
    if audit.get('responses_policy','reject')!='fresh_chain_on_change':return result
    if len(messages)!=len(sources):raise ValueError('Attachment messages and lineage must agree.')
    identities=[]
    for message,source in zip(messages,sources):
        identities.append(dict(source_id=source['source_id'],source_digest=source['digest'],
            destination=source['destination'],attachment_text_digest=source['attachment_text_digest'],
            message=message))
    # Hash actual emitted headers/roles/text too: renaming a source or changing
    # its projection must not silently inherit a differently labelled excerpt.
    value=json.dumps(identities,sort_keys=True,separators=(',',':'),ensure_ascii=False)
    result['retained_attachments']=dict(count=len(identities),
        identity=hashlib.sha256(value.encode('utf-8')).hexdigest() if identities else '',
        scope='Exact prepared attachments; unchanged linked Responses inherit them once. No proof of remote retention or use.')
    return result


def responses_navigation_identity(audit):
    """Identify navigation and opt-in explicit attachments without retaining body text."""
    identity=''
    if audit.get('mode')!='off':
        if audit.get('status') not in {'prepared','assembled'} or any(
            not re.fullmatch('[0-9a-f]{64}',str(audit.get(key,''))) for key in ('configuration_sha256','text_sha256')):
            raise ValueError('Responses navigation requires completed source preparation.')
        identity=hashlib.sha256((audit['configuration_sha256']+':'+audit['text_sha256']).encode('ascii')).hexdigest()
    attachments=audit.get('retained_attachments')
    if attachments is not None:
        count=attachments.get('count');attached_identity=attachments.get('identity')
        if (audit.get('responses_policy')!='fresh_chain_on_change' or type(count) is not int or count<0 or
            not isinstance(attached_identity,str) or (count==0 and attached_identity) or
            (count>0 and not re.fullmatch('[0-9a-f]{64}',attached_identity))):
            raise ValueError('Responses attachments require an exact prepared identity and explicit policy.')
        if attached_identity:
            identity=hashlib.sha256(('aurora-retained-context-v1:'+identity+':'+attached_identity).encode('ascii')).hexdigest()
    return identity


def format_navigation(audit):
    """Compact explanation for existing accounting detail views, without source bodies."""
    lines=['NAVIGATION CONTEXT — '+audit.get('status','unknown'),
        'Reason: '+audit.get('reason','unknown')+' · assembled='+str(audit.get('assembled',False))]
    source=audit.get('source') or {};coverage=audit.get('coverage') or {}
    if source:lines+=['Source: '+source['location'],'Version: '+source['version']]
    if coverage:
        lines.append(f"Selected {coverage['selected']} · included {coverage['included']} · omitted {coverage['omitted']} · body reads 0")
        lines.extend('Omitted '+r['source_id']+': '+r['reason'] for r in coverage['omissions'])
    lines.append('Counts are local estimates. Source/version is frozen at preparation; provider receipt and use are separate.')
    if audit.get('retained_attachments'):
        attachments=audit['retained_attachments']
        lines.append('Retained explicit attachments: '+str(attachments['count'])+' · identity '+(attachments['identity'] or 'none'))
        lines.append('Unchanged attachments are inherited once on linked Responses; changed material needs a fresh chain. Explicit edits still require reset when blocked.')
    if audit.get('responses_transition'):
        transition=audit['responses_transition']
        lines.append('Responses context: '+transition['action']+' · inherits prior response='+str(transition['inherits_previous_response']))
        lines.append('Fresh chains omit the prior response ID; they do not delete remote records or earlier assistant text in local history.')
    return '\n'.join(lines)
