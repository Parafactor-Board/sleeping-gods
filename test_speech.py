import base64
import io
import json
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import customtkinter as ctk

import speech
from narrator import Narrator
from scan_tools import Page
from story_book import spoken
from voice_settings import SAME_SPEAKER, SAME_VOICE, VoiceSettings


class SpeechTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.profiles = speech.Profiles(self.folder)
        # Never the real launcher store: it holds the player's own keys and server address.
        self.store = self.folder / "services.json"
        patcher = patch("key_store.STORE", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def services(self, **entries):
        """What the player entered in the launcher's Services window."""
        self.store.write_text(json.dumps(entries), encoding="utf-8")

    def test_profiles_remember_voice_but_never_keys(self):
        self.assertEqual(self.profiles.engine, "windows")
        self.profiles.save("piper", dict(voice="Anna", speed=.85))
        self.profiles.save("openai", dict(voice="nova", speed=2, consent=True, key="private", api_key="private"))
        self.assertNotIn("private", self.profiles.path.read_text(encoding="utf-8"))
        restored = speech.Profiles(self.folder)
        self.assertEqual(restored.engine, "openai")
        self.assertEqual(restored.get("openai")["speed"], 1.2)
        self.assertEqual(restored.get("piper")["voice"], "Anna")
        self.assertEqual(restored.get("piper")["speed"], .85)
        restored.save("openai", dict(consent=False))
        self.assertEqual(speech.Profiles(self.folder).engine, "windows")
        self.assertFalse(restored.get("openai")["consent"])

    def test_auto_read_is_opt_in_and_survives_voice_changes(self):
        self.assertFalse(self.profiles.auto_read)
        self.profiles.save_auto_read(True)
        restored = speech.Profiles(self.folder)
        self.assertTrue(restored.auto_read)
        restored.save("piper", dict(voice="Anna"))
        restored = speech.Profiles(self.folder)
        self.assertTrue(restored.auto_read)
        restored.save_auto_read(False)
        restored = speech.Profiles(self.folder)
        self.assertFalse(restored.auto_read)
        self.assertEqual(restored.engine, "piper")
        self.assertEqual(restored.get("piper")["voice"], "Anna")

    def test_auto_read_only_narrates_loaded_passages_once(self):
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.folder)
            reader.pack(fill="both", expand=True)
            reader.book.add(1, [Page(self.folder / "page.png")], [
                "# 1\nA parton.\n[könyv] Röviden.\nA. Indulj.\nElindultok.\n(Lapozz a 2-höz)\n"
                "# 2\nA kikötőben.\nTérj vissza a hajóra.\n# 3\n(Lapozz a 2-höz)"])
            with patch("speech.start") as start, patch("speech.close") as close:
                start.return_value.poll.return_value = None
                reader.open("1")
                reader.auto_read.toggle()
                start.assert_not_called()
                reader.open("1")
                start.assert_called_once_with("windows", reader.profiles.get("windows"), "A parton.\nA. Indulj.")
                stage = reader.open_stage()
                stage.render()
                self.assertFalse(reader.jump_to("99"))
                start.assert_called_once()
                stage.buttons[0].invoke()
                close.assert_called_once_with(start.return_value)
                self.assertEqual(start.call_args.args[2], "Elindultok.")
                stage.buttons[0].invoke()
                self.assertEqual(start.call_count, 3)
                self.assertEqual(start.call_args.args[2], reader.message)
                reader.change_mode(reader.MODES["brutal"])
                reader.board_ship()
                reader.jump_to("3")
                self.assertEqual(start.call_count, 3)
                reader.jump_to("2")
                self.assertEqual(start.call_count, 4)
                reader.auto_read.toggle()
                self.assertIsNone(reader.process)
                reader.open("1")
                self.assertEqual(start.call_count, 4)
                reader.play.invoke()
                self.assertEqual(start.call_count, 5)
                reader.home()
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_network_engines_require_explicit_consent(self):
        with patch("speech.request") as request, patch("key_store.load") as load, \
                patch("speech.subprocess.Popen") as start:
            for name in speech.ENGINES.keys() - speech.LOCAL:
                cfg = speech.profile(name, dict(consent="true"))
                with self.subTest(engine=name), self.assertRaises(speech.VoiceError):
                    speech.start(name, cfg, "Teszt")
                if name != "openai":
                    with self.assertRaises(speech.VoiceError):
                        speech.voices(name, cfg)
            request.assert_not_called()
            load.assert_not_called()
            start.assert_not_called()

    def test_keys_and_addresses_come_from_the_launcher(self):
        local = speech.profile("openai_compat", dict(consent=True, endpoint="http://127.0.0.1:8880"))
        with patch.dict("os.environ", OPENAI_API_KEY="dummy"):
            self.assertEqual(speech.api_key("openai_compat", speech.target("openai_compat", local)), "")
            self.assertEqual(speech.api_key("openai", {"consent": True}), "dummy")
            self.services(openai={"key": " shared "}, azure={"key": "az", "region": "northeurope"},
                          openai_compat={"url": "https://tts.example.com/v1/", "key": "own"})
            self.assertEqual(speech.api_key("openai", {"consent": True}), "shared")
        self.assertEqual(speech.target("azure", {})["region"], "northeurope")
        with self.assertRaises(speech.VoiceError):
            speech.api_key("google", {"consent": True})
        # The consent was for the local server: neither the text nor the key goes to the new one.
        self.assertFalse(speech.permitted("openai_compat", local))
        with patch("speech.subprocess.Popen") as start, patch("speech.request") as request:
            with self.assertRaises(speech.VoiceError):
                speech.start("openai_compat", dict(local, voice="af"), "Teszt")
            with self.assertRaises(speech.VoiceError):
                speech.voices("openai_compat", local)
            start.assert_not_called()
            request.assert_not_called()
        moved = dict(local, endpoint="https://tts.example.com/v1")
        self.assertTrue(speech.permitted("openai_compat", moved))
        self.assertEqual(speech.api_key("openai_compat", speech.target("openai_compat", moved)), "own")
        for url in ("http://user:secret@localhost", "https://example.invalid/?key=private", "file:///tmp",
                    "http://localhost:0", "http://localhost:99999", "http://local host"):
            self.services(xtts={"url": url})
            with self.subTest(url=url), self.assertRaises(speech.VoiceError):
                speech.address("xtts")
            self.assertFalse(speech.permitted("xtts", dict(consent=True, endpoint=url)))
        self.services(azure={"region": "west europe"})
        with self.assertRaises(speech.VoiceError):
            speech.region()

    def test_consent_from_an_older_version_stays_with_its_server(self):
        self.profiles.path.write_text(json.dumps({"engine": "xtts", "profiles": {"xtts": {
            "url": "http://10.0.0.5:8020/", "voice": "narrator", "consent": True}}}), encoding="utf-8")
        restored = speech.Profiles(self.folder)
        cfg = restored.get("xtts")
        self.assertEqual((restored.engine, cfg["endpoint"]), ("xtts", "http://10.0.0.5:8020"))
        self.assertNotIn("url", cfg)
        self.assertFalse(speech.permitted("xtts", cfg))
        self.services(xtts={"url": "http://10.0.0.5:8020"})
        self.assertTrue(speech.permitted("xtts", cfg))
        restored.save("xtts", cfg)
        self.assertNotIn('"url"', restored.path.read_text(encoding="utf-8"))
        self.assertEqual(speech.Profiles(self.folder).get("xtts"), cfg)
        self.assertEqual(speech.profile("xtts", dict(endpoint="http://10.0.0.5:8020"))["endpoint"], "")

    def test_manifest_shows_the_defaults_used_here(self):
        manifest = json.loads(Path(speech.__file__).with_name("plugin.json").read_text(encoding="utf-8"))
        declared = {s["id"]: {f["id"]: f.get("default", "") for f in s["fields"]} for s in manifest["services"]}
        self.assertEqual(declared.keys(), speech.ENGINES.keys() - speech.LOCAL)
        self.assertEqual({name: fields["url"] for name, fields in declared.items() if "url" in fields},
                         speech.ADDRESSES)
        self.assertEqual(declared["azure"]["region"], speech.REGION)
        self.assertTrue(all("key" in fields for fields in declared.values()))

    def test_only_complete_piper_pairs_are_listed(self):
        cfg = speech.profile("piper", dict(models_dir=self.folder))
        (self.folder / "missing.onnx").touch()
        with self.assertRaises(speech.VoiceError):
            speech.voices("piper", cfg)
        (self.folder / "hu-test.onnx").touch()
        (self.folder / "hu-test.onnx.json").touch()
        self.assertEqual(speech.voices("piper", cfg), ["hu-test"])

    def test_six_server_formats_without_network(self):
        pcm = b"\x01\x00" * 100
        audio = speech.wav(pcm)
        for engine in speech.ENGINES.keys() - speech.LOCAL:
            response = audio
            if engine == "elevenlabs":
                response = pcm
            if engine == "google":
                response = json.dumps({"audioContent": base64.b64encode(audio).decode()})
            cfg = speech.target(engine, speech.profile(engine, dict(
                voice="Anna · test-id", speed=1.1, consent=True, endpoint=speech.ADDRESSES.get(engine))))
            with self.subTest(engine=engine), patch("speech.request", return_value=response) as send:
                self.assertEqual(speech.synthesize(engine, cfg, "dummy", "A & B"), audio)
                path, body = send.call_args.args[-2:]
                if engine == "azure":
                    self.assertIn(b"A &amp; B", body)
                    self.assertIn(b'+10%', body)
                elif engine == "google":
                    self.assertEqual(body["audioConfig"]["speakingRate"], 1.1)
                    self.assertEqual(body["input"]["text"], "A & B")
                elif engine == "elevenlabs":
                    self.assertIn("/test-id?output_format=pcm_24000", path)
                    self.assertEqual(body["voice_settings"]["speed"], 1.1)
                elif engine == "xtts":
                    self.assertEqual((path, body["language"], body["text"]), ("/tts", "hu", "A & B"))
                else:
                    self.assertEqual((path, body["response_format"], body["input"]), ("/v1/audio/speech", "wav", "A & B"))

    def test_streamed_wave_lengths_are_repaired(self):
        data = bytearray(speech.wav(b"\x01\x00" * 100))
        data[4:8] = data[40:44] = b"\xff" * 4
        with wave.open(io.BytesIO(speech.playback_wav(bytes(data)))) as result:
            self.assertEqual(result.getnframes(), 100)
            self.assertEqual(result.getframerate(), 24000)

    def test_long_text_is_split_after_voice_assignment(self):
        cfg = speech.profile("xtts", dict(voice="Anna", dialogue_voice="Imre", reply_voice="Berta"))
        message = ("A távolban fény villan. " * 25).strip() + "\n– Indulás!\n– Hová?"
        chunks = list(speech.utterances("xtts", cfg, message))
        self.assertLessEqual(len(chunks[0][1]), 110)
        self.assertTrue(all(len(chunk) <= 200 for _, chunk in chunks))
        self.assertEqual(" ".join(chunk for _, chunk in chunks[:-2]), message.splitlines()[0])
        self.assertEqual(chunks[-2:], [("Imre", "Indulás!"), ("Berta", "Hová?")])

    def test_xtts_starts_before_eof_and_prepares_next_voice(self):
        cfg = speech.profile("xtts", dict(voice="Anna", dialogue_voice="Imre", consent=True))
        pcm = b"\x01\x00" * 2400
        device = MagicMock()
        output = device.RawOutputStream.return_value.__enter__.return_value
        sound = Mock(SND_MEMORY=4, SND_NODEFAULT=2)
        response = Mock(headers={"X-PCM-Format": "s16le-mono", "X-Sample-Rate": "8000"}, length=None)
        prepared = threading.Event()

        def blocks():
            yield pcm[:7]
            yield pcm[7:] + b"\x03"
            output.write.assert_called_once_with(pcm)
            self.assertTrue(prepared.wait(2))
            sound.PlaySound.assert_not_called()
            yield b"\x00"
            yield b""

        def render(engine, profile, key, message):
            self.assertEqual((engine, profile["voice"], message), ("xtts", "Imre", "Indulás!"))
            prepared.set()
            return speech.wav(pcm)

        response.read1.side_effect = blocks()
        with patch.dict("sys.modules", sounddevice=device, winsound=sound), \
                patch("speech.request", return_value=b'{"pcm_stream":true}'), \
                patch("speech.open_response") as stream, patch("speech.synthesize", side_effect=render):
            stream.return_value.__enter__.return_value = response
            speech.play("xtts", cfg, "", "A parton.\n– Indulás!")
            self.assertEqual(stream.call_args.args[3], "/tts/stream")
            self.assertEqual(stream.call_args.args[4]["voice"], "Anna")
            self.assertEqual(output.write.call_args.args[0], b"\x03\x00")
            sound.PlaySound.assert_called_once()

    def test_xtts_fallback_only_before_playback(self):
        cfg = speech.profile("xtts", dict(consent=True))
        sound = Mock(SND_MEMORY=4, SND_NODEFAULT=2)
        with patch.dict("sys.modules", sounddevice=MagicMock(), winsound=sound), \
                patch("speech.request", return_value=b'{}') as health, \
                patch("speech.open_response") as stream, patch("speech.synthesize", return_value=speech.wav(b"\0\0")) as wav:
            speech.play("xtts", cfg, "", "Indulás!")
            stream.assert_not_called()
            wav.assert_called_once()
            health.return_value = b'{"pcm_stream":true}'
            response = stream.return_value.__enter__.return_value
            response.headers = {"X-PCM-Format": "s16le-mono", "X-Sample-Rate": "8000"}
            response.read1.side_effect = [b"\0\0" * 2400, OSError("broken stream")]
            with self.assertRaises(OSError):
                speech.play("xtts", cfg, "", "Indulás!")
            wav.assert_called_once()

    def test_dialogue_handles_ocr_wraps_and_reporting_clauses(self):
        cfg = dict(voice="Anna", dialogue_voice="Imre")
        message = spoken("A part üres.\n- Hol a\nhajó? - kérdezi az őr. - Várjatok!\n"
                         "A köd felszáll.\n[könyv] Röviden.\nKÜZDELEM: 2\n- Titok!")
        self.assertEqual(speech.segments(message, cfg), [
            ("Anna", "A part üres."), ("Imre", "Hol a hajó?"), ("Anna", "kérdezi az őr."),
            ("Imre", "Várjatok!"), ("Anna", "A köd felszáll.")])
        self.assertEqual(speech.segments('A felirat: „Vigyázz!" A jel eltűnik.', cfg),
                         [("Anna", "A felirat:"), ("Imre", "Vigyázz!"), ("Anna", "A jel eltűnik.")])
        self.assertEqual(speech.segments("Kérdezi: — Merre?\nA. Balra.\nB. Jobbra.", cfg),
                         [("Anna", "Kérdezi:"), ("Imre", "Merre?"), ("Anna", "A. Balra. B. Jobbra.")])

    def test_one_voice_preserves_the_original_request(self):
        message = "Két-három nap - talán több.\n– Indulás!"
        for second in ("", "Anna"):
            self.assertEqual(speech.segments(message, dict(voice="Anna", dialogue_voice=second)),
                             [("Anna", message.replace("\n", " "))])
        self.assertEqual(speech.segments(message, dict(voice="Anna", dialogue_voice="Imre")),
                         [("Anna", "Két-három nap - talán több."), ("Imre", "Indulás!")])

    def test_alternating_speakers_keep_asides_and_wrapped_lines_together(self):
        cfg = dict(voice="Anna", dialogue_voice="Imre", reply_voice="Berta")
        message = ("A fedélzeten:\n– Ki van ott? – kérdi az őr. – Mutasd\nmagad!\n"
                   "- Én vagyok.\nA köd eloszlik.\n— Gyere fel!\nA. Indulás.\nB. Várakozás.")
        self.assertEqual(speech.segments(message, cfg), [
            ("Anna", "A fedélzeten:"), ("Imre", "Ki van ott?"), ("Anna", "kérdi az őr."),
            ("Imre", "Mutasd magad!"), ("Berta", "Én vagyok."), ("Anna", "A köd eloszlik."),
            ("Imre", "Gyere fel!"), ("Anna", "A. Indulás. B. Várakozás.")])
        self.assertEqual(speech.segments("– Új rész.", cfg), [("Imre", "Új rész.")])
        self.assertEqual(speech.segments("– Ki az?\n– kérdezi az őr.\n– Én.", cfg),
                         [("Imre", "Ki az?"), ("Anna", "kérdezi az őr."), ("Berta", "Én.")])
        self.assertEqual(speech.segments("– Egy.\n– Kettő.", dict(cfg, reply_voice="")), [("Imre", "Egy. Kettő.")])
        self.assertEqual(speech.segments("– Egy.\n– Kettő.", dict(cfg, dialogue_voice="")),
                         [("Anna", "Egy."), ("Berta", "Kettő.")])

    def test_piper_trio_preview_and_reload(self):
        names = ["hu_HU-anna-medium", "hu_HU-berta-medium", "hu_HU-imre-medium"]
        self.profiles.save("piper", dict(voice=names[0]))
        app = ctk.CTk()
        try:
            with patch("speech.voices", return_value=names), patch("speech.start") as start, patch("speech.close"):
                dialog = VoiceSettings(app, self.profiles)
                deadline = time.monotonic() + 3
                while dialog.job and time.monotonic() < deadline:
                    app.update()
                self.assertIsNone(dialog.job)
                self.assertEqual(dialog.reply.get(), SAME_SPEAKER)
                dialog.reply.set(names[2])
                dialog.trio.invoke()
                self.assertEqual(dialog.reply.get(), names[2])
                dialog.dialogue.set(SAME_VOICE)
                dialog.reply.set(SAME_SPEAKER)
                dialog.trio.invoke()
                cfg = dialog.settings()
                self.assertEqual([cfg["voice"], cfg["dialogue_voice"], cfg["reply_voice"]],
                                 [names[0], names[2], names[1]])
                dialog.preview()
                start.assert_called_once_with("piper", cfg, speech.REPLY_SAMPLE)
                self.assertEqual([v for v, _ in speech.segments(speech.REPLY_SAMPLE, cfg)],
                                 [names[0], names[2], names[1]])
                dialog.stop()
                dialog.save()
                self.assertEqual(speech.Profiles(self.folder).get("piper"), cfg)
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()

    def test_preview_routes_both_voices_without_changing_engine(self):
        cfg = speech.profile("piper", dict(voice="Anna", dialogue_voice="Imre"))
        with patch("speech.synthesize", return_value=speech.wav(b"\0\0" * 30)) as synth, \
                patch.dict("sys.modules", winsound=Mock(SND_MEMORY=4, SND_NODEFAULT=2)) as modules:
            speech.play("piper", cfg, "", speech.SAMPLE)
            self.assertEqual([(args[0], args[1]["voice"]) for args, _ in synth.call_args_list],
                             [("piper", "Anna"), ("piper", "Imre")])
            self.assertEqual(modules["winsound"].PlaySound.call_count, 2)
        with patch("story_ocr.speak") as speak:
            speech.start("windows", cfg, speech.SAMPLE)
            speak.assert_called_once_with(speech.segments(speech.SAMPLE, cfg), speed=1.0)

    def test_worker_uses_stdin_and_stops_without_stderr(self):
        with patch("speech.subprocess.Popen") as start:
            proc = start.return_value
            proc.poll.return_value = proc.stderr = None
            self.services(openai={"key": "dummy-key"}, xtts={"url": "http://10.0.0.5:8020", "key": "own-key"})
            speech.start("openai", dict(consent=True), "Story text")
            self.assertNotIn("dummy-key", str(start.call_args))
            self.assertNotIn("Story text", str(start.call_args))
            payload = json.loads(proc.stdin.write.call_args.args[0])
            self.assertEqual(payload[2:], ["dummy-key", "Story text"])
            speech.start("xtts", dict(consent=True, endpoint="http://10.0.0.5:8020"), "Story text")
            self.assertNotIn("own-key", str(start.call_args))
            self.assertNotIn("10.0.0.5", str(start.call_args))
            engine, cfg, key, _ = json.loads(proc.stdin.write.call_args.args[0])
            self.assertEqual((engine, cfg["url"], key), ("xtts", "http://10.0.0.5:8020", "own-key"))
            speech.close(proc)
            proc.terminate.assert_called_once()
            proc.wait.assert_called_once()

    def test_dialog_preview_save_and_both_read_modes(self):
        self.services(xtts={"url": "http://10.0.0.5:8020", "key": "test-key"})
        self.profiles.save("xtts", dict(consent=True, endpoint="http://10.0.0.5:8020"))
        app = ctk.CTk()
        try:
            reader = Narrator(app, self.folder)
            reader.pack()
            dialog = VoiceSettings(reader, reader.profiles)
            shown = dialog.remote.cget("text")
            self.assertIn("http://10.0.0.5:8020", shown)
            self.assertNotIn("test-key", shown)
            self.assertEqual(list(dialog.fields), [])
            self.assertTrue(dialog.consent.get())
            dialog.dialogue.set("old-voice")
            dialog.reply.set("old-reply")
            # The address changes in the launcher while this window is open.
            self.services(xtts={"url": "http://localhost:8020", "key": "test-key"})
            with patch("speech.subprocess.Popen") as start, patch("speech.request") as request:
                dialog.save()
                self.assertTrue(dialog.winfo_exists())
                self.assertEqual(speech.Profiles(self.folder).get("xtts")["endpoint"], "http://10.0.0.5:8020")
                self.assertIn("http://localhost:8020", dialog.remote.cget("text"))
                self.assertFalse(dialog.consent.get())
                dialog.preview()
                dialog.fetch()
                start.assert_not_called()
                request.assert_not_called()
            self.assertEqual(dialog.dialogue.get(), SAME_VOICE)
            self.assertEqual(dialog.reply.get(), SAME_SPEAKER)
            dialog.consent.set(True)
            dialog.voice.set("beszelo")
            dialog.dialogue.set("szereplo")
            dialog.speeds.set(.9)
            cfg = dialog.settings()
            self.assertEqual((cfg["dialogue_voice"], cfg["endpoint"]), ("szereplo", "http://localhost:8020"))
            with patch("speech.start", side_effect=lambda *args: Mock()) as start, patch("speech.close") as stop:
                dialog.preview()
                start.assert_called_once_with("xtts", cfg, speech.SAMPLE)
                dialog.preview()
                dialog.save()
                saved = speech.Profiles(self.folder)
                self.assertEqual((saved.engine, saved.get("xtts")), ("xtts", cfg))
                self.assertNotIn("test-key", saved.path.read_text(encoding="utf-8"))
                self.assertTrue(speech.permitted("xtts", cfg))
                self.services(xtts={"url": "http://10.0.0.9:8020"})
                self.assertFalse(speech.permitted("xtts", cfg))
                reader.show("Hosszú.\n[könyv] Rövid.", "Hosszú.")
                reader.read()
                start.assert_called_with("xtts", cfg, "Hosszú.")
                reader.read(brief=True)
                start.assert_called_with("xtts", cfg, "Rövid.")
                reader.home()
                self.assertEqual(stop.call_count, 3)
                self.assertIsNone(reader.process)
        finally:
            for job in app.tk.call("after", "info"):
                app.tk.call("after", "cancel", job)
            app.destroy()
