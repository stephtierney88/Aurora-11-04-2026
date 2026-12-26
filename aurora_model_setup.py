"""Local setup preview and opt-in reviewed binding; no inference or worker launch."""
from copy import deepcopy
import hashlib
from pathlib import Path
import threading
import time

from aurora_agent_manifest_files import load_agent_manifest_file
from aurora_agent_routes import provider_route_plan
from aurora_chatgpt_auth import ChatGPTAuth, ChatGPTAuthError, validate_registration_id
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical


class ModelSetupError(ValueError):
    """Safe, fixed user guidance; never contains credential or provider text."""


def registration_choices(auth=None, *, check=lambda: None):
    """Explicit local read. No default account selection, sign-in or refresh."""
    check()
    if auth is None:
        auth = ChatGPTAuth()
    if not isinstance(auth, ChatGPTAuth):
        raise TypeError('Use the existing ChatGPT authentication authority.')
    status = auth.status()
    check()
    rows = []
    seen = set()
    for row in status['accounts']:
        account = row['id']
        try:
            validate_registration_id(account)
        except ChatGPTAuthError:
            raise ModelSetupError('Registration metadata is invalid; inspect sign-in separately.') from None
        if account in seen or type(row['connected']) is not bool or type(row['plan_enabled']) is not bool:
            raise ModelSetupError('Registration metadata is invalid; inspect sign-in separately.')
        seen.add(account)
        rows.append(dict(id=account, connected=row['connected'], plan_enabled=row['plan_enabled']))
    return rows


def preview_model_setup(path, *, model, registration_alias, session_alias, account_id,
                        auth=None, check=lambda: None):
    """Inspect exact declarations and current local registration, without applying."""
    check()
    try:
        validate_registration_id(account_id)
    except ChatGPTAuthError:
        raise ModelSetupError('Select a valid existing registration ID without changing its spelling.') from None
    source = load_agent_manifest_file(path, check=check)
    if source['manifest']['billing']['route'] != 'chatgpt_subscription':
        raise ModelSetupError('This preview is for subscription manifests. Existing API and offline routes remain available.')
    route = provider_route_plan(source['raw'], model=model,
        registration_alias=registration_alias, session_alias=session_alias)
    choices = registration_choices(auth, check=check)
    account = next((row for row in choices if row['id'] == account_id), None)
    if account is None:
        raise ModelSetupError('Selected registration is no longer present. Reload registrations and select explicitly.')
    if not account['connected'] or not account['plan_enabled']:
        raise ModelSetupError('Selected registration lacks a local subscription sign-in or direct-use scope. Inspect sign-in separately.')
    fresh = load_agent_manifest_file(path, check=check)
    if source['identity'] != fresh['identity'] or source['raw'] != fresh['raw']:
        raise ModelSetupError('Manifest changed during preview. Choose it and preview again.')
    value = dict(schema='aurora.model-setup-preview.v1', source=dict(path=source['path'],
        sha256=hashlib.sha256(source['raw']).hexdigest(), bytes=source['bytes'], identity=list(source['identity'])),
        route=route, registration=account, checked_at=utc_now(),
        provider_access='not_checked', session_binding='not_applied', activation=False,
        notice='Local declaration snapshot only. No account switch, route binding, sign-in or model request.')
    value['preview_sha256'] = hashlib.sha256(canonical(value)).hexdigest()
    check()
    return value


def model_setup_text(value):
    if not value:
        return 'Choose a manifest and model, load registrations, select one, then Preview setup.'
    route = value['route']
    return '\n'.join(['MODEL SETUP PREVIEW', value['notice'], '',
        'Agent: '+route['agent_id'], 'Project: '+route['project_id'],
        'Model requested: '+route['model'], 'Billing: ChatGPT subscription',
        'Registration selected: '+value['registration']['id'],
        'Registration alias: '+route['registration_alias'], 'Session alias: '+route['session_alias'],
        'Local sign-in / direct-use scope: present',
        'Provider/model access: NOT CHECKED', 'Session binding: NOT APPLIED',
        'Preview is not permission to run and is not a saved route.', '',
        'Manifest: '+value['source']['path'], 'Manifest SHA-256: '+value['source']['sha256'],
        'Previewed: '+value['checked_at'], 'Snapshot SHA-256: '+value['preview_sha256']])


