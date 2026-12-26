"""Opt-in per-message context policy. Original order/role and legacy paths survive."""
import base64
import copy
import json
import math
import re
import datetime

PROTECTIONS = ('clear', 'delete', 'compaction', 'eviction')
DEFAULTS = dict(decay_minutes=None, importance=0, relevance=0,
                importance_weight=0, relevance_weight=0,
                inclusion='inherit', placement='chronological',
                **{'protect_'+name:None for name in PROTECTIONS})
MAX_ALWAYS_ROWS, MAX_ALWAYS_CHARS, MAX_ALWAYS_IMAGES = 64, 128_000, 8


def normalize_policy(value):
    if not isinstance(value,dict) or value.keys()-DEFAULTS.keys():
        raise ValueError('Unknown message-policy fields; use the documented explicit controls.')
    result = dict(value)
    for key,item in result.items():
        if key.startswith('protect_'):
            if item is not None and type(item) is not bool:raise ValueError(key+' must be true, false or null (inherit).')
        elif key=='inclusion':
            if item not in ('inherit','always','exclude'):raise ValueError('inclusion: inherit, always or exclude.')
        elif key=='placement':
            if item not in ('chronological','prefix','tail'):raise ValueError('placement: chronological, prefix or tail.')
        elif key=='decay_minutes':
            if item is not None and (type(item) not in (int,float) or not math.isfinite(item) or item < -1 or item > 5_256_000 or -1 < item < 0):
                raise ValueError('decay_minutes: null inherits; -1 disables age expiry; otherwise 0..5256000 minutes.')
        elif type(item) not in (int,float) or not math.isfinite(item) or not 0<=item<=10:
            raise ValueError(key+' must be a finite number from 0 to 10.')
    return result


def encode_policy(value):
    return base64.urlsafe_b64encode(json.dumps(normalize_policy(value),separators=(',',':')).encode()).decode()


def decode_policy(value):
    if not isinstance(value,str) or len(value)>6000:raise ValueError('Policy JSON token is too large.')
    try:return normalize_policy(json.loads(value if value.lstrip().startswith('{') else base64.b64decode(value,altchars=b'-_',validate=True)))
    except (ValueError,UnicodeError,TypeError) as error:raise ValueError('Invalid policy JSON: '+str(error)) from error


def policy_values(entry, mode='legacy'):
    if mode!='explicit':return dict(DEFAULTS)
    return dict(DEFAULTS,**normalize_policy(entry.get('context_policy',{})))


def exemption(entry):
    from aurora_history_controls import history_exemption
    return history_exemption(entry)


def protected_for(entry, operation, mode='legacy'):
    if operation not in PROTECTIONS:raise ValueError('Unknown protection operation.')
    kind=exemption(entry)
    old=(kind in {'Pinned','Init','Handoff'} if operation=='clear' else
         kind in {'Pinned','Init','Handoff','Special','PinnedInfo','Important'} or entry.get('important') is True or entry.get('pinned') is True
         if operation=='compaction' else False)
    choice=policy_values(entry,mode)['protect_'+operation]
    return old if choice is None else choice


def decay_state(entry, settings, *, mode='legacy', now=None):
    from aurora_history_controls import history_entry_age_seconds
    values=policy_values(entry,mode)
    content=entry.get('content',{})
    image=isinstance(content,dict) and content.get('type')=='image'
    lane='important' if entry.get('Exemption') in {'Pinned','Init','Special','Handoff'} else 'ordinary'
    override=values['decay_minutes']
    enabled=(bool(settings.get(lane+'_enabled')) and not image) if override is None else override!=-1
    base=settings.get(lane+'_minutes') if override is None else override
    multiplier=1+values['importance_weight']*values['importance']/10+values['relevance_weight']*values['relevance']/10
    threshold=float(base)*multiplier if enabled and type(base) in (int,float) and math.isfinite(base) else None
    age=history_entry_age_seconds(entry,now)
    return dict(enabled=enabled,base_minutes=base,threshold_minutes=threshold,multiplier=multiplier,
                age_minutes=None if age is None else age/60,
                expired=threshold is not None and age is not None and age/60>threshold,
                source='message override' if override is not None else 'legacy '+lane+' policy',
                note='Age since original timestamp; checked on history append. Scores extend thresholds only; no automatic score decay.')


