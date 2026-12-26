"""Bounded, read-only verification of historical card publication evidence.

Publication intent alone is insufficient: require the matching successful shared
journal receipt and an exact reconstruction of the retained row at every hop.
This never restores a task, writes an archive or retries a publication.
"""
from copy import deepcopy
from pathlib import Path
import re

import aurora_message_card_publication as publication
from aurora_delivery_receipts import response_origin_readback
from aurora_execution_history import ordinary

MAX_EVIDENCE_BYTES = 8*1024*1024
MAX_PUBLICATION_LINKS = 8


class FrozenCompletionReader:
    """One request's bounded reader/cache; no disk access until explicitly called."""

    def __init__(self, runtime, *, check=lambda: None):
        self.runtime = runtime
        self.root = Path(runtime.script_directory)/'aurora_message_cards'
        self.check = check
        self.bytes_read = 0
        self.records = {}

    def _record(self, identity, kind):
        self.check()
        if not isinstance(identity, str) or not re.fullmatch(kind+r'-[0-9a-f]{64}', identity):
            raise ValueError('Use an exact frozen/publication handle, not a path.')
        if identity not in self.records:
            ordinary(self.root, directory=True)
            remaining = MAX_EVIDENCE_BYTES-self.bytes_read
            if remaining <= 0:
                raise ValueError('Frozen evidence request budget exhausted; narrow the card selection.')
            record, size = publication._read(self.root, identity,
                max_bytes=min(publication.MAX_RECORD_BYTES, remaining), with_size=True)
            self.bytes_read += size
            self.check()
            self.records[identity] = record
        return self.records[identity]

    def _receipt(self, descriptor, record, frozen, current):
        entry = self.runtime.get_mutation_admission_journal().inspect_entry(
            client_id='aurora-message-card', request_id=record['publication_id'])
        if not entry:
            raise ValueError('Frozen card publication has no admission evidence; keep original context.')
        admission = entry['admission']
        receipt = entry.get('terminal_receipt')
        if (admission.get('disposition') != 'admitted'
                or admission.get('command_name') != 'PUBLISH_MESSAGE_CARD'
                or not isinstance(receipt, dict) or receipt.get('terminal') is not True
                or receipt.get('status') != 'processed'
                or not admission.get('admission_id') or not admission.get('command_digest')
                or receipt.get('mutation_admission_id') != admission['admission_id']
                or receipt.get('command_digest') != admission['command_digest']
                or any(value.get('client_id') != 'aurora-message-card'
                       or value.get('request_id') != record['publication_id'] for value in (admission, receipt))):
            raise ValueError('Frozen publication receipt is missing, failed or uncertain; no recovery/replay implied.')
        result = receipt.get('card_result') or {}
        expected = dict(record_id=descriptor['record_id'], freeze_id=descriptor['freeze_id'],
            publication_id=record['publication_id'], message_id=current['message_id'],
            before_revision=frozen['source_revision'], after_revision=publication._digest(current),
            scope=frozen['scope'])
        if (result.get('success') is not True or result.get('effect_status') != 'observed'
                or any(result.get(key) != value for key, value in expected.items())
                or result.get('command_completion') != (frozen.get('command_evidence') or {}).get('completion')):
            raise ValueError('Frozen publication receipt does not match this exact retained row/evidence.')
        return admission['admission_id']

    def read(self, row):
        """Verify metadata-only predecessor links until a response-scoped freeze."""
        self.check()
        try:
            return self._read_chain(row)
        except (OSError, KeyError, TypeError, AttributeError, RecursionError) as error:
            raise ValueError('Frozen card evidence unavailable or malformed; preserve originals and inspect ('+
                             type(error).__name__+').') from error

    def _read_chain(self, row):
        current = row
        origin = response_origin_readback(row)
        if origin.get('content_matches_recorded') is not True:
            raise ValueError('Frozen projection requires an exact recorded response origin.')
        first_record = (row.get('card_publication') or {}).get('record_id')
        seen = set()
        for depth in range(MAX_PUBLICATION_LINKS):
            self.check()
            descriptor = current.get('card_publication') or {}
            record = self._record(descriptor.get('record_id'), 'publication')
            if descriptor['record_id'] in seen:
                raise ValueError('Cyclic frozen publication lineage; preserve and inspect.')
            seen.add(descriptor['record_id'])
            frozen = self._record(record.get('freeze_id'), 'freeze')['evidence']
            source = frozen['source']
            metadata = publication.publication_metadata(record['metadata'])
            if (frozen.get('source_redacted') is not False
                    or frozen.get('scope') not in ('message', 'response_commands')
                    or frozen.get('message_id') != row['message_id']
                    or frozen.get('source_revision') != publication._digest(source)
                    or record.get('stage') != 'intent'
                    or record.get('evidence_digest') != publication._digest(frozen)
                    or record.get('predecessor') != source.get('card_publication')
                    or record.get('recorded_at') != metadata['created_at']
                    or frozen.get('response_origin') != origin
                    or response_origin_readback(source) != origin):
                raise ValueError('Frozen source/metadata lineage does not agree; no guessed recovery.')
            expected = deepcopy(source)
            for field in publication.FIELDS:
                if field in metadata:
                    expected[field] = deepcopy(metadata[field])
            expected['card_publication'] = dict(record_id=descriptor['record_id'], freeze_id=record['freeze_id'],
                publication_id=record['publication_id'], actor=metadata['author']['name'],
                recorded_at=record['recorded_at'], evidence_digest=record['evidence_digest'], scope=frozen['scope'])
            if expected != current:
                raise ValueError('Retained row differs from its acknowledged publication; keep original context.')
            admission_id = self._receipt(descriptor, record, frozen, current)
            if frozen['scope'] == 'response_commands':
                completion = frozen['command_evidence']['completion']
                if completion.get('inference_request_id') != origin['origin']['inference_request_id']:
                    raise ValueError('Frozen command evidence belongs to another response.')
                self.check()
                return dict(completion=deepcopy(completion), evidence=dict(
                    source='frozen_publication', publication_record_id=first_record,
                    completion_record_id=descriptor['record_id'], freeze_id=record['freeze_id'],
                    evidence_digest=record['evidence_digest'], admission_id=admission_id,
                    verified_links=depth+1, request_evidence_bytes_read=self.bytes_read,
                    task_restored=False, replay_attempted=False, task_completion='not_established'))
            current = source
        raise ValueError('Frozen publication lineage exceeds eight links; keep original context or prepare fresh evidence.')
