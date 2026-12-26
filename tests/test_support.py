"""Deterministic cadence, local ownership, opt-out and release privacy boundaries."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from aurora_support import DAY,SupportStore,defaults,startup_decision,public_url,support_config,support_details
from aurora_support_panel import SupportPanel
from aurora_panel_layout import CollapsibleSection
from aurora_recording_gate import RecordingGate

NOW=1767225600


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='aurora-support386-');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.store=SupportStore(self.root/'state')

    def test_first_day_probability_accent_subset_and_opt_out(self):
        for draw,style in ((0,'accent'),(.02,'quiet'),(.04,None)):
            state,d=startup_decision(defaults(),now=NOW,draw=lambda:draw)
            self.assertEqual(d['style'],style);self.assertEqual(d['probability'],1/30);self.assertEqual(state['days'],1)
        state=defaults();state['popups']=False
        self.assertEqual(startup_decision(state,now=NOW,draw=lambda:0)[1]['style'],'quiet')
        state['enabled']=False
        after,d=startup_decision(state,now=NOW,draw=lambda:self.fail('disabled drew'))
        self.assertEqual(after,state);self.assertIsNone(d['style'])

    def test_same_day_reopen_and_clock_reversal_never_reroll(self):
        self.assertEqual(self.store.startup(now=NOW,draw=lambda:0)['style'],'accent')
        original=self.store.path.read_bytes()
        for now in (NOW+1,NOW-1):
            self.assertIsNone(SupportStore(self.store.root).startup(now=now,draw=lambda:self.fail('rerolled'))['style'])
        self.assertEqual(original,self.store.path.read_bytes())

    def test_streak_and_nonconsecutive_use_cap_at_one_in_fifteen(self):
        for step in (1,2):
            state=defaults();prob=[]
            for day in range(30):
                state,d=startup_decision(state,now=NOW+day*step*DAY,draw=lambda:.99);prob.append(d['probability'])
            self.assertEqual(prob[0],1/30);self.assertEqual(prob[-1],1/15)
            self.assertTrue(all(1/30<=p<=1/15 for p in prob))
        self.assertEqual(state['streak'],1)

    def test_weekly_cap_and_thirty_day_snooze(self):
        self.store.startup(now=NOW,draw=lambda:0)
        for day in range(1,7):self.assertIsNone(self.store.startup(now=NOW+day*DAY,draw=lambda:self.fail('cooldown drew'))['style'])
        self.assertTrue(self.store.startup(now=NOW+7*DAY,draw=lambda:0)['style'])
        self.store.snooze(now=NOW+7*DAY)
        self.assertIsNone(self.store.startup(now=NOW+36*DAY,draw=lambda:self.fail('snooze drew'))['style'])
        self.assertTrue(self.store.startup(now=NOW+37*DAY,draw=lambda:0)['style'])

    def test_settings_persist_and_cannot_write_counters(self):
        self.store.preferences(enabled=False,animation=False,popups=False)
        other=SupportStore(self.store.root);self.assertFalse(other.read()['enabled'])
        with self.assertRaises(ValueError):other.preferences(days=100)
        self.assertIsNone(other.startup(now=NOW,draw=lambda:self.fail('opt out drew'))['style'])

    def test_competing_panels_share_one_claim_and_gate_failure_is_safe(self):
        def launch(_):
            try:return SupportStore(self.store.root).startup(now=NOW,draw=lambda:0)['style']
            except OSError:return None
        self.store.preferences(animation=False)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(launch,range(2)))
        self.assertEqual(results.count('accent'),1);self.assertEqual(self.store.read()['days'],1)
        raw=self.store.path.read_bytes()
        with RecordingGate(self.store.root,exclusive=True):
            with self.assertRaises(OSError):self.store.startup(now=NOW+10*DAY,draw=lambda:0)
        self.assertEqual(raw,self.store.path.read_bytes())

    def test_corrupt_state_and_failed_replace_do_not_reset_or_leave_scratch(self):
        self.store.preferences(enabled=False);self.store.path.write_text('{broken')
        with self.assertRaises(ValueError):self.store.startup(now=NOW)
        self.assertEqual(self.store.path.read_text(),'{broken')
        self.store.path.write_text(json.dumps(defaults()));before=self.store.path.read_bytes()
        with patch('aurora_support.os.replace',side_effect=OSError('fixture failure')):
            with self.assertRaises(OSError):self.store.startup(now=NOW,draw=lambda:0)
        self.assertEqual(before,self.store.path.read_bytes());self.assertFalse(list(self.store.root.glob('.support-*.tmp')))

    def test_public_destination_validation_excludes_credentials_and_bank_links(self):
        for url in ('https://cash.app/$Example','https://venmo.com/u/example','https://paypal.me/Example','https://ko-fi.com/example','https://github.com/sponsors/example'):
            self.assertEqual(public_url(url),url)
        for url in ('http://ko-fi.com/example','https://bank.example/account/123','https://user@example.com/a','https://ko-fi.com/example?token=private','file:///C:/private','https://ko-fi.com.evil.example/a','https://paypal.me/Example/30','https://ko-fi.com/%61'):
            with self.assertRaises(ValueError):public_url(url)
        self.assertEqual(support_config(self.root/'absent.json'),'')

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / 'tools/build_public_snapshot.py').is_file(),
                         'Private release tooling is required for this packaging check')
    def test_public_export_allows_only_valid_public_config_and_never_usage_state(self):
        from tools.build_public_snapshot import selected, audit
        config=self.root/'aurora_support.json';config.write_text(json.dumps(dict(schema='aurora.public-support.v1',url='')))
        self.assertTrue(selected('aurora_support.json'));self.assertFalse(selected('support-state.json'))
        self.assertFalse(audit(self.root)['findings'])
        config.write_text(json.dumps(dict(schema='aurora.public-support.v1',url='https://bank.example/private')))
        self.assertTrue(any(r['kind']=='invalid public donation destination' for r in audit(self.root)['findings']))
        config.write_text(json.dumps(dict(schema='aurora.public-support.v1',url='')))
        (self.root/'support-state.json').write_text(json.dumps(defaults()))
        self.assertTrue(any(r['kind']=='private/local state or excluded helper' for r in audit(self.root)['findings']))

    def test_configured_alternatives_and_credit_are_public_only(self):
        p=self.root/'aurora_support.json';value=dict(schema='aurora.public-support.v1',url='https://venmo.com/u/example',alternatives=['https://cash.app/$Example'],credit='@Example')
        p.write_text(json.dumps(value));d=support_details(p);self.assertEqual(d['alternatives'],value['alternatives']);self.assertEqual(d['credit'],'@Example')
        self.assertEqual(d['url'], value['url'])
        value['bank_account']='not-allowed';p.write_text(json.dumps(value))
        with self.assertRaises(ValueError):support_details(p)


class PanelTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict('os.environ',{'AURORA_SUPPORT_DISABLED':'0'});env.start();self.addCleanup(env.stop)
        self.tmp=tempfile.TemporaryDirectory(prefix='aurora-support-ui386-');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'aurora_support.json').write_text(json.dumps(dict(schema='aurora.public-support.v1',url='https://ko-fi.com/example')))
        self.app=tk.Tk();self.app.withdraw();self.addCleanup(self.app.destroy);self.errors=[]
        self.app.report_callback_exception=lambda k,e,t:self.errors.append(str(e));self.app.ui_preferences={}
        self.app.layout_shell=tk.Frame(self.app);self.app.layout_shell.pack(fill='both',expand=True)
        self.app.header_frame=tk.Frame(self.app.layout_shell);self.app.header_frame.pack(fill='x')
        def section(parent,title):
            s=CollapsibleSection(parent,title);s.pack(fill='x');return s
        self.app._new_settings_section=section;self.app.portal_motion_var=tk.BooleanVar(value=True)
        self.store=SupportStore(self.root/'local');self.panel=SupportPanel(self.app,self.root,store=self.store);self.panel.settings(self.app.layout_shell)
        self.addCleanup(self.panel.close)

    def start(self,draw=0):
        with patch.object(self.app,'winfo_viewable',return_value=True),patch.object(self.store,'startup',side_effect=lambda:self.store.transaction(lambda s:startup_decision(s,now=NOW,draw=lambda:draw))):self.panel.startup()

    def test_startup_shows_single_nonmodal_banner_without_provider_or_link(self):
        focus=self.app.focus_get()
        with patch('aurora_support_panel.webbrowser.open') as opened:
            self.start();banner=self.panel.banner;self.panel.startup()
            self.assertIs(banner,self.panel.banner);opened.assert_not_called()
        self.assertIsNone(self.app.grab_current());self.assertIs(self.app.focus_get(),focus)
        self.assertEqual(self.store.read()['days'],1);self.assertFalse(self.errors)

    def test_snooze_and_disable_persist_while_support_remains_manual(self):
        self.start();self.panel.snooze();self.assertIsNone(self.panel.banner)
        self.panel.disable();self.assertFalse(self.store.read()['enabled'])
        with patch('aurora_support_panel.webbrowser.open') as opened:
            self.panel.open_link();opened.assert_called_once_with('https://ko-fi.com/example',new=2)

    def test_unconfigured_and_managed_sessions_never_arm_or_create_state(self):
        (self.root/'aurora_support.json').write_text(json.dumps(dict(schema='aurora.public-support.v1',url='')))
        p=SupportPanel(self.app,self.root,store=self.store);p.arm();self.assertIsNone(p.timer);p.close()
        with patch.dict('os.environ',{'AURORA_SUPPORT_DISABLED':'1'}):self.panel.arm()
        self.assertIsNone(self.panel.timer);self.assertFalse(self.store.root.exists())

    def test_hidden_settings_have_no_animation_and_close_cancels_owned_timer(self):
        self.panel.style='accent';self.panel.animate();self.assertIsNone(self.panel.pulse_timer)
        self.panel.arm();self.assertIsNotNone(self.panel.timer)
        owned=self.panel.timer;self.panel.close();self.assertNotIn(owned,self.app.tk.call('after','info'))

    def test_preference_failure_restores_checkbox_and_preserves_durable_values(self):
        self.panel.vars['enabled'].set(False)
        with patch.object(self.store,'preferences',side_effect=OSError('locked')):self.panel.save_preferences()
        self.assertTrue(self.panel.vars['enabled'].get());self.assertIn('not confirmed',self.panel.message.get())

    def test_changing_motion_in_an_open_panel_respects_another_panels_opt_out(self):
        other = SupportStore(self.store.root)
        other.preferences(enabled=False, popups=False)
        self.panel.vars['animation'].set(False)
        self.panel.save_preferences()
        for name in ('enabled', 'popups', 'animation'):
            self.assertFalse(other.read()[name], name)
            self.assertFalse(self.panel.vars[name].get(), name)

    def test_motion_off_stops_highlight_without_blocking_other_controls(self):
        self.panel.style='accent';self.app.portal_motion_var.set(False)
        with patch.object(self.panel.link,'winfo_ismapped',return_value=True):self.panel.animate()
        self.assertIsNone(self.panel.pulse_timer);self.assertFalse(self.errors)

    def test_alternative_click_is_explicit_and_unconfigured_url_is_ignored(self):
        self.panel.alternatives=['https://cash.app/$Example']
        with patch('aurora_support_panel.webbrowser.open') as opened:
            self.panel.open_link('https://paypal.me/Other');opened.assert_not_called()
            self.panel.open_link(self.panel.alternatives[0]);opened.assert_called_once_with(self.panel.alternatives[0],new=2)
