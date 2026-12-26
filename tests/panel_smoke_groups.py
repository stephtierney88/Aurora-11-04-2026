"""Named, measured scopes for the guarded panel fixture; no runtime imports."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import time


ARCHIVE_SEQUENCE = ('transcript-browser', 'archive-adoption', 'attachments')
LEGACY_COMPONENTS = ('core', *ARCHIVE_SEQUENCE, 'layout-persistence')
FOCUSED = ('read-attachment', 'archive-handoff', 'discovery-workflow',
           'selective-read', 'navigation-inclusion', 'workspace', 'annotations', 'memory-cockpit')
GROUPS = {
    'full': LEGACY_COMPONENTS,
    'core': ('core', 'layout-persistence'),
    'archives': ARCHIVE_SEQUENCE,
    **{name: (name,) for name in FOCUSED},
}
# Preserve the old first-match precedence when callers use existing flags.
LEGACY_FLAGS = dict(zip((
    'AURORA_PANEL_SMOKE_READ_ATTACHMENT_ONLY',
    'AURORA_PANEL_SMOKE_ARCHIVE_HANDOFF_ONLY',
    'AURORA_PANEL_SMOKE_DISCOVERY_WORKFLOW_ONLY',
    'AURORA_PANEL_SMOKE_SELECTIVE_READ_ONLY',
    'AURORA_PANEL_SMOKE_NAVIGATION_ONLY',
    'AURORA_PANEL_SMOKE_WORKSPACE_ONLY',
), FOCUSED))


def resolve_group(explicit=None, env=None):
    env = os.environ if env is None else env
    legacy = next((name for key, name in LEGACY_FLAGS.items() if env.get(key) == '1'), None)
    if explicit is not None and explicit not in GROUPS:
        raise ValueError(f'Unknown panel group: {explicit}; choose {", ".join(GROUPS)}')
    if explicit is not None and legacy is not None and explicit != legacy:
        raise ValueError(f'Explicit group {explicit} conflicts with legacy focused group {legacy}')
    return explicit or legacy or 'full'


def parent_failure_report(progress, error):
    """A passed worker is not a passing run if its supervisor/cleanup failed."""
    result = copy.deepcopy(progress)
    result['worker_status'] = result.get('status', 'not_started')
    timed_out = isinstance(error, subprocess.TimeoutExpired) or isinstance(error.__cause__, subprocess.TimeoutExpired)
    result.update(status='interrupted' if timed_out else 'failed',
                  legacy_full_suite_passed=False,
                  parent_error=f'{type(error).__name__}: {error}'[:2000])
    return result


class GroupLedger:
    """Persist scope/progress before work so even timeout cannot imply a pass."""

    def __init__(self, path, group, *, clock=time.monotonic):
        self.path = Path(path)
        self.group = resolve_group(group, {})
        self.clock = clock
        self.started = clock()
        self.current = None
        self.error = None
        self.rows = {name: {'status': 'pending' if name in ('setup', *GROUPS[group]) else 'not_selected'}
                     for name in dict.fromkeys(('setup', *LEGACY_COMPONENTS, *FOCUSED))}
        self.publish()

    def begin(self, name):
        if self.current is not None or self.rows[name]['status'] != 'pending':
            raise ValueError(f'Invalid panel group transition: {self.current} → {name}')
        self.current = name
        self.rows[name] = {'status': 'running', 'started_seconds': self.clock() - self.started,
                           'phases': []}
        self.publish()

    def phase(self, label):
        if self.current is None:
            raise ValueError('A phase requires a running component')
        self.rows[self.current]['phases'].append({'name': label,
            'elapsed_seconds': self.clock() - self.started - self.rows[self.current]['started_seconds']})
        self.publish()

    def finish(self):
        if self.current is None:
            raise ValueError('No running panel component')
        row = self.rows[self.current]
        row.update(status='passed', elapsed_seconds=self.clock() - self.started - row['started_seconds'])
        self.current = None
        self.publish()

    def run(self, name, action):
        self.begin(name)
        result = action()
        self.finish()
        return result

    def fail(self, error):
        self.error = f'{type(error).__name__}: {error}'[:2000]
        if self.current is not None:
            row = self.rows[self.current]
            row.update(status='failed', elapsed_seconds=self.clock() - self.started - row['started_seconds'])
            self.current = None
        self.publish()

    def snapshot(self):
        selected = ('setup', *GROUPS[self.group])
        passed = self.error is None and all(self.rows[name]['status'] == 'passed' for name in selected)
        return {'schema': 'aurora_panel_smoke_groups_v1', 'requested_group': self.group,
                'status': 'failed' if self.error else 'passed' if passed else 'incomplete',
                'legacy_full_suite_passed': passed and self.group == 'full',
                'elapsed_seconds': self.clock() - self.started, 'error': self.error,
                'components': copy.deepcopy(self.rows),
                'scope': 'Guarded synthetic fixture. Separate group passes do not prove combined-run interaction or visible/native acceptance.'}

    def publish(self):
        pending = self.path.with_suffix('.pending')
        pending.write_text(json.dumps(self.snapshot(), indent=2) + '\n', encoding='utf-8')
        os.replace(pending, self.path)
