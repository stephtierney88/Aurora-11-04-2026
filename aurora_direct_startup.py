"""Reviewed operator launch selection; no execution, persistence or policy mutation."""
import base64
from dataclasses import dataclass
import hashlib
import json
import re

from aurora_agent_manifest import _root
from aurora_direct_contract import _canonical, _parse
from aurora_direct_runtime import selected_runtime


@dataclass(frozen=True)
class RuntimeStartupSelection:
    ticket: str
    preview_json: bytes

    def preview(self):
        return json.loads(self.preview_json)

    def launch_args(self):
        decode_ticket(self.ticket)
        return ['--direct-startup-ticket', self.ticket]


def decode_ticket(ticket):
    """URL-safe token avoids feeding selected paths through cmd.exe syntax."""
    if type(ticket) is not str or not 1 <= len(ticket) <= 4096 or not re.fullmatch(r'[A-Za-z0-9_-]+',ticket):
        raise ValueError('Invalid reviewed direct-startup ticket.')
    try:
        raw=base64.b64decode(ticket+'='*((-len(ticket))%4),altchars=b'-_',validate=True)
        value=_parse(raw)
    except (ValueError,UnicodeError) as error:
        raise ValueError('Invalid reviewed direct-startup ticket.') from error
    if set(value)!={'schema','binding_path','state_root','disk_only_writes','review_sha256'}:
        raise ValueError('Unexpected direct-startup ticket fields.')
    if value['schema']!='aurora.direct-startup.v1' or type(value['disk_only_writes']) is not bool:
        raise ValueError('Unsupported direct-startup selection.')
    _root(value['binding_path']);_root(value['state_root'])
    if type(value['review_sha256']) is not str or not re.fullmatch('[0-9a-f]{64}',value['review_sha256']):
        raise ValueError('Missing exact startup review digest.')
    return value


def _freeze(service,binding_path):
    return dict(schema='aurora.direct-startup-review.v1',binding_path=str(_root(str(binding_path))),
        binding=service.binding,state_root=str(service.directory),state_identity=list(service.directory_identity),
        disk_only_writes=service.disk_only)


def review_startup(options,*,reserved_roots=()):
    """Read current inputs without taking the receipt lock or launching a worker."""
    if type(options) is not dict or set(options)!={'binding_path','state_root','disk_only_writes'}:
        raise ValueError('Choose the policy, receipt folder and write setting explicitly.')
    path=str(_root(options['binding_path']))
    service=selected_runtime(path,options['state_root'],disk_only_writes=options['disk_only_writes'],reserved_roots=reserved_roots)
    try:
        frozen=_freeze(service,path);digest=hashlib.sha256(_canonical(frozen)).hexdigest()
        packet=dict(schema='aurora.direct-startup.v1',binding_path=path,state_root=str(service.directory),
            disk_only_writes=service.disk_only,review_sha256=digest)
        ticket=base64.urlsafe_b64encode(_canonical(packet)).decode('ascii').rstrip('=')
        decode_ticket(ticket)
        return RuntimeStartupSelection(ticket,_canonical(dict(**frozen,review_sha256=digest,
            source='operator_review',scope='new runtime launches from this panel only',
            owner_acquired=False,work_started=False,inference_enabled=False)))
    finally:
        service.close()


def select_runtime_tools(binding_path=None,state_root=None,*,disk_only_writes=False,ticket=None,reserved_roots=()):
    """CLI compatibility plus exact GUI review verification at runtime startup."""
    if ticket is None:
        return selected_runtime(binding_path,state_root,disk_only_writes=disk_only_writes,reserved_roots=reserved_roots)
    if binding_path or state_root or disk_only_writes:
        raise ValueError('Use either a reviewed startup ticket or the legacy explicit direct flags, not both.')
    packet=decode_ticket(ticket)
    service=selected_runtime(packet['binding_path'],packet['state_root'],
        disk_only_writes=packet['disk_only_writes'],reserved_roots=reserved_roots)
    digest=hashlib.sha256(_canonical(_freeze(service,packet['binding_path']))).hexdigest()
    if digest!=packet['review_sha256']:
        service.close()
        raise ValueError('Reviewed direct policy or receipt-folder identity changed. Review again; nothing started.')
    service.startup_review_sha256=digest
    return service


def runtime_direct_state(service):
    """Small cached readback, with no disk access, output bytes or startup ticket."""
    if service is None:return dict(enabled=False,source='default_off',scope='controller_session')
    state=service.status();binding=state['binding']
    return dict(enabled=state['enabled'],source=state['source'],scope=state['scope'],
        controller_pid=state['controller_pid'],busy=state['busy'],disk_only_writes=state['disk_only_writes'],
        binding_id=binding['binding_id'],binding_revision=binding['revision'],agent_id=binding['agent_id'],
        capabilities=list(binding['capabilities']),startup_review_sha256=getattr(service,'startup_review_sha256',None))


def startup_review_text(selection):
    view=selection.preview();b=view['binding']
    return '\n'.join(['Runtime direct tools — reviewed startup selection',
        'Before: current runtime unchanged. After: selected policy on a new runtime launch.',
        'No owner acquired, work started or inference enabled.',
        f"Mode: {b['mode']} · Agent: {b['agent_id']} · Binding: {b['binding_id']} revision {b['revision']}",
        f"Workspace: {b['workspace_root']}",f"Receipt folder: {view['state_root']}",
        'Capabilities: '+(', '.join(b['capabilities']) or 'none'),
        'Executables: '+(', '.join(x['id']+' = '+x['path'] for x in b['executables']) or 'none'),
        'Limits: '+json.dumps(b['limits'],sort_keys=True),
        f"Disk-only writes: {view['disk_only_writes']} · write mode: {b.get('file_write_mode','create_only')}",
        'Review: '+view['review_sha256'],
        'Source: operator review · scope: new launches from this panel; not saved across panel restarts.',
        'Changed files/folder identity reject at startup. Existing receipts remain; no automatic replay.',
        'To undo the pending selection, Clear startup selection. A running runtime requires an explicit stop/restart.'])
