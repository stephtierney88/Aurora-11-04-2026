"""Guarded real worker coverage for opt-in durable transcript mutations."""
import json
import offline_summary_context_smoke as summary

SCENARIOS=r'''
    import base64
    from aurora_history_controls import message_revision
    from aurora_transcript_store import TranscriptStore
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    runtime.CHECK_UMSGS_DECAY=runtime.CHECK_IMSGS_DECAY=False
    fresh_history()
    check('transcript default remains legacy',runtime.TRANSCRIPT_MODE=='legacy')
    check('default does not create transcript directory',not Path('aurora_transcripts').exists())
    enabled=operator('SET_TRANSCRIPT_RECORDING(full_text)')
    check('recording uses shared settings receipt',enabled['success'] and enabled['setting_results'][0]['value']=='full_text')
    recorder=runtime.TRANSCRIPT_RECORDER
    def transcript_events():return recorder.store.read(recorder.conversation_id,limit=1000)['events']
    def operations():return [e['payload']['operation'] for e in transcript_events() if e['kind']=='mutation_intent']
    runtime.update_chat_history('user','DURABLE_ORIGINAL_SENTINEL')
    target=next(r for r in runtime.get_chat_history_store() if 'DURABLE_ORIGINAL_SENTINEL' in str(r.get('content')))
    body=base64.urlsafe_b64encode(json.dumps('DURABLE_EDITED_SENTINEL').encode()).decode()
    edit=operator('UPDATE_MESSAGE('+target['message_id']+','+message_revision(target)+','+body+',on)')
    check('panel-style exact edit and pin journaled',edit['success'] and edit['history_command_results'][0]['transcript']['status']=='recorded')
    target=next(r for r in runtime.get_chat_history_store() if r.get('message_id')==target['message_id'])
    policy=operator('SET_MESSAGE_POLICY('+target['message_id']+','+message_revision(target)+',{"decay_minutes":-1})')
    check('message policy journaled',policy['success'] and 'SET_MESSAGE_POLICY' in operations())
    check('pin command journaled',operator('PIN(transcript protected pin)')['success'] and 'PIN' in operations())
    check('range clear journaled',operator('CLEAR_NOPIN%(100,oldest)')['success'] and 'CLEAR_NOPIN%' in operations())
    with runtime.HISTORY_LOCK:
        fixture=dict(message_id='transcript-delete-fixture',role='user',timestamp='2026-01-01 01:02:03',Exemption='None',content={'type':'text','text':'delete fixture original'})
        runtime.publish_chat_history(list(runtime.get_chat_history_store())+[fixture],'fixture_seed',actor='fixture')
    check('timestamp edit journaled',operator('EDIT_MSGS(2026-01-01 01:02:03,delete fixture edited)')['success'] and 'EDIT_MSGS' in operations())
    check('timestamp delete journaled',operator('DELETE_MSG(2026-01-01 01:02:03)')['success'] and 'DELETE_MSG' in operations())
    original_events=json.dumps(transcript_events())
    check('original and edited text both survive deletion', 'DURABLE_ORIGINAL_SENTINEL' in original_events and 'DURABLE_EDITED_SENTINEL' in original_events)
    handoff=Path('journal-handoff.txt');handoff.write_text('DURABLE_HANDOFF_SENTINEL',encoding='utf-8')
    imported=operator('RETRIEVE_HANDOFF('+json.dumps(str(handoff.resolve()))+')')
    check('handoff import journaled',imported['success'] and 'RETRIEVE_HANDOFF' in operations())
    before_intents=operations().count('RETRIEVE_HANDOFF')
    operator('RETRIEVE_HANDOFF('+json.dumps(str(handoff.resolve()))+')')
    check('duplicate handoff adds no duplicate mutation',operations().count('RETRIEVE_HANDOFF')==before_intents)
    runtime.update_chat_history('user','old expiring row')
    old=next(r for r in runtime.get_chat_history_store() if 'old expiring row' in str(r.get('content')))
    operator('SET_MESSAGE_POLICY('+old['message_id']+','+message_revision(old)+',{"decay_minutes":0})')
    operator('SET_MESSAGE_POLICY_MODE(explicit)')
    runtime.update_chat_history('user','expire earlier row')
    check('append and age decay are separate durable events','age_decay' in operations() and not any(r.get('message_id')==old['message_id'] for r in runtime.get_chat_history_store()))
    runtime.ADD_UMSGS_TO_HISTORY=False
    runtime.update_chat_history('user','SUPPRESSED_ORIGINAL_SENTINEL')
    runtime.ADD_UMSGS_TO_HISTORY=True
    check('retention-disabled submission recorded without injection',any(e['kind']=='append_suppressed' for e in transcript_events()) and not any('SUPPRESSED_ORIGINAL_SENTINEL' in str(r) for r in runtime.get_chat_history_store()))
    runtime.MAX_IMAGES_IN_HISTORY=1
    runtime.manage_image_history('PRIVATE_IMAGE_BYTES_A',image_timestamp='2026-11-01 12:00:01')
    runtime.manage_image_history('PRIVATE_IMAGE_BYTES_B',image_timestamp='2026-11-01 12:00:02')
    check('image lifecycle journaled as pointers','image_detail_and_eviction' in operations() and 'PRIVATE_IMAGE_BYTES' not in json.dumps(transcript_events()))
    runtime.update_chat_history('user','ordinary text before compaction')
    summary_mode[0]='normal'
    compacted=result(encode_command('AURORA_COMPACTION'))
    check('ordinary compaction publishes journal receipt',compacted['success'] and compacted['transcript']['status']=='recorded' and 'AURORA_COMPACTION' in operations())
    runtime.update_chat_history('user','ordinary text before coordinated pair')
    pair=result(encode_command('AURORA_COMPACTION',coordinated=True))
    check('coordinated candidates generated with recording on',pair['success'])
    applied=result(encode_command('CONTEXT_SOURCE',op='apply_bundle',source_id=pair['source_id'],expected_version=pair['frozen_version']))
    check('coordinated publication journaled',applied['success'] and applied['transcript']['status']=='recorded' and 'coordinated_context_pair' in operations())
    verified=TranscriptStore(recorder.store.root).verify(recorder.conversation_id)
    check('reopened journal verifies chain and all completions',verified['verified_events']>20 and verified['unresolved_intents']==0)
    check('derived projection refresh is journaled','generated_pinned_information' in operations())
    # Simulated disk failure: no real storage damage; next user command must still disable recording.
    append=recorder.store.append
    recorder.store.append=lambda *a,**k:(_ for _ in ()).throw(OSError('fixture disk unavailable'))
    old_ids=[r['message_id'] for r in runtime.get_chat_history_store()]
    failed=operator('PIN(must not appear)')
    check('storage failure rejects before history change',not failed['success'] and [r['message_id'] for r in runtime.get_chat_history_store()]==old_ids)
    check('recording fault visible in state',runtime.transcript_runtime.snapshot(runtime)['status']=='faulted')
    recorder.store.append=append
    check('operator can return to legacy after fault',operator('SET_TRANSCRIPT_RECORDING(legacy)')['success'])
    check('legacy mutations still available',operator('PIN(legacy restored)')['success'])
    check('historical recording persists unchanged',TranscriptStore(recorder.store.root).verify(recorder.conversation_id)==verified)
    # The user-facing metadata promise must hold through real decay/eviction,
    # not only direct calls to the journal projection helper.
    check('metadata recording explicitly enabled',operator('SET_TRANSCRIPT_RECORDING(metadata)')['success'])
    metadata_recorder=runtime.TRANSCRIPT_RECORDER
    with runtime.HISTORY_LOCK:
        pinned=dict(message_id='metadata-expiring-pin',role='assistant',timestamp='2026-01-01 01:00:00',
            Exemption='Pinned',important=True,content={'type':'text','text':'METADATA_BODY_NOT_STORED'},
            context_policy={'importance':6,'relevance':8,'decay_minutes':0},
            description='Important route correction',tags=['route','correction'])
        image=dict(message_id='metadata-evicted-image',role='user',timestamp='2026-01-01 01:00:00',
            Exemption='Image',pinned=True,content={'type':'image','data':'METADATA_PIXELS_NOT_STORED','detail':'low'},
            context_policy={'importance':6,'relevance':8,'decay_minutes':-1},tags=['landmark'])
        runtime.publish_chat_history([pinned,image],'metadata_fixture_seed',actor='fixture')
    runtime.update_chat_history('user','trigger metadata decay')
    runtime.manage_image_history('METADATA_NEW_PIXELS',image_timestamp='2026-11-11 01:00:00')
    events=metadata_recorder.store.read(metadata_recorder.conversation_id,limit=1000)['events']
    removed={row['message_id']:row for event in events if event['kind']=='mutation_intent'
             for row in event['payload']['removed']}
    check('expired pin preserves old scores and annotation',removed['metadata-expiring-pin']['Exemption']=='Pinned'
          and removed['metadata-expiring-pin']['context_policy']==pinned['context_policy']
          and removed['metadata-expiring-pin']['tags']==pinned['tags']
          and removed['metadata-expiring-pin']['description']==pinned['description'])
    check('evicted image preserves historical pin and scores',removed['metadata-evicted-image']['pinned'] is True
          and removed['metadata-evicted-image']['context_policy']==image['context_policy']
          and removed['metadata-evicted-image']['tags']==['landmark'])
    check('metadata removal stores neither bodies nor pixels',all(value not in json.dumps(events)
          for value in ('METADATA_BODY_NOT_STORED','METADATA_PIXELS_NOT_STORED','METADATA_NEW_PIXELS')))
    check('metadata journal verifies without pending intents',metadata_recorder.store.verify(metadata_recorder.conversation_id)['unresolved_intents']==0)
    check('legacy restored after metadata coverage',operator('SET_TRANSCRIPT_RECORDING(legacy)')['success'])
    runtime.SEND_TO_MODEL=False
'''

def run_smoke():
    continuation=summary.continuation
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,summary.SCENARIOS+'\n'+SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()

if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
