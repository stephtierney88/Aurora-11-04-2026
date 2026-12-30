"""Local-only avatar priority, lifecycle and command-boundary checks."""
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from aurora_avatar_preview import AvatarPreview, AvatarPreviewState, preview_command, POSES


class StateTests(unittest.TestCase):
    def test_default_is_hidden_and_has_no_model_authority(self):
        state=AvatarPreviewState();self.assertFalse(state.visible)
        self.assertFalse(state.simulated_pose('look_right',expected_revision=0)['applied'])

    def test_user_drag_invalidates_earlier_pose_and_blocks_current(self):
        state=AvatarPreviewState();state.show();rev=state.revision;state.begin_drag('avatar')
        self.assertFalse(state.simulated_pose('point_right',expected_revision=rev)['applied'])
        self.assertFalse(state.simulated_pose('point_right',expected_revision=state.revision)['applied'])
        state.end_drag();self.assertFalse(state.simulated_pose('look_right',expected_revision=rev)['applied'])
        self.assertTrue(state.simulated_pose('point_right',expected_revision=state.revision)['applied'])

    def test_hide_cannot_be_reversed_by_simulated_ai(self):
        state=AvatarPreviewState();state.show();rev=state.revision;state.hide()
        self.assertFalse(state.simulated_pose('look_right',expected_revision=rev)['applied'])
        self.assertFalse(state.simulated_pose('look_right',expected_revision=state.revision)['applied']);self.assertFalse(state.visible)

    def test_user_opacity_and_pose_revoke_old_intent(self):
        state=AvatarPreviewState();state.show();rev=state.revision;state.set_opacity(.5);state.set_pose('look_left')
        self.assertFalse(state.simulated_pose('look_right',expected_revision=rev)['applied']);self.assertEqual(state.pose,'look_left')

    def test_duplicate_revision_does_not_apply_twice(self):
        state=AvatarPreviewState();state.show();rev=state.revision
        self.assertTrue(state.simulated_pose('surprised',expected_revision=rev)['applied'])
        self.assertFalse(state.simulated_pose('surprised',expected_revision=rev)['applied'])

    def test_bad_values_are_inert(self):
        state=AvatarPreviewState()
        for value in (True,float('nan'),float('inf'),0,1.1,'0.8'):
            with self.subTest(value=value),self.assertRaises(ValueError):state.set_opacity(value)
        with self.assertRaises(ValueError):state.set_pose('file.gif')
        with self.assertRaises(ValueError):state.begin_drag('avatar')
        self.assertEqual(state,AvatarPreviewState())

    def test_close_retires_requests(self):
        state=AvatarPreviewState();state.show();state.close()
        with self.assertRaises(ValueError):state.show()
        with self.assertRaises(ValueError):state.simulated_pose('idle',expected_revision=state.revision)

    def test_commands_are_closed_and_do_not_accept_assets_or_raw_commands(self):
        self.assertEqual(preview_command('hide_pet'),('hide',None));self.assertEqual(preview_command('hide_ai_avatar'),('hide',None))
        for pose in POSES:self.assertEqual(preview_command('avatar_pose('+pose+')'),('pose',pose))
        self.assertEqual(preview_command('avatar_emote surprised'),('pose','surprised'))
        self.assertEqual(preview_command('avatar_opacity 0.7'),('opacity',.7))
        self.assertEqual(preview_command('avatar_style ghost'),('style','ghost'))
        self.assertEqual(preview_command('avatar_skin ed'),('skin','ed'))
        for text in ('TASK_STOP()','avatar_pose(file.gif)','avatar_pose idle; hide_pet','avatar_pose idle\nhide_pet','avatar_opacity nan','avatar_opacity 0.1'):
            with self.subTest(text=text),self.assertRaises(ValueError):preview_command(text)

    def test_skin_and_style_switches_revoke_older_intent(self):
        state=AvatarPreviewState();state.show();rev=state.revision;state.set_style('panel');state.set_skin('basic')
        self.assertFalse(state.simulated_pose('grin',expected_revision=rev)['applied'])
        with self.assertRaises(ValueError):state.set_skin('download.gif')
        with self.assertRaises(ValueError):state.set_style('invisible')


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.addCleanup(self.root.destroy)
        self.calls=[];self.errors=[];self.root.report_callback_exception=lambda kind,error,tb:self.errors.append(str(error))
        self.preview=AvatarPreview(self.root,open_console=lambda:self.calls.append('console'));self.addCleanup(self.preview.close)

    def show(self):self.preview.show();self.root.update_idletasks()

    def test_construction_is_inert_and_show_reuses_two_windows(self):
        self.assertEqual(self.root.winfo_children(),[]);self.show();windows=(self.preview.avatar,self.preview.palette)
        self.preview.show();self.assertEqual((self.preview.avatar,self.preview.palette),windows)
        self.assertEqual(len(self.root.winfo_children()),2);self.assertFalse(self.calls)

    def test_hide_aliases_withdraw_both_and_only_explicit_show_restores(self):
        self.show()
        for command in ('hide_pet','hide_ai_avatar'):
            self.preview.command.set(command);self.preview.submit()
            self.assertEqual(self.preview.avatar.state(),'withdrawn');self.assertEqual(self.preview.palette.state(),'withdrawn')
            self.assertFalse(self.preview.simulate('point_right')['applied']);self.preview.show()

    def test_pose_and_opacity_commands_render_locally(self):
        self.show()
        for pose in POSES:
            self.preview.command.set('avatar_pose '+pose);self.preview.submit();self.assertEqual(self.preview.state.pose,pose)
        self.preview.command.set('avatar_opacity 0.6');self.preview.submit();self.assertEqual(self.preview.state.opacity,.6)
        self.assertFalse(self.calls);self.assertFalse(self.errors)

    def test_drag_moves_only_selected_surface_and_revokes_pose(self):
        self.show();p=self.preview;old=p.palette.geometry();rev=p.state.revision
        event=SimpleNamespace(x_root=p.avatar.winfo_x()+20,y_root=p.avatar.winfo_y()+15)
        p.begin_drag(event,p.avatar,'avatar');self.assertFalse(p.simulate('point_left',expected_revision=rev)['applied'])
        p.move_drag(SimpleNamespace(x_root=100,y_root=100));p.end_drag();self.root.update_idletasks()
        self.assertEqual(p.palette.geometry(),old);self.assertIsNone(p.state.dragging)

    def test_failed_build_releases_only_its_windows(self):
        unrelated=tk.Toplevel(self.root);unrelated.withdraw()
        with patch.object(self.preview,'_header',side_effect=RuntimeError('fixture')):
            with self.assertRaises(RuntimeError):self.preview.show()
        self.assertEqual(self.root.winfo_children(),[unrelated]);self.assertIsNone(self.preview.avatar)
        self.assertFalse(self.preview.state.visible);unrelated.destroy()

    def test_close_destroys_owned_windows_but_preserves_parent(self):
        self.show();self.preview.close();self.preview.close()
        self.assertFalse(self.root.winfo_children());self.assertTrue(self.root.winfo_exists());self.assertTrue(self.preview.state.closed)

    def test_unknown_command_does_not_dispatch(self):
        self.show();before=self.preview.state.revision;self.preview.command.set('SEND_MESSAGE(secret)');self.preview.submit()
        self.assertEqual(before,self.preview.state.revision);self.assertFalse(self.calls);self.assertIn('Preview only',self.preview.status.get())

    def test_hide_during_drag_releases_local_ownership(self):
        self.show();p=self.preview;p.begin_drag(SimpleNamespace(x_root=10,y_root=10),p.palette,'palette');p.hide();p.end_drag()
        self.assertIsNone(p._drag);self.assertIsNone(p.state.dragging);self.assertFalse(p.state.visible)

    def test_transparency_fallback_remains_usable(self):
        self.show()
        with patch.object(self.preview.palette,'attributes',side_effect=tk.TclError('unsupported')):self.preview.change_opacity('.8')
        self.assertFalse(self.preview.alpha_supported);self.assertIn('unsupported',self.preview.status.get())
        self.preview.hide();self.assertFalse(self.preview.state.visible)

    def test_ghost_style_keeps_text_solid_and_panel_opacity_separate(self):
        self.show();p=self.preview;p.set_style('panel');p.change_opacity('.55')
        self.assertAlmostEqual(float(p.palette.attributes('-alpha')),.55,places=2)
        p.set_style('ghost')
        if p.ghost_supported:
            self.assertEqual(float(p.palette.attributes('-alpha')),1.0)
            self.assertEqual(p.palette.attributes('-transparentcolor'),'#010203')
        p.change_opacity('.7');p.set_style('panel')
        self.assertAlmostEqual(float(p.palette.attributes('-alpha')),.7,places=2)

    def test_skin_switch_reuses_windows_and_all_poses_render(self):
        self.show();p=self.preview;windows=(p.avatar,p.palette)
        for skin in ('basic','ed'):
            p.set_skin(skin)
            for pose in POSES:p.user_pose(pose);self.assertGreater(len(p.face.find_all()),3)
        self.assertEqual((p.avatar,p.palette),windows);self.assertFalse(self.calls);self.assertFalse(self.errors)
