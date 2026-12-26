import copy
import unittest
from unittest.mock import patch
from aurora_message_policy import *
from aurora_history_controls import parse_history_arguments,plan_history_change,message_revision
from aurora_conversation import build_conversation_snapshot,message_metadata
from aurora_compaction_targets import select_history as compact_select


def row(identity, **fields):
    return dict(message_id=identity,role='user',timestamp='2026-11-09T12:00:00Z',
                content={'type':'text','text':identity},Exemption='None',**fields)


class MessagePolicyTests(unittest.TestCase):
    def test_strict_parameters_and_round_trip(self):
        good={'decay_minutes':-1,'importance':4,'relevance':9,'placement':'prefix','protect_clear':True}
        self.assertEqual(decode_policy(encode_policy(good)),good)
        self.assertEqual(decode_policy(json.dumps(good)),good)
        for value in [{'bad':1},{'importance':True},{'relevance':11},{'decay_minutes':-.5},
                      {'decay_minutes':float('nan')},{'protect_clear':'yes'},{'placement':'system'}]:
            with self.subTest(value=value),self.assertRaises(ValueError):normalize_policy(value)

    def test_legacy_does_not_apply_saved_overrides(self):
        entry=row('a',context_policy={'decay_minutes':-1,'protect_clear':True,'inclusion':'always','placement':'prefix'})
        self.assertFalse(protected_for(entry,'clear','legacy'))
        self.assertEqual(select_history([entry],[],'legacy'),[])
        self.assertEqual(split_placement([entry],'legacy'),([],[entry]))

    def test_age_expiry_immunity_and_weighted_threshold(self):
        settings=dict(ordinary_enabled=True,ordinary_minutes=10)
        entry=row('a',context_policy=dict(importance=4,relevance=9,importance_weight=1,relevance_weight=2))
        actual=decay_state(entry,settings,mode='explicit',now='2026-11-09T12:31:00Z')
        self.assertAlmostEqual(actual['threshold_minutes'],32)
        self.assertFalse(actual['expired'])
        self.assertTrue(decay_state(entry,settings,mode='explicit',now='2026-11-09T12:33:00Z')['expired'])
        entry['context_policy']['decay_minutes']=-1
        self.assertFalse(decay_state(entry,settings,mode='explicit',now='2027-11-09')['expired'])
        self.assertFalse(protected_for(entry,'clear','explicit'))

    def test_zero_unknown_time_and_image_expiry(self):
        entry=row('a',context_policy={'decay_minutes':0})
        self.assertTrue(decay_state(entry,{},mode='explicit',now='2026-11-09T12:00:01Z')['expired'])
        entry['timestamp']='unknown'
        self.assertFalse(decay_state(entry,{},mode='explicit')['expired'])
        entry=row('image',context_policy={'decay_minutes':1});entry['content']={'type':'image','data':'secretpixels'}
        self.assertFalse(decay_state(entry,{'ordinary_enabled':True,'ordinary_minutes':0},mode='legacy')['expired'])
        self.assertTrue(decay_state(entry,{},mode='explicit',now='2026-11-09T12:02:00Z')['expired'])

    def test_protections_are_independent_and_legacy_inherited(self):
        entry=row('a',context_policy={'protect_compaction':True})
        self.assertTrue(protected_for(entry,'compaction','explicit'))
        for key in ('clear','delete','eviction'):self.assertFalse(protected_for(entry,key,'explicit'))
        entry['Exemption']='Pinned';self.assertTrue(protected_for(entry,'clear','explicit'))
        entry['context_policy']['protect_clear']=False;self.assertFalse(protected_for(entry,'clear','explicit'))

    def test_selection_and_placement_do_not_duplicate_or_reorder_store(self):
        entries=[row('a',context_policy={'inclusion':'always','placement':'prefix'}),row('b'),
                 row('c',context_policy={'inclusion':'exclude'}),row('d',context_policy={'placement':'tail'})]
        before=copy.deepcopy(entries)
        selected=select_history(entries,entries[1:],'explicit')
        self.assertEqual([r['message_id'] for r in selected],['a','b','d'])
        prefix,normal=split_placement(selected,'explicit')
        self.assertEqual([r['message_id'] for r in prefix+normal],['a','b','d'])
        self.assertEqual(entries,before)

    def test_always_limit_fails_explicitly(self):
        entries=[row(str(i),context_policy={'inclusion':'always'}) for i in range(3)]
        with patch('aurora_message_policy.MAX_ALWAYS_ROWS',2),self.assertRaises(ValueError):select_history(entries,[],'explicit')

    def test_revision_checked_policy_and_reset_preserve_role_order_text(self):
        entries=[row('a'),row('b')];original=copy.deepcopy(entries)
        options=parse_history_arguments('SET_MESSAGE_POLICY',['a',message_revision(entries[0]),encode_policy({'placement':'prefix'})])
        changed,result=plan_history_change(entries,options,editor='operator',edited_at='now')
        self.assertEqual(result['edited_count'],1);self.assertEqual(changed[0]['role'],'user')
        self.assertEqual(changed[0]['content'],entries[0]['content']);self.assertEqual(entries,original)
        with self.assertRaises(ValueError):plan_history_change(changed,options)
        reset=parse_history_arguments('SET_MESSAGE_POLICY',['a',message_revision(changed[0]),'{}'])
        restored,_=plan_history_change(changed,reset)
        self.assertEqual(restored[0]['context_policy'],{})

    def test_managed_context_and_atomic_delete_protection(self):
        entry=row('a',context_policy={'protect_delete':True});entry['Exemption']='Init'
        options=parse_history_arguments('SET_MESSAGE_POLICY',['a',message_revision(entry),'{}'])
        with self.assertRaises(ValueError):plan_history_change([entry],options)
        options=parse_history_arguments('DELETE_MSG',[entry['timestamp']])
        with self.assertRaises(ValueError):plan_history_change([entry],options,policy_mode='explicit')
        self.assertEqual(plan_history_change([entry],options,policy_mode='legacy')[0],[])

    def test_clear_and_compaction_use_operation_specific_policy(self):
        entries=[row('a',context_policy={'protect_clear':True}),row('b',context_policy={'protect_compaction':True})]
        clear=parse_history_arguments('CLEAR',[])
        self.assertEqual([r['message_id'] for r in plan_history_change(entries,clear,policy_mode='explicit')[0]],['a'])
        self.assertEqual(compact_select(entries,{},policy_mode='explicit')['replaceable_ids'],['a'])
        self.assertEqual(compact_select(entries,{})['replaceable_ids'],['a','b'])

    def test_projection_shows_effective_overrides_and_preserves_archive_fields(self):
        entries=[row('a',context_policy={'decay_minutes':-1,'inclusion':'always','placement':'prefix'},policy_modified_at='2026-11-09T12:01:00Z')]
        snapshot=build_conversation_snapshot({'history_store':entries,'recent_prompt_history':entries},policy_mode='explicit')
        visible=snapshot['current']['rows'][0]
        self.assertEqual(visible['context_policy'],entries[0]['context_policy'])
        details=' '.join(message_metadata(visible,{}))
        self.assertIn('age expiry: off',details);self.assertIn('place: prefix',details)
        self.assertNotIn('secretpixels',json.dumps(snapshot))

    def test_explicit_clear_immunity_in_targeted_and_percentage_clear(self):
        entry=row('a',context_policy={'protect_clear':True});entry['Exemption']='Pinned'
        for name,args in [('CLEAR%', ['100']),('CLEAR_PIN', [])]:
            options=parse_history_arguments(name,args)
            self.assertEqual(plan_history_change([entry],options,policy_mode='explicit')[0],[entry])
            self.assertEqual(plan_history_change([entry],options,policy_mode='legacy')[0],[])

    def test_filter_sort_is_pure_and_unknowns_are_last(self):
        rows=[dict(message_id='a',text='hello',role='user',timestamp='2026-01-01',pinned=True),
              dict(message_id='b',text='world',role='assistant',timestamp='2026-02-01',important=True,edited_at='2026-03-01'),
              dict(message_id='c',text='image',role='user',kind='image',retained=False,timestamp='unknown')]
        original=copy.deepcopy(rows)
        self.assertEqual([r['message_id'] for r in filter_rows(rows,facet='Pinned or important')],['a','b'])
        self.assertEqual([r['message_id'] for r in filter_rows(rows,sort='Newest first')],['b','a','c'])
        self.assertEqual([r['message_id'] for r in filter_rows(rows,sort='Last edited')],['b','a','c'])
        self.assertEqual([r['message_id'] for r in filter_rows(rows,facet='Removed',query='IMAGE')],['c'])
        self.assertEqual(rows,original)

    def test_protected_filter_includes_explicit_age_immunity_only_when_active(self):
        rows=[dict(message_id='a',text='immune',policy_readback={'mode':'explicit','effective':{'decay_minutes':-1}}),
              dict(message_id='b',text='inactive',policy_readback={'mode':'legacy','effective':{'decay_minutes':-1}})]
        self.assertEqual([row['message_id'] for row in filter_rows(rows,facet='Protected')],['a'])


if __name__=='__main__':unittest.main()
