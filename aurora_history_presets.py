"""Bounded history-view policy; discovery only, never summarize or mutate sources."""
import hashlib
import re

from aurora_message_card_reads import MAX_MESSAGE_BYTES
from aurora_message_policy import exemption
from aurora_summary_cards import _json

PRESET_MODES=('hybrid','summary','description','preferred','original_references')
MAX_SCAN_ROWS=256


def normalize_preset(config):
    if set(config)-{'mode','keep_recent','keep_user_turns','keep_original','completion_evidence','responses_policy'}:
        raise ValueError('Unknown history preset option.')
    result=dict(config)
    result.setdefault('keep_recent',6 if config['mode']=='hybrid' else 0)
    result.setdefault('keep_user_turns',2 if config['mode']=='hybrid' else 1)
    result.setdefault('keep_original',[])
    result.setdefault('completion_evidence','current_or_frozen')
    result.setdefault('responses_policy','fresh_chain_on_change')
    for key,low,high in [('keep_recent',0,128),('keep_user_turns',1,32)]:
        if type(result[key]) is not int or not low<=result[key]<=high:
            raise ValueError(f'{key} is outside its supported range.')
    ids=result['keep_original']
    if (not isinstance(ids,list) or len(ids)>128 or any(type(x) is not str or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}',x) for x in ids)
            or len(set(ids))!=len(ids)):
        raise ValueError('keep_original requires up to 128 unique exact message IDs.')
    if result['completion_evidence'] not in ('current_task','current_or_frozen'):
        raise ValueError('Unsupported completion evidence policy.')
    return result


def preset_candidates(rows,labels,options,*,check=lambda:None):
    """Return exact candidates in chronological order; all omissions retain originals."""
    rows=rows or [];start=max(0,len(rows)-MAX_SCAN_ROWS);scanned=rows[start:]
    users=[start+i for i,row in enumerate(scanned) if isinstance(row,dict) and row.get('role')=='user' and exemption(row) in (None,'','None')]
    # If there are fewer user boundaries in the bounded scan, keep that entire prefix.
    user_cutoff=users[-options['keep_user_turns']] if len(users)>=options['keep_user_turns'] else start
    recent_cutoff=len(rows)-options['keep_recent']
    cutoff=min(user_cutoff,recent_cutoff)
    emitted={label['message_id'] for label in labels.values() if isinstance(label,dict)
             and type(label.get('message_id')) is str and label.get('component') in ('history','history_prefix')}
    keep=set(options['keep_original']);items=[];counts={}
    def skip(reason):counts[reason]=counts.get(reason,0)+1
    for index in range(len(rows)-1,start-1,-1):
        check();row=rows[index]
        if not isinstance(row,dict) or row.get('role')!='assistant':continue
        identity=row.get('message_id')
        if type(identity) is not str or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}',identity):skip('invalid_identity');continue
        if identity not in emitted:skip('not_in_request');continue
        if index>=cutoff:skip('recent');continue
        if identity in keep or row.get('preferred_view')=='original':skip('keep_original');continue
        if 'response_origin' not in row:skip('untracked_completion');continue
        view=options['mode']
        if view=='hybrid':view='summary'
        elif view=='preferred':view=row.get('preferred_view','original')
        elif view=='original_references':view='original'
        if view not in ('description','summary','original') or (view=='original' and options['mode']!='original_references'):
            skip('no_compact_preference');continue
        if len(items)>=32:skip('candidate_limit');continue
        try:revision=hashlib.sha256(_json(row,MAX_MESSAGE_BYTES)).hexdigest()
        except ValueError:skip('invalid_source');continue
        items.append(dict(message_id=identity,revision=revision,view=view))
    items.reverse()
    return items,dict(scanned_rows=len(scanned),older_rows_not_scanned=start,retained_reasons=counts,
                     candidates=len(items),kept_user_turns=options['keep_user_turns'],kept_recent_messages=options['keep_recent'])
