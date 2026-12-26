"""Explicit direct-tool commands for trusted operator entry and later GUI clients.

Select bindings separately from model requests. No runtime import, implicit
enablement, new admission ledger, output replay or native-input fallback.
"""
import base64
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import signal
import threading

from aurora_control_plane import MutationAdmissionJournal
from aurora_direct_contract import (_canonical, _parse, parse_direct_binding,
                                    prepare_direct_request, MAX_WIRE_BYTES)
from aurora_direct_routes import CLIENT_ID
from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_worker_admission import identifier
from aurora_worker_admission_owner import WorkerAdmissionOwner, validate_worker_journal


def preview_direct_command(binding_raw, request_raw, *, disk_only_writes=False):
    """Pure review: freeze exact request, operator policy and editor override."""
    if type(disk_only_writes) is not bool:
        raise TypeError('disk_only_writes must be Boolean.')
    binding = parse_direct_binding(binding_raw)
    plan = prepare_direct_request(request_raw, binding_raw=_canonical(binding))
    intent = plan.review()
    choice = dict(intent_sha256=intent['intent_sha256'],
                  editor_policy='disk_only_authorized' if disk_only_writes else 'unknown')
    return dict(schema='aurora.direct-command-preview.v1', intent=intent,
                policy=binding, scope='direct_owner_session', source='operator_selection',
                editor_policy=choice['editor_policy'],
                review_sha256=hashlib.sha256(_canonical(choice)).hexdigest(),
                activated=False, dispatched=False)


class DirectCommands:
    """Borrow one owner; policy selection is a trusted operator method only."""
    def __init__(self, owner, *, disk_only_writes=False):
        if not isinstance(owner, WorkerAdmissionOwner):
            raise TypeError('Supply the existing worker admission owner.')
        if type(disk_only_writes) is not bool:
            raise TypeError('disk_only_writes must be Boolean.')
        self.owner = owner
        self.routes = owner.direct_routes
        self.disk_only_writes = disk_only_writes

    def select_binding(self, raw_binding, *, expected_revision):
        """Explicit CAS selection; never expose this method as model authority."""
        binding = parse_direct_binding(raw_binding)
        before = self.routes.binding(binding['agent_id'])
        after = self.routes.configure(raw_binding, expected_revision=expected_revision)
        return dict(schema='aurora.direct-binding-change.v1', before=before, after=after,
                    source='operator_selection', scope='direct_owner_session',
                    persistent=False, dispatched=False)

    def preview(self, raw_request):
        request = _parse(raw_request)
        binding = self.routes.binding(request.get('agent_id'))
        if binding is None:
            raise ValueError('Select an operator binding before reviewing requests.')
        return preview_direct_command(_canonical(binding), raw_request,
                                      disk_only_writes=self.disk_only_writes)

    def execute(self, raw_request, *, expected_review, cancel=None, read_guard=None, write_guard=None):
        preview = self.preview(raw_request)
        if type(expected_review) is not str or expected_review != preview['review_sha256']:
            raise ValueError('Review changed or missing; preview the exact request and policy again.')
        # The route rechecks the binding revision and exact identity before admission.
        editor = (lambda _: 'disk_only_authorized') if self.disk_only_writes else None
        if write_guard is not None:
            if read_guard is not None or not self.disk_only_writes:raise ValueError('Scoped replacement requires the explicit effective disk-only policy.')
            return self.routes.submit(raw_request,cancel=cancel,editor_state=editor,write_guard=write_guard)
        if read_guard is not None:
            return self.routes.submit(raw_request,cancel=cancel,editor_state=editor,read_guard=read_guard)
        return self.routes.submit(raw_request, cancel=cancel, editor_state=editor)

    def inspect(self, request_id):
        identifier(request_id, 'request_id')
        return dict(schema='aurora.direct-inspection.v1', observation_is_historical=True,
                    record=self.routes.inspect(request_id), replay_attempted=False)

    def cancel(self, agent_id):
        identifier(agent_id, 'agent_id')
        return dict(agent_id=agent_id, cancellation_requested=self.routes.cancel(agent_id),
                    completion_verified=False)


def inspect_direct_history(root, request_id):
    """Read only an idle, existing journal under its gate; no owner or file creation."""
    identifier(request_id, 'request_id')
    root = Path(root).absolute()
    for parent in reversed([root, *root.parents]):
        ordinary(parent, directory=True)
    with RecordingGate(root, create=False):
        validate_worker_journal(root, allow_direct=True, allow_providers=True)
        journal = MutationAdmissionJournal(root)
        return dict(schema='aurora.direct-inspection.v1', observation_is_historical=True,
                    record=journal.inspect_entry(client_id=CLIENT_ID, request_id=request_id),
                    replay_attempted=False)


def _read_contract(path):
    """Read bounded ordinary JSON input; parsing/frozen identity follows separately."""
    path = Path(path).absolute()
    for parent in reversed(path.parents):
        ordinary(parent, directory=True)
    ordinary(path)
    with path.open('rb') as source:
        raw = source.read(MAX_WIRE_BYTES + 1)
    if not 0 < len(raw) <= MAX_WIRE_BYTES:
        raise ValueError('Contract file must contain 1–65536 bytes.')
    return raw


@contextmanager
def _interrupt_signal(cancel):
    """Ctrl+C requests cooperative cleanup, restoring the caller's signal handler."""
    previous = None
    installed = threading.current_thread() is threading.main_thread()
    if installed:
        previous = signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        yield
    finally:
        if installed:
            signal.signal(signal.SIGINT, previous)


