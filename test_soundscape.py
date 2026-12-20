import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from atlas import Atlas
from scan_tools import Page
from sound_panel import MODES, preferences
from soundscape import BLOCK, SCORES, Mix, Mixer, Player, _nature, map_mood, story_mood


class SoundTests(unittest.TestCase):
    def test_story_cues_do_not_reveal_unread_outcomes(self):
        self.assertEqual(story_mood("A sűrű erdőben jársz.\nKudarc: KÜZDELEM: 5"), "forest")
        self.assertIsNone(story_mood("Körülnézel.\n[könyv] Vihar tör ki."))
        self.assertEqual(story_mood("KÜZDELEM: 46"), "battle")
        self.assertEqual(story_mood("A tengeren vihar közeleg."), "storm")
        self.assertEqual(story_mood("Belépsz az ősi szentélybe."), "mystery")
        self.assertEqual(story_mood("A fedélzeten."), "sea")

    def test_map_prefers_local_conditions(self):
        scene = SimpleNamespace(grid=(1000, 500), forests=[[780, 240, 32, 32]], storms=[True],
                                weather=[dict(kind="storm", bounds=[50, 60, 120, 60]),
                                         dict(kind="mist", bounds=[450, 330, 80, 50])])
        self.assertEqual(map_mood(scene), "storm")
        self.assertEqual(map_mood(scene, (.8, .5)), "forest")
        self.assertEqual(map_mood(scene, (.15, .24)), "storm")
        self.assertEqual(map_mood(scene, (.5, .7)), "mystery")
        self.assertEqual(map_mood(scene, (.3, .9)), "sea")
        self.assertEqual(map_mood(None), "sea")

    def test_both_layers_generate_audio_and_mute_independently(self):
        for scene in SCORES:
            with self.subTest(scene=scene):
                for music, nature in ((1, 0), (0, 1), (0, 0)):
                    mixer = Mixer(44100, seed=7)
                    block = mixer.render(Mix(scene, music, nature))
                    self.assertEqual(block.shape, (BLOCK, 2))
                    self.assertEqual(block.dtype, np.float32)
                    self.assertTrue(block.flags.c_contiguous)
                    self.assertTrue(np.isfinite(block).all())
                    self.assertLess(np.abs(block).max(), 1)
                    self.assertEqual(bool(block.any()), bool(music or nature))

    def test_scene_transition_and_speech_ducking(self):
        mixer = Mixer(44100, seed=2)
        for _ in range(50):
            mixer.render(Mix())
        initial = mixer.levels.copy()
        mixer.render(Mix("storm", quiet=True))
        self.assertGreater(mixer.weights["sea"], mixer.weights["storm"])
        for _ in range(12):
            mixer.render(Mix("storm", quiet=True))
        np.testing.assert_allclose(mixer.levels, initial * .24, atol=.001)
        for _ in range(85):
            mixer.render(Mix("storm"))
        self.assertEqual(set(mixer.weights), {"storm"})
        np.testing.assert_allclose(mixer.levels, initial, atol=.005)

    def test_forest_has_no_surf_and_birds_answer_across_channels(self):
        silence = np.zeros((BLOCK, 2))
        low = np.ones_like(silence)
        t = np.arange(BLOCK) / 44100
        self.assertFalse(_nature("forest", t, low, silence, silence).any())
        self.assertTrue(_nature("sea", t, low, silence, silence).any())
        for when, side in ((.61, 0), (2.68, 1), (5.18, 1)):
            call = _nature("forest", t + when, silence, silence, silence)
            peaks = np.abs(call).max(axis=0)
            self.assertGreater(peaks[side], .01)
            self.assertGreater(peaks[side], peaks[1-side])

    def test_device_failure_and_mono_fadeout(self):
        player = Player(Mix())
        with patch("sounddevice.query_devices", side_effect=OSError("offline")):
            player.run()
        self.assertEqual(player.error, "offline")
        player = Player(Mix())
        with patch("sounddevice.query_devices", return_value=dict(default_samplerate=48000, max_output_channels=1)), \
                patch("sounddevice.OutputStream") as output:
            stream = output.return_value.__enter__.return_value
            stream.write.side_effect = lambda block: player.stopping.set()
            player.run()
            self.assertIsNone(player.error)
            self.assertEqual(stream.write.call_count, 2)
            block = stream.write.call_args.args[0]
            self.assertEqual(block.shape, (BLOCK, 1))
            self.assertEqual(block[-1, 0], 0.)
            output.return_value.__exit__.assert_called_once()

    def test_companion_follows_visible_story_and_keeps_manual_override(self):
        with tempfile.TemporaryDirectory() as temp, patch("sound_panel.Player") as player:
            settings = Path(temp) / "settings.json"
            app = Atlas(settings)
            try:
                sound, reader = app.sound, app.narrator
                app.hide_map()
                app.tabs.set(app.sound_tab)
                app.update()
                player.assert_not_called()
                reader.book.add(1, [Page(Path(temp) / "test.png")],
                                ["# 1\nA fedélzeten.\nA. Lépj az erdőbe!\nTovább.\nB. Küzdj!\nKÜZDELEM: 4"])
                reader.open("1")
                self.assertEqual(sound.mix.scene, "sea")
                reader.options[0][1]()
                self.assertEqual(sound.mix.scene, "forest")
                sound.play.invoke()
                sound.select(MODES["mystery"])
                reader.board_ship()
                self.assertEqual(player.return_value.mix.scene, "mystery")
                sound.select(MODES["auto"])
                self.assertEqual(sound.mix.scene, "sea")
                reader.undo()
                with patch("speech.start"), patch("speech.close"):
                    reader.read()
                    self.assertTrue(player.return_value.mix.quiet)
                    reader.stop()
                    self.assertFalse(player.return_value.mix.quiet)
                sound.change_level("nature", 17)
                sound.change_level("music", 52)
                sound.duck.toggle()
                sound.select(MODES["storm"])
                self.assertEqual(preferences(settings), dict(mode="storm", music=52, nature=17, duck=False))
                self.assertIn("pages", json.loads(settings.read_text(encoding="utf-8")))
                sound.play.invoke()
                player.return_value.stopping.set.assert_called_once()
            finally:
                for job in app.tk.call("after", "info"):
                    app.tk.call("after", "cancel", job)
                app.destroy()

    def test_malformed_preferences_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            path.write_text('{"soundscape":{"mode":[],"music":120,"nature":-3,"duck":0}}', encoding="utf-8")
            self.assertEqual(preferences(path), dict(mode="auto", music=35, nature=55, duck=True))