class ReviewedModelSetup:
    """Own one optional binding; caller owns threads and explicit subsequent jobs."""
    def __init__(self, *, auth=None, reserved_roots=()):
        if auth is not None and not isinstance(auth, ChatGPTAuth):
            raise TypeError('Use the existing ChatGPT authentication authority.')
        if len(reserved_roots) > 30:
            raise ValueError('At most 30 reserved roots.')
        self.auth = auth
        self.reserved = tuple(str(p) for p in reserved_roots)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.closed = False
        self.busy = False
        self.owner = None
        self.review = None
        self.binding = None

    def invalidate(self):
        with self.lock:
            self.cancel.set()
            self.review = None

    def _check(self, token):
        if token.is_set() or self.closed:
            raise ModelSetupError('Setup cancelled or changed. Review again; no automatic retry.')

    def _inspect(self, options, parent, check):
        from aurora_agent_manifest import _root, _inspect_root, _overlap, preview_agent_manifest
        from aurora_execution_history import ordinary
        from aurora_worker_admission_owner import validate_worker_journal
        preview = preview_model_setup(auth=self.auth, check=check, **options)
        exists, folder = _inspect_root(_root(str(parent)), check, children=False)
        if not exists:
            raise ModelSetupError('Choose an existing metadata parent folder.')
        info = ordinary(folder, directory=True)
        admission = folder/'provider-admission'
        present, admission = _inspect_root(admission, check, children=False)
        for reserved in self.reserved:
            _, protected = _inspect_root(_root(reserved), check, children=False)
            if _overlap(admission, protected):
                raise ModelSetupError('Receipt directory overlaps a reserved location. Choose another parent.')
        if present:
            # A bounded name check, not adoption of arbitrary application state.
            for child in admission.iterdir():
                check()
                if child.name not in {'recording.guard', 'aurora_mutation_admission_log.jsonl'}:
                    raise ModelSetupError('Receipt directory contains unrelated files. Nothing will be adopted or removed.')
                ordinary(child)
        validate_worker_journal(admission, allow_providers=True)
        source = load_agent_manifest_file(options['path'], check=check)
        if list(source['identity']) != preview['source']['identity'] or hashlib.sha256(source['raw']).hexdigest() != preview['source']['sha256']:
            raise ModelSetupError('Manifest changed. Review setup again.')
        paths = preview_agent_manifest(source['raw'], reserved_roots=[*self.reserved, str(admission)], check=check)
        if paths['conflicts']:
            raise ModelSetupError('Private storage overlaps a reserved location or cannot be inspected.')
        check()
        return dict(setup=preview, parent=dict(path=str(folder), identity=[info.st_dev, info.st_ino]),
                    admission=str(admission), warnings=paths['warnings'])

    def inspect(self, options, parent):
        with self.lock:
            if self.closed or self.busy or self.owner is not None:
                raise ModelSetupError('Close the active binding before another setup.')
            self.busy = True; self.review = None
            self.cancel = threading.Event(); token = self.cancel
        try:
            if self.auth is None:
                self.auth = ChatGPTAuth()
            check = lambda: self._check(token)
            value = self._inspect(deepcopy(options), parent, check)
            value.update(schema='aurora.model-binding-review.v1',
                         notice='Review only. Bind acquires local receipt ownership and binds the selected current sign-in. No model request or worker starts.')
            value['review_sha256'] = hashlib.sha256(canonical(value)).hexdigest()
            with self.lock:
                check()
                self.review = (deepcopy(value), deepcopy(options), time.monotonic())
            return deepcopy(value)
        finally:
            with self.lock: self.busy = False

    def apply(self, expected_review):
        from aurora_worker_admission_owner import WorkerAdmissionOwner
        with self.lock:
            if (self.closed or self.busy or self.owner is not None or self.review is None
                    or self.review[0]['review_sha256'] != expected_review):
                raise ModelSetupError('A matching unused review is required.')
            value, options, checked = self.review
            self.review = None
            if time.monotonic()-checked > 300:
                raise ModelSetupError('Review expired. Review setup again.')
            self.busy = True; token = self.cancel
        owner = None
        try:
            check = lambda: self._check(token)
            fresh = self._inspect(options, value['parent']['path'], check)
            for key in ('source', 'route', 'registration'):
                if fresh['setup'][key] != value['setup'][key]:
                    raise ModelSetupError('Selected setup changed. Review again before binding.')
            if fresh['parent'] != value['parent'] or fresh['admission'] != value['admission']:
                raise ModelSetupError('Metadata location changed. Review again.')
            owner = WorkerAdmissionOwner(fresh['admission'], allow_providers=True)
            check()
            source = load_agent_manifest_file(options['path'], check=check)
            if list(source['identity']) != value['setup']['source']['identity'] or hashlib.sha256(source['raw']).hexdigest() != value['setup']['source']['sha256']:
                raise ModelSetupError('Manifest changed before binding. Review again.')
            route = owner.provider_routes.configure(source['raw'], model=options['model'],
                registration_alias=options['registration_alias'], session_alias=options['session_alias'], expected_revision=0)
            check()
            route = owner.provider_routes.bind_chatgpt(route['agent_id'], account_id=options['account_id'],
                auth=self.auth, expected_revision=route['revision'])
            check()
            owner.provider_routes.check_chatgpt_binding(route['agent_id'], expected_revision=route['revision'])
            with self.lock:
                check()
                self.owner = owner; owner = None
                self.binding = deepcopy(route)
            return self.snapshot()
        finally:
            if owner is not None: owner.close()
            with self.lock: self.busy = False

    def snapshot(self):
        with self.lock:
            return dict(schema='aurora.model-binding-state.v1', closed=self.closed,
                        owner=self.owner.summary() if self.owner else None,
                        binding=deepcopy(self.binding), provider_access='not_checked',
                        notice='Local registration binding only. No model request, source ingestion, worker or desktop input.')

    def close(self):
        with self.lock:
            self.closed = True
            self.invalidate()
            if self.owner is not None: self.owner.close()
        return self.snapshot()


def model_binding_text(value):
    if not value:
        return 'Choose a metadata parent, then Review binding. Opening this view changes nothing.'
    if 'setup' in value:
        return '\n'.join([model_setup_text(value['setup']), '', 'BINDING REVIEW', value['notice'],
            'Receipts: '+value['admission'], 'Review expires after five minutes.',
            'Sign-in session: checked at Bind; server access remains unknown.',
            'Review ID: '+value['review_sha256']])
    route = value.get('binding')
    if not route:
        return 'Closed / no binding.' if value.get('closed') else 'No active binding.'
    return '\n'.join(['CLOSED / HISTORICAL' if value['closed'] else 'REGISTRATION BOUND · LOCAL ONLY',
        value['notice'], 'Agent: '+route['agent_id'], 'Model requested: '+route['model'],
        'Registration: '+route['registration_binding']['account_id'],
        'Route revision: '+str(route['revision']), 'Receipts: '+value['owner']['root'],
        'Provider/model access: NOT CHECKED',
        'Closing releases this local binding; it does not sign out or erase receipts.'])