def validate_population(entries):
    """No silent truncation of explicit always-inclusion: reject oversized policies."""
    rows=[row for row in entries if policy_values(row,'explicit')['inclusion']=='always']
    images=sum(isinstance(row.get('content'),dict) and row['content'].get('type')=='image' for row in rows)
    chars=sum(len(row['content'].get('text','')) if isinstance(row.get('content'),dict) else len(str(row.get('content',''))) for row in rows)
    if len(rows)>MAX_ALWAYS_ROWS or chars>MAX_ALWAYS_CHARS or images>MAX_ALWAYS_IMAGES:
        raise ValueError('Always-inclusion budget exceeded (64 rows / 128000 text characters / 8 images). Nothing changed; narrow the selection.')


def select_history(entries, recent, mode='legacy'):
    if mode!='explicit':return recent
    validate_population(entries)
    selected={row.get('message_id') for row in recent if row.get('message_id')}
    selected_objects={id(row) for row in recent}
    result=[]
    for row in entries:
        values=policy_values(row,mode)
        if values['inclusion']=='exclude':continue
        if values['inclusion']=='always' or row.get('message_id') in selected or id(row) in selected_objects:
            result.append(row)
    result.sort(key=lambda row:row.get('timestamp',''))
    return result


def split_placement(entries, mode='legacy'):
    prefix,normal,tail=[],[],[]
    for row in entries:
        place=policy_values(row,mode)['placement']
        (prefix if place=='prefix' else tail if place=='tail' else normal).append(row)
    return prefix,normal+tail


def policy_readback(entry, *, mode='legacy', settings=None, now=None):
    requested=copy.deepcopy(entry.get('context_policy',{}))
    values=policy_values(entry,mode)
    return dict(mode=mode,requested=requested,effective=values,
                protection={key:protected_for(entry,key,mode) for key in PROTECTIONS},
                decay=decay_state(entry,settings or {},mode=mode,now=now),
                modified_at=entry.get('policy_modified_at',''),modified_by=entry.get('policy_modified_by',''),
                scope='Per-message overrides; legacy disables effects without erasing saved overrides. Inclusion remains subject to explicit omissions, Init policy and request admission. Placement changes request projection, never stored order/role.')


FACETS=('All','Pinned','Important','Pinned or important','Images','Init / System / Handoff','Commands','Removed','Protected')
SORTS=('Original order','Oldest first','Newest first','Last edited','Last interaction')


def filter_rows(rows, *, facet='All', sort='Original order', query=''):
    """View-only projection; never mutates runtime records or inclusion rules."""
    from aurora_history_controls import history_entry_age_seconds
    if facet not in FACETS or sort not in SORTS:raise ValueError('Unknown conversation filter or sort.')
    def matches(row):
        raw=row.get('context_policy');score=raw.get('importance',0) if isinstance(raw,dict) else 0
        important=row.get('important') is True or row.get('exemption') in {'Pinned','Init','Special','Handoff','Important'} or (type(score) in (int,float) and score>0)
        readback=row.get('policy_readback') or {}
        protected=any(readback.get('protection',{}).values()) or (readback.get('mode')=='explicit' and readback.get('effective',{}).get('decay_minutes')==-1)
        checks={'All':True,'Pinned':bool(row.get('pinned')),'Important':important,
            'Pinned or important':bool(row.get('pinned') or important),'Images':row.get('kind')=='image',
            'Init / System / Handoff':row.get('role') in {'system','developer'} or row.get('exemption') in {'Init','Handoff','PinnedInfo'},
            'Commands':row.get('role')=='command' or bool(re.search(r'(?im)^\s*(?:executed )?commands?\s*:',row.get('text',''))),
            'Removed':row.get('retained') is False,'Protected':protected}
        return checks[facet] and query.casefold() in (row.get('text','')+' '+row.get('model','')+' '+row.get('role','')).casefold()
    result=[row for row in rows if matches(row)]
    if sort!='Original order':
        now=datetime.datetime.now().astimezone()
        def key(row):
            if sort=='Last edited':stamps=[row.get('edited_at')]
            elif sort=='Last interaction':stamps=[row.get('edited_at'),row.get('policy_modified_at')]
            else:stamps=[row.get('timestamp_iso') or row.get('timestamp')]
            ages=[history_entry_age_seconds({'timestamp':stamp},now) for stamp in stamps if stamp]
            ages=[age for age in ages if age is not None]
            age=min(ages) if ages else None
            return (age is None,(-age if sort=='Oldest first' else age) if age is not None else 0)
        result.sort(key=key)
    return result
