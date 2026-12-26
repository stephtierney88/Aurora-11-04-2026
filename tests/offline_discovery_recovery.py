"""Compose saved-source discovery/read workers with full-runtime durable recovery."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import time

import offline_navigation_durable_recovery as baseline

sys.path.insert(0, str(baseline.ROOT))
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_navigation_search import search_workspace_candidates, search_archive_candidates
from aurora_workspace_navigation import WorkspaceNavigationJob
from aurora_transcript_explorer import TranscriptJob


def run_smoke():
    checks, workers, events = [], [], []
    frozen = {}
    evidence_path = None

    def check(label, value):
        assert value, label
        checks.append(label)

    def worker_read(data, domain, preview, *, stale=False):
        version = preview['source']['version']
        if domain == 'workspace':
            root = data['workspace'].root
            request = dict(operation='workspace_read', source_id=data['record']['id'],
                expected_version=version, start=3, end=20)
            job_type = WorkspaceNavigationJob
        else:
            root = data['archive'].root
            first = preview['cards'][0]['handle']['start_seq']
            request = dict(operation='selective_read', catalog_file=data['archive'].catalog_path('recovery').name,
                segment_id=data['segment_id'], expected_version=version, start_seq=first, end_seq=first)
            job_type = TranscriptJob
        job = job_type(root, request, timeout=10)
        owner = dict(domain=domain, pid=job.process.pid if job.process else None,
            started_at_epoch=job.started_at_epoch, source=str(root), expected_stale=stale)
        workers.append(owner)
        try:
            deadline = time.monotonic()+12
            result = job.poll()
            while result is None and time.monotonic() < deadline:
                time.sleep(.02)
                result = job.poll()
            check(domain+' worker produced a bounded result', result is not None)
            check(domain+' worker resources closed', result.get('owned_resources_closed'))
            if stale:
                check(domain+' stale read rejects without content', result['status']=='error' and 'content' not in result)
                check(domain+' stale error identifies source change',
                    'catalogue changed' in result.get('error', '').lower())
            else:
                check(domain+' verified exact source/version', result['status']=='verified' and result['source']==preview['source'])
                check(domain+' no implicit inclusion or external read', not result['actual_inclusion'] and result['external_targets_opened']==0)
                if domain == 'workspace':
                    expected = data['workspace'].read(data['record']['id'])['text'][3:20]
                    check('workspace matches legacy saved slice', result['content']['text']==expected)
                else:
                    expected = data['archive'].read_segment('recovery', data['segment_id'], after=first-1, limit=1)['events']
                    check('archive matches legacy saved event', result['content']['events']==expected)
            return result
        finally:
            if job.result is None:
                job.cancel('comparison_cleanup')
            owner.update(exit_code=job.process.poll() if job.process else None,
                threads_closed=not any(thread.is_alive() for thread in job.threads))

    def discover(data, domain, preview):
        version = preview['source']['version']
        if domain == 'workspace':
            sid = data['record']['id']
            found = search_workspace_candidates(data['workspace'], [sid], expected_version=version, query='recovery')
            selected = preview_workspace_navigation(data['workspace'], found['candidate_ids'], expected_version=version)
        else:
            sid = data['segment_id']
            # The original catalogue's default title equals its conversation ID.
            found = search_archive_candidates(data['archive'], 'recovery', [sid], expected_version=version, query='recovery')
            selected = preview_archive_navigation(data['archive'], 'recovery', found['candidate_ids'], expected_version=version)
        check(domain+' discovered exact candidate', found['candidate_ids']==[sid])
        check(domain+' discovery remains metadata only', found['coverage']['source_bodies_read']==0 and not found['actual_inclusion'])
        check(domain+' discovered and manual previews agree', selected==preview)
        return worker_read(data, domain, selected)

    def summary(result):
        return {key: copy.deepcopy(result[key]) for key in
            ('source', 'handle', 'selection', 'coverage', 'content_sha256')}

    def observe(event, data):
        nonlocal evidence_path
        recovery = data['work']/'aurora_input_recovery.json'
        before_recovery = recovery.read_bytes() if recovery.exists() else None
        sources = lambda: {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for root in (data['workspace'].root, data['archive'].store.root)
            for p in root.rglob('*') if p.is_file()}
        before_sources = sources()
        if event == 'prepared':
            frozen['workspace'] = summary(discover(data, 'workspace', data['selected']))
            frozen['archive'] = summary(discover(data, 'archive', data['archive_preview']))
            evidence_path = data['work']/'frozen-read-evidence.json'
            evidence_path.write_text(json.dumps(frozen, sort_keys=True), encoding='utf-8')
        elif event in ('stale_rejected', 'changed_while_stopped', 'restart_stale_rejected'):
            worker_read(data, 'workspace', data['selected'], stale=True)
        elif event == 'refreshed':
            current = summary(discover(data, 'workspace', data['selected']))
            check('explicit refresh changes version not immutable read content',
                current['source']['version']!=frozen['workspace']['source']['version'] and
                current['handle']==frozen['workspace']['handle'] and
                current['content_sha256']==frozen['workspace']['content_sha256'])
        elif event == 'uncertain_restart':
            check('restart read begins with uncertain delivery', data['entry']['phase']=='uncertain')
            archived = summary(discover(data, 'archive', data['archive_preview']))
            check('archive exact read provenance survives process restarts', archived==frozen['archive'])
            current_preview = preview_workspace_navigation(data['workspace'], [data['record']['id']])
            current = summary(discover(data, 'workspace', current_preview))
            check('explicit current inspection leaves historical evidence distinct',
                current['source']['version']!=frozen['workspace']['source']['version'] and
                current['content_sha256']==frozen['workspace']['content_sha256'])
        elif event == 'completed':
            check('explicit recovery finished once', data['entry']['phase']=='responded' and data['provider_calls']==4)
            check('saved read evidence never silently refreshed', json.loads(evidence_path.read_text())==frozen)
        else:
            raise AssertionError('Unknown comparison checkpoint: '+event)
        check(event+' original sources unchanged by discovery/read', sources()==before_sources)
        after_recovery = recovery.read_bytes() if recovery.exists() else None
        check(event+' inspection leaves durable input state untouched', after_recovery==before_recovery)
        events.append(dict(event=event, provider_calls=data['provider_calls'],
            input_phase=data.get('entry', {}).get('phase')))

    proof = baseline.run_smoke(observer=observe)
    proof.update(discovery_checks=checks, discovery_check_count=len(checks), discovery_events=events,
        read_workers=workers, frozen_read_provenance=frozen,
        all_read_workers_closed=all(row['exit_code'] is not None and row['threads_closed'] for row in workers),
        scope='Full guarded durable runtime restarts with independent saved-source read workers; '
              'historical read evidence only, no persistent GUI drafts or provider-session recovery.')
    if not proof['all_read_workers_closed']:
        proof['status']='failed'
    return proof


if __name__ == '__main__':
    result = run_smoke()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['status']=='passed' else 1)
