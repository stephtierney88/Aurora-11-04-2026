"""Guarded production assembly of the new default and its shared-setting escapes."""
import json
import offline_card_projection_smoke as base

PRESET_SCENARIOS=r'''
    # Seed two ordinary user spans plus six recent messages after the published
    # older response. This is context-fixture setup, never restoration of a task.
    with runtime.HISTORY_LOCK:
        rows.clear();rows.append(published)
        for index in range(8):
            rows.append(dict(message_id='recent-preset-'+str(index),role='user' if index in (0,7) else 'assistant',
                Exemption='None',timestamp=row['timestamp'],content=dict(type='text',text='KEEP_RECENT_EXACT_'+str(index))))
        prior_rows=copy.deepcopy(rows)
    check('default preset accepted through shared setter',operator('SET_CARD_PROJECTION('+runtime.card_projection.DEFAULT_CONFIG+')')['success'])
    check('default preset production request dispatched',input_turn('CURRENT_EXACT_PRESET_REQUEST'))
    audit=runtime.runtime_state['last_card_projection'];packet=packets[-1]
    check('hybrid default emitted a verified older summary',audit['mode']=='hybrid' and audit['projected_occurrences']==1
        and audit['rows'][0]['completion_evidence']['source']=='frozen_publication')
    texts=[m.get('content') for m in packet['messages']]
    check('hybrid omitted old original from wire',published['content']['text'] not in texts)
    check('hybrid kept recent exact messages',all('KEEP_RECENT_EXACT_'+str(i) in texts for i in range(8)))
    check('hybrid kept current user instruction',any('CURRENT_EXACT_PRESET_REQUEST' in str(x) for x in texts))
    check('hybrid preserved stored evidence',all(next(r for r in rows if r.get('message_id')==old['message_id'])==old for old in prior_rows))
    assembled=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['assembled']
    check('hybrid actual request accounting includes projected source',assembled['card_projection']['mode']=='hybrid'
        and any(r.get('card_projection_view')=='summary' for r in assembled['rows']))
    for config in [dict(mode='hybrid',keep_original=['frozen-fixture']),dict(mode='off')]:
        check('original escape accepted',operator('SET_CARD_PROJECTION('+json.dumps(config)+')')['success'])
        check('original escape dispatched',input_turn('Inspect unchanged original escape.'))
        check('original escape restores retained text',any(m.get('content')==published['content']['text'] for m in packets[-1]['messages']))
'''


def run_smoke():
    previous=base.SCENARIOS
    try:
        base.SCENARIOS=previous.replace(
            "dict(summary='Acknowledged historical fixture summary.')",
            "dict(summary='Acknowledged historical fixture summary.',preferred_view='summary')",1).replace(
            "    check('native/network guard remained untriggered'",
            PRESET_SCENARIOS+"\n    check('native/network guard remained untriggered'",1)
        return base.run_smoke()
    finally:
        base.SCENARIOS=previous


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
