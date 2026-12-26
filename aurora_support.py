"""Optional local presentation policy; no model, telemetry, payment or runtime action."""
from datetime import date,datetime,timezone
import json
import math
import os
from pathlib import Path
import random
import re
import tempfile
import time
from urllib.parse import urlsplit

from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate

DAY=86400
CONFIG_SCHEMA='aurora.public-support.v1'
STATE_SCHEMA='aurora.support-state.v1'
PATTERNS={'cash.app':r'/\$[A-Za-z][A-Za-z0-9_]{0,29}',
    'venmo.com':r'/(?:u/)?[A-Za-z0-9_-]{1,64}',
    'paypal.me':r'/[A-Za-z0-9]{1,20}',
    'ko-fi.com':r'/[A-Za-z0-9_]{1,64}',
    'buymeacoffee.com':r'/[A-Za-z0-9_]{1,64}',
    'github.com':r'/sponsors/[A-Za-z0-9_-]{1,64}'}


def public_url(value):
    """Only an explicit public profile URL; no bank details, auth, amount or queries."""
    if value=='':return ''
    if type(value) is not str or len(value)>200 or not value.isascii():raise ValueError('Use a public support profile link.')
    parts=urlsplit(value)
    if (parts.scheme!='https' or parts.netloc not in PATTERNS or parts.query or parts.fragment
            or not re.fullmatch(PATTERNS.get(parts.netloc,''),parts.path)):
        raise ValueError('Use an HTTPS Cash App, Venmo, PayPal.Me, Ko-fi, Buy Me a Coffee or GitHub Sponsors profile without query parameters.')
    return value


def support_details(path):
    path=Path(path)
    if not path.exists():return dict(url='',alternatives=[],credit='')
    if ordinary(path).st_size>1024:raise ValueError('Support config is oversized.')
    value=json.loads(path.read_text(encoding='utf-8-sig'))
    if type(value) is not dict or set(value) not in ({'schema','url'},{'schema','url','alternatives','credit'}) or value['schema']!=CONFIG_SCHEMA:raise ValueError('Invalid public support config.')
    url=public_url(value['url']);alternatives=value.get('alternatives',[]);credit=value.get('credit','')
    if type(alternatives) is not list or len(alternatives)>2 or any(not public_url(v) or v==url for v in alternatives) or len(set(alternatives))!=len(alternatives):raise ValueError('Invalid alternative support links.')
    if type(credit) is not str or (credit and not re.fullmatch(r'@[A-Za-z0-9_]{1,15}',credit)):raise ValueError('Use a public X handle for creator credit.')
    if not url and alternatives:raise ValueError('A primary support profile is required.')
    return dict(url=url,alternatives=list(alternatives),credit=credit)


def support_config(path):
    """Validate the whole public declaration and return its primary URL."""
    return support_details(path)['url']


def state_root():
    # Test/managed hosts may opt out without touching this per-user store.
    base=os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_STATE_HOME') or str(Path.home()/'.local/state')
    return Path(base)/'Aurora'/'support'


def defaults():
    return dict(schema=STATE_SCHEMA,enabled=True,popups=True,animation=True,
        last_day=None,days=0,streak=0,last_shown=0,snooze_until=0)


def checked_state(value):
    if type(value) is not dict or set(value)!=set(defaults()) or value['schema']!=STATE_SCHEMA:raise ValueError('Unsupported support state.')
    for k in ('enabled','popups','animation'):
        if type(value[k]) is not bool:raise ValueError('Invalid support preference.')
    for k in ('days','streak'):
        if type(value[k]) is not int or not 0<=value[k]<=365:raise ValueError('Invalid local usage count.')
    if value['last_day'] is not None:
        if type(value['last_day']) is not str or date.fromisoformat(value['last_day']).isoformat()!=value['last_day']:raise ValueError('Invalid local date.')
    for k in ('last_shown','snooze_until'):
        if type(value[k]) not in (int,float) or not math.isfinite(value[k]) or value[k]<0:raise ValueError('Invalid support timestamp.')
    return dict(value)


def startup_decision(value,*,now,draw=random.random):
    """One draw per UTC day; 1/30 gradually reaches1/15. Accent is a1/50 subset."""
    state=checked_state(value);today=datetime.fromtimestamp(now,timezone.utc).date()
    decision=dict(style=None,probability=0.0,reason='disabled')
    if not state['enabled']:return state,decision
    previous=date.fromisoformat(state['last_day']) if state['last_day'] else None
    if previous is not None and today<=previous:
        decision['reason']='already_checked_today_or_clock_reversed';return state,decision
    state['days']=min(365,state['days']+1)
    state['streak']=min(365,state['streak']+1) if previous and (today-previous).days==1 else 1
    state['last_day']=today.isoformat()
    progress=min(15,max(state['days']-1,2*(state['streak']-1)));probability=1/(30-progress)
    decision.update(probability=probability,reason='cooldown')
    if now<state['snooze_until'] or (state['last_shown'] and now-state['last_shown']<7*DAY):return state,decision
    value=draw()
    if type(value) not in (int,float) or not 0<=value<1:raise ValueError('Invalid random draw.')
    decision['reason']='not_selected'
    if value<probability:
        state['last_shown']=now
        decision.update(style='accent' if state['popups'] and value<1/50 else 'quiet',reason='selected')
    return state,decision


class SupportStore:
    """One per-user lease, atomic state and bounded counters across panel copies."""
    def __init__(self,root=None):self.root=Path(root) if root is not None else state_root();self.path=self.root/'support-state.json'

    def read(self):
        if not self.path.exists():return defaults()
        if ordinary(self.path).st_size>4096:raise ValueError('Local support state is oversized.')
        return checked_state(json.loads(self.path.read_text(encoding='utf-8')))

    def transaction(self,change):
        for parent in reversed([self.root,*self.root.parents]):
            if os.path.lexists(parent):ordinary(parent,directory=True)
        with RecordingGate(self.root,exclusive=True):
            old=self.read();new,result=change(old);checked_state(new)
            if new!=old:
                temporary=None
                try:
                    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=self.root,prefix='.support-',suffix='.tmp',delete=False) as handle:
                        temporary=Path(handle.name);json.dump(new,handle);handle.flush();os.fsync(handle.fileno())
                    if self.path.exists():ordinary(self.path)
                    os.replace(temporary,self.path)
                finally:
                    if temporary is not None:temporary.unlink(missing_ok=True)
            return result

    def startup(self,*,now=None,draw=random.random):
        return self.transaction(lambda state:startup_decision(state,now=time.time() if now is None else now,draw=draw))

    def preferences(self,**values):
        if not values or not set(values)<={'enabled','popups','animation'} or any(type(v) is not bool for v in values.values()):raise ValueError('Unknown support preferences.')
        return self.transaction(lambda state:(dict(state,**values),dict(state,**values)))

    def snooze(self,*,now=None):
        return self.transaction(lambda state:(dict(state,snooze_until=(time.time() if now is None else now)+30*DAY),True))