def delivery_view(result):
    """JSON-safe exact bytes; no terminal control sequences or implicit file writes."""
    output = result['output']
    receipt = result['receipt']
    if output is not None and not (receipt.get('durable_completion') and receipt.get('output_deliverable')):
        raise ValueError('Output is not eligible for delivery.')
    body = None
    if output is not None:
        body = dict(encoding='base64', bytes=len(output),
                    data=base64.b64encode(output).decode('ascii'))
        try:
            body = dict(encoding='utf-8', bytes=len(output), text=output.decode('utf-8'))
        except UnicodeDecodeError:
            pass
    return dict(schema='aurora.direct-command-result.v1', receipt=receipt, output=body)


def direct_exit_code(result):
    receipt = result['receipt']
    if receipt.get('duplicate_suppressed') or receipt.get('observation_is_historical'):
        return 3  # Historical evidence is not a fresh successful execution.
    if not receipt.get('durable_completion') or receipt.get('delivery_status') != 'completed':
        return 3
    if receipt.get('status') in ('file_read', 'file_written'):
        return 0
    evidence = receipt.get('direct_evidence') or {}
    if receipt.get('status') == 'process_exited':
        # Typed evidence exposes exit status in its result, not task-success text.
        return 0 if (evidence.get('observed_details') or {}).get('exit_code') == 0 else 4
    return 3


def direct_cli_command(args):
    """Explicit operator CLI; preview/policy never acquire an execution owner."""
    stage = 'read_history' if args.direct_action == 'inspect' else 'read_binding'
    try:
        action = args.direct_action
        if action == 'inspect':
            result = inspect_direct_history(args.state_root, args.request_id)
            code = 0 if result['record'] is not None else 1
        else:
            binding_raw = _read_contract(args.binding)
            stage = 'validate_binding'
            binding = parse_direct_binding(binding_raw)
            if action == 'policy':
                result = dict(policy=binding, scope='direct_owner_session',
                              source='operator_file', activated=False, dispatched=False)
                code = 0
            else:
                stage = 'read_request'
                request_raw = _read_contract(args.request)
                stage = 'validate_request'
                preview = preview_direct_command(binding_raw, request_raw,
                                                 disk_only_writes=args.disk_only_writes)
                if action == 'preview':
                    result, code = preview, 0
                else:
                    stage = 'compare_review'
                    if args.expected_review != preview['review_sha256']:
                        raise ValueError('Review changed or missing; preview the exact request and policy again.')
                    stage = 'select_state_root'
                    if Path(args.state_root).resolve() == Path(args.root).resolve():
                        raise ValueError('Choose a dedicated --state-root, not the runtime root.')
                    if binding['revision'] != 1:
                        raise ValueError('A new CLI session starts at binding revision 1; no saved binding is restored.')
                    cancel = threading.Event()
                    stage = 'acquire_owner'
                    with _interrupt_signal(cancel), WorkerAdmissionOwner(args.state_root, allow_direct=True) as owner:
                        stage = 'select_binding'
                        commands = DirectCommands(owner, disk_only_writes=args.disk_only_writes)
                        commands.select_binding(binding_raw, expected_revision=0)
                        stage = 'execute'
                        raw_result = commands.execute(request_raw, expected_review=args.expected_review, cancel=cancel)
                        stage = 'render_result'
                        result, code = delivery_view(raw_result), direct_exit_code(raw_result)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
        return code
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        # Do not echo paths, request bodies, argv, stdin, environment or exception text.
        help_text = {
            'read_history': 'Select an existing idle admission directory and exact request ID. A busy owner, missing file or invalid journal cannot be inspected here.',
            'read_binding': 'Select an ordinary UTF-8 binding file of at most 64 KiB.',
            'validate_binding': 'Check the direct-binding schema, explicit capabilities, absolute workspace/executables and limits.',
            'read_request': 'Select an ordinary UTF-8 request file of at most 64 KiB.',
            'validate_request': 'Check request schema, enabled mode/capability, correlation, binding revision, relative paths and bounds against the selected policy.',
            'compare_review': 'Run preview again with the exact request, binding and disk-only choice; use its review_sha256.',
            'select_state_root': 'Use a dedicated admission directory distinct from the runtime directory and binding revision 1 for this new CLI session.',
            'acquire_owner': 'An existing owner, foreign/incomplete journal or inaccessible directory prevents acquisition. Preserve the evidence; do not remove its guard.',
        }.get(stage, 'Inspect the exact request evidence before any retry; outcome is unconfirmed.')
        print(json.dumps(dict(schema='aurora.direct-command-error.v1', error_type=type(error).__name__,
                              action=args.direct_action, stage=stage, outcome='unconfirmed',
                              guidance=help_text, replay_attempted=False)))
        return 2


def add_direct_parser(subparsers):
    parser = subparsers.add_parser('direct', help='Explicit file/Python tools; JSON review, execution and historical inspection.')
    actions = parser.add_subparsers(dest='direct_action', required=True)
    for name in ('policy', 'preview', 'run', 'inspect'):
        action = actions.add_parser(name)
        action.set_defaults(handler=direct_cli_command)
        if name == 'inspect':
            action.add_argument('--state-root', type=Path, required=True)
            action.add_argument('--request-id', required=True)
            continue
        action.add_argument('--binding', type=Path, required=True, help='Explicit operator policy JSON; never inferred from a model request.')
        if name == 'policy':
            continue
        action.add_argument('--request', type=Path, required=True, help='One bounded aurora.direct-request.v1 JSON file.')
        action.add_argument('--disk-only-writes', action='store_true', help='Explicit disk-only write authorization; does not inspect or save editor buffers. Must match preview.')
        if name == 'run':
            action.add_argument('--state-root', type=Path, required=True, help='Dedicated shared admission directory; keep for duplicate evidence.')
            action.add_argument('--expected-review', required=True, help='Exact review_sha256 from preview; changed requests/policy reject before dispatch.')
