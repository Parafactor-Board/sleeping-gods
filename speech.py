"""Voice profiles and interruptible playback for the Hungarian story reader."""

import base64
import http.client
import io
import json
import re
import ssl
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape

import key_store
from library import ROOT, text

ENGINES = {
    "windows": "Windows",
    "piper": "Piper",
    "xtts": "XTTS",
    "openai_compat": text("OpenAI-kompatibilis szerver", "OpenAI-compatible server"),
    "openai": "OpenAI",
    "elevenlabs": "ElevenLabs",
    "azure": "Azure Speech",
    "google": "Google Cloud TTS",
}
LOCAL = {"windows", "piper"}
CUSTOM = {"xtts", "openai_compat"}
DEFAULTS = {
    "windows": {},
    "piper": {"models_dir": ""},
    "xtts": {"voice": "narrator"},
    "openai_compat": {"model": "kokoro"},
    "openai": {"model": "gpt-4o-mini-tts", "voice": "nova"},
    "elevenlabs": {"model": "eleven_multilingual_v2"},
    "azure": {"voice": "hu-HU-NoemiNeural"},
    "google": {"voice": "hu-HU-Standard-A"},
}
# Used while the launcher's store has no value; plugin.json shows the same defaults in the Services window.
ADDRESSES = {"xtts": "http://127.0.0.1:8020", "openai_compat": "http://127.0.0.1:8880"}
REGION = "westeurope"
OPENAI_VOICES = "alloy ash ballad coral echo fable nova onyx sage shimmer verse marin cedar".split()
SAMPLE = "A fedélzeten álltok. Az őrszem felkiált:\n– Szigetet látok a ködben!"
REPLY_SAMPLE = SAMPLE + "\n– Forduljunk a part felé!"


class VoiceError(ValueError):
    """A message safe to display without exposing server data or keys."""


def profile(engine, values):
    """Explicit allowlist: keys, addresses and regions belong to the launcher, not to the settings file."""
    defaults = {"voice": "", "dialogue_voice": "", "reply_voice": "", **DEFAULTS[engine]}
    cfg = {k: str(values.get(k, v)).strip() or v for k, v in defaults.items()}
    cfg["speed"] = round(max(.7, min(1.2, float(values.get("speed", 1)))), 2)
    if engine not in LOCAL:
        cfg["consent"] = values.get("consent") is True
    if engine in CUSTOM:
        # The server the consent was given for. Earlier versions kept the address here, as "url".
        endpoint = values.get("endpoint", values.get("url"))
        cfg["endpoint"] = endpoint.rstrip("/") if cfg["consent"] and isinstance(endpoint, str) else ""
    return cfg


class Profiles:
    def __init__(self, folder):
        self.path = Path(folder) / "speech.json"
        self.engine, self.options = "windows", {}
        self.auto_read = False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.options = {name: profile(name, cfg) for name, cfg in raw["profiles"].items()
                            if name in ENGINES and isinstance(cfg, dict)}
            if raw["engine"] in self.options:
                self.engine = raw["engine"]
            self.auto_read = raw.get("auto_read") is True
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            pass

    def get(self, engine):
        return profile(engine, self.options.get(engine, {}))

    def save(self, engine, values):
        options = {**self.options, engine: profile(engine, values)}
        if engine not in LOCAL and not options[engine]["consent"]:
            engine = "windows"
            options.setdefault(engine, self.get(engine))
        self._write(engine, options, self.auto_read)
        self.engine, self.options = engine, options

    def save_auto_read(self, enabled):
        self._write(self.engine, self.options, enabled)
        self.auto_read = enabled

    def _write(self, engine, options, auto_read):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8") as f:
            json.dump({"engine": engine, "profiles": options, "auto_read": auto_read}, f, ensure_ascii=False, indent=2)
        try:
            Path(f.name).replace(self.path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def address(engine):
    """Where a self-hosted engine listens. The key goes there too, so a hand-edited store gets the launcher's rules."""
    found = key_store.value(engine, "url", ADDRESSES[engine]).rstrip("/")
    try:
        url = urlsplit(found)
        valid = (url.scheme in ("http", "https") and url.hostname and url.username is None
                 and not url.query and not url.fragment and url.port != 0 and not any(c.isspace() for c in found))
    except ValueError:
        valid = False
    if not valid:
        raise VoiceError(text("Hibás a hangszerver címe. Javítsd {}.",
                              "Invalid speech server address. Correct it {}.").format(key_store.WHERE))
    return found


def region():
    found = key_store.value("azure", "region", REGION)
    if not re.fullmatch("[a-z0-9-]+", found):
        raise VoiceError(text("Hibás Azure-régió. Javítsd {}.",
                              "Invalid Azure region. Correct it {}.").format(key_store.WHERE))
    return found


def target(engine, cfg):
    """The profile with where it connects. Only for the request: the address and region are not this plugin's settings."""
    if engine in CUSTOM:
        return {**cfg, "url": address(engine)}
    return {**cfg, "region": region()} if engine == "azure" else cfg


def permitted(engine, cfg):
    """Consent is for one server, so a changed address has to be approved again."""
    if engine in LOCAL:
        return True
    if cfg.get("consent") is not True:
        return False
    try:
        return engine not in CUSTOM or cfg.get("endpoint") == address(engine)
    except ValueError:
        return False


def check_consent(engine, cfg):
    """cfg is target(): the text and the key only go to the server the consent names."""
    if engine in LOCAL:
        return
    if cfg.get("consent") is not True or engine in CUSTOM and cfg.get("endpoint") != cfg.get("url"):
        raise VoiceError(text("A szövegküldéshez engedély szükséges a Hangok ablakban.",
                              "Allow sending text in the Voices dialog first."))


def api_key(engine, cfg):
    if engine in LOCAL:
        return ""
    check_consent(engine, cfg)
    key = key_store.load(engine)
    if not key and engine not in CUSTOM:
        raise VoiceError(text("Hiányzó API-kulcs. Add meg {}.", "Missing API key. Enter it {}.").format(key_store.WHERE))
    return key


def piper_models(cfg):
    if cfg["models_dir"]:
        folders = [Path(cfg["models_dir"])]
    else:
        folders = [Path(__file__).parent / "voices", ROOT / "plugins" / "jime" / "voices"]
    models = {file.stem: file for folder in folders for file in sorted(folder.glob("*.onnx"))
              if file.with_suffix(".onnx.json").is_file()}
    if not models:
        raise VoiceError(text("Válassz .onnx és .onnx.json hangpárokat tartalmazó mappát.",
                              "Choose a folder containing .onnx and .onnx.json pairs."))
    return models


@contextmanager
def open_response(engine, cfg, key, path, payload=None, *, timeout=None):
    """Fixed cloud destinations. Never follow redirects or display a remote error body."""
    check_consent(engine, cfg)
    base = {"openai": "https://api.openai.com", "elevenlabs": "https://api.elevenlabs.io",
            "azure": f"https://{cfg.get('region')}.tts.speech.microsoft.com",
            "google": "https://texttospeech.googleapis.com"}.get(engine, cfg.get("url"))
    if engine == "openai_compat":
        base = base.removesuffix("/v1")
    url = urlsplit(base)
    headers = {}
    if engine == "azure":
        headers["Ocp-Apim-Subscription-Key"] = key
        headers["User-Agent"] = "ParaFactor"
    elif engine == "google":
        headers["X-Goog-Api-Key"] = key
    elif engine == "elevenlabs":
        headers["xi-api-key"] = key
    elif key:
        headers["Authorization"] = "Bearer " + key
    if isinstance(payload, dict):
        headers["Content-Type"] = "application/json"
        payload = json.dumps(payload).encode()
    elif engine == "azure" and payload:
        headers.update({"Content-Type": "application/ssml+xml",
                        "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm"})
    if timeout is None:
        timeout = 90 if payload else 12
    if url.scheme == "https":
        import truststore
        conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=timeout,
                                           context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    else:
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
    try:
        conn.request("POST" if payload else "GET", url.path + path, payload, headers)
        response = conn.getresponse()
        if response.status != 200:
            raise VoiceError(f"HTTP {response.status}")
        with response:
            yield response
    finally:
        conn.close()


def request(engine, cfg, key, path, payload=None, *, timeout=None):
    with open_response(engine, cfg, key, path, payload, timeout=timeout) as response:
        data = response.read(32 * 1024 * 1024 + 1)
        if not data or len(data) > 32 * 1024 * 1024:
            raise VoiceError(text("Üres vagy túl nagy válasz.", "Empty or oversized response."))
        return data


def voices(engine, cfg):
    if engine == "windows":
        from story_ocr import windows
        with windows("voices") as proc:
            try:
                output, _ = proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
        return json.loads(output.decode("utf-8-sig"))
    if engine == "piper":
        return list(piper_models(cfg))
    if engine == "openai":
        return OPENAI_VOICES
    cfg = target(engine, cfg)
    key = api_key(engine, cfg)
    path = {"xtts": "/health", "openai_compat": "/v1/audio/voices", "elevenlabs": "/v1/voices",
            "azure": "/cognitiveservices/voices/list", "google": "/v1/voices?languageCode=hu-HU"}[engine]
    data = json.loads(request(engine, cfg, key, path))
    items = data.get("voices", []) if isinstance(data, dict) else data
    if engine == "azure":
        return [v["ShortName"] for v in items if v["Locale"] == "hu-HU" or "Multilingual" in v["ShortName"]]
    if engine == "elevenlabs":
        return [f"{v['name']} · {v['voice_id']}" for v in items]
    return [v if isinstance(v, str) else v.get("id") or v["name"] for v in items]


def wav(pcm):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", ""))
        out.writeframes(pcm)
    return stream.getvalue()


@lru_cache(maxsize=3)
def piper_voice(path):
    # The playback worker lives for one passage; reuse each role's model across turns.
    from piper import PiperVoice
    return PiperVoice.load(path)


def xtts_payload(cfg, message):
    return {"text": message, "language": "hu", "voice": cfg["voice"],
            "temperature": .65, "speed": cfg["speed"]}


def synthesize(engine, cfg, key, message):
    check_consent(engine, cfg)
    voice, speed = cfg["voice"], cfg["speed"]
    if engine == "piper":
        from piper import SynthesisConfig
        models = piper_models(cfg)
        if not voice:
            voice = next((v for v in models if v.startswith("hu")), next(iter(models)))
        if voice not in models:
            raise VoiceError(text("Nem található a kiválasztott Piper-hang.", "Piper voice not found."))
        stream = io.BytesIO()
        model = piper_voice(models[voice])
        with wave.open(stream, "wb") as out:
            model.synthesize_wav(message, out, syn_config=SynthesisConfig(length_scale=1/speed))
        return stream.getvalue()
    if not voice:
        raise ValueError(text("Válassz hangot.", "Choose a voice."))
    if engine == "xtts":
        return request(engine, cfg, key, "/tts", xtts_payload(cfg, message))
    if engine in ("openai", "openai_compat"):
        return request(engine, cfg, key, "/v1/audio/speech",
                       {"model": cfg["model"], "input": message, "voice": voice, "speed": speed, "response_format": "wav"})
    if engine == "elevenlabs":
        voice_id = quote(voice.split(" · ")[-1], safe="")
        return wav(request(engine, cfg, key, f"/v1/text-to-speech/{voice_id}?output_format=pcm_24000",
                           {"text": message, "model_id": cfg["model"], "voice_settings": {"speed": speed}}))
    if engine == "azure":
        name = escape(voice, {'"': "&quot;"})
        xml = (f'<speak version="1.0" xml:lang="hu-HU"><voice name="{name}">'
               f'<prosody rate="{speed-1:+.0%}">{escape(message)}</prosody></voice></speak>')
        return request(engine, cfg, key, "/cognitiveservices/v1", xml.encode())
    if engine == "google":
        data = request(engine, cfg, key, "/v1/text:synthesize",
                       {"input": {"text": message}, "voice": {"languageCode": "hu-HU", "name": voice},
                        "audioConfig": {"audioEncoding": "LINEAR16", "speakingRate": speed}})
        return base64.b64decode(json.loads(data)["audioContent"], validate=True)
    raise ValueError(engine)


def segments(message, cfg):
    """Split only the already-visible passage. Keep consecutive turns in one request."""
    narrator = cfg["voice"]
    dialogue = cfg.get("dialogue_voice") or narrator
    reply = cfg.get("reply_voice") or dialogue
    if narrator == dialogue == reply:
        return [(narrator, " ".join(message.splitlines()))]
    result = []

    def add(voice, fragment):
        fragment = fragment.strip()
        if not fragment:
            return
        if result and (result[-1][0] == voice or not any(c.isalnum() for c in fragment)):
            previous, content = result[-1]
            space = "" if fragment[0] in ".,!?;:…" else " "
            result[-1] = previous, content + space + fragment
        else:
            result.append((voice, fragment))

    # A wrapped attribution ("– kérdezi ...") is part of the preceding turn.
    message = re.sub(r"(?<=[?!…])\n(?=[–—-]\s+[a-záéíóöőúüű])", " ", message)
    # OCR uses a hyphen for most printed dashes and wraps long lines mid-sentence.
    breaks = r"(?<=[.!?…:])\n+|\n+(?=[–—-]\s+[A-ZÁÉÍÓÖŐÚÜŰ]|[A-O]\.\s)|(?<=:)[ \t]+(?=[–—-]\s)"
    # Only a new dash-led turn changes speaker. Quoted text and intervening
    # narration do not consume a turn. Every new passage starts with speaker one.
    speaker, next_speaker = dialogue, reply
    for paragraph in re.split(breaks, message):
        line = " ".join(paragraph.split())
        if re.match(r"^[–—-] ", line):
            # A reporting clause between two dashes belongs to the narrator.
            for i, piece in enumerate(re.split(r" [–—-] ", line[2:])):
                add(narrator if i % 2 else speaker, piece)
            speaker, next_speaker = next_speaker, speaker
        else:
            end = 0
            for quote_pair in re.finditer(r'[„“"]([^„“”"]+)[”"]|«([^»]+)»', line):
                add(narrator, line[end:quote_pair.start()])
                add(dialogue, quote_pair[1] or quote_pair[2])
                end = quote_pair.end()
            add(narrator, line[end:])
    return result


def utterances(engine, cfg, message):
    """Start with a short phrase; split after casting so dialogue voices never restart."""
    limit = 110
    for voice, passage in segments(message, cfg):
        rest = passage.strip()
        while rest:
            end = len(rest)
            if end > limit:
                window = rest[:limit+1]
                # Don't cut numeric section IDs or leave an A./B. choice label on its own.
                stops = list(re.finditer(r"(?<!\b[A-O]\.)(?<=[.!?…])\s+", window))
                if not stops:
                    stops = list(re.finditer(r"(?<=[,;:])\s+", window))
                end = stops[-1].start() if stops else window.rfind(" ")
                if end < 1:
                    end = limit
            yield voice, rest[:end]
            rest = rest[end:].lstrip()
            limit = 200 if engine == "xtts" else 450


def start(engine, cfg, message):
    """The reader can stop an in-flight request or playback by closing this child."""
    cfg = profile(engine, cfg)
    if engine == "windows":
        from story_ocr import speak
        return speak(list(utterances(engine, cfg, message)), speed=cfg["speed"])
    cfg = target(engine, cfg)
    key = api_key(engine, cfg)
    if engine != "piper" and not cfg["voice"]:
        raise ValueError(text("Válassz hangot.", "Choose a voice."))
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve())], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        with proc.stdin:
            proc.stdin.write(json.dumps([engine, cfg, key, message]).encode("ascii"))
    except OSError:
        close(proc)
        raise
    return proc


def error(process, engine):
    if engine != "windows":
        detail = process.stdout.read(512).decode("utf-8", "replace").strip()
        if detail:
            return detail
    return text("Ellenőrizd a hangot és a hangkimenetet.", "Check the selected voice and audio output.")


def close(process):
    if process.poll() is None:
        process.terminate()
    process.wait()
    process.stdout.close()
    if process.stderr:
        process.stderr.close()


def playback_wav(data):
    """Streaming TTS can leave unknown lengths in the RIFF and data headers."""
    with wave.open(io.BytesIO(data)) as source:
        pcm = source.readframes(source.getnframes())
        params = source.getparams()
    if not pcm:
        raise VoiceError(text("Üres hangfelvétel.", "Empty audio."))
    result = io.BytesIO()
    with wave.open(result, "wb") as output:
        output.setparams(params._replace(nframes=0))
        output.writeframes(pcm)
    return result.getvalue()


def pcm_blocks(response, rate):
    """Buffer 300 ms at startup and keep split int16 samples across HTTP reads."""
    minimum = int(rate * .30) * 2
    pending = bytearray()
    total = 0
    while block := response.read1(8192):
        total += len(block)
        if total > 32 * 1024 * 1024:
            raise VoiceError(text("Túl nagy hangfolyam.", "Audio stream too large."))
        pending.extend(block)
        if len(pending) >= minimum:
            count = len(pending) & ~1
            yield bytes(pending[:count])
            del pending[:count]
            minimum = 2
    if not total or len(pending) % 2 or response.length:
        raise VoiceError(text("Hiányos hangfolyam.", "Incomplete audio stream."))
    if pending:
        yield bytes(pending)


def stream_xtts(cfg, key, message, on_start):
    """Use the same PCM endpoint as the JiME narrator, falling back only before playback."""
    started = False
    try:
        health = json.loads(request("xtts", cfg, key, "/health", timeout=3))
        if health.get("pcm_stream") is not True:
            return False
        import sounddevice as sd
        with open_response("xtts", cfg, key, "/tts/stream", xtts_payload(cfg, message), timeout=15) as response:
            rate = int(response.headers.get("X-Sample-Rate", 0))
            if response.headers.get("X-PCM-Format") != "s16le-mono" or not 8000 <= rate <= 48000:
                return False
            blocks = pcm_blocks(response, rate)
            first = next(blocks)
            with sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16", latency="low") as output:
                output.write(first)
                started = True
                on_start()
                for block in blocks:
                    output.write(block)
        return True
    except Exception:
        if started:
            raise  # A failed stream must never cause a sentence to be spoken twice.
        return False


def play(engine, cfg, key, message):
    import winsound

    parts = list(utterances(engine, cfg, message))

    def render(voice, chunk):
        return playback_wav(synthesize(engine, dict(cfg, voice=voice), key, chunk))

    # At most one request ahead: retain voice order and avoid generating the whole page on skip.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = None

        def prepare(index):
            nonlocal pending
            pending = pool.submit(render, *parts[index]) if index < len(parts) else None

        for i, (voice, chunk) in enumerate(parts):
            if i == 0 and engine == "xtts" and stream_xtts(dict(cfg, voice=voice), key, chunk, lambda: prepare(1)):
                continue
            audio = pending.result() if pending is not None else render(voice, chunk)
            prepare(i + 1)
            winsound.PlaySound(audio, winsound.SND_MEMORY | winsound.SND_NODEFAULT)


if __name__ == "__main__":
    try:
        play(*json.load(sys.stdin.buffer))
    except Exception as exc:
        # Never write provider responses, credentials or the story to the console.
        detail = str(exc) if isinstance(exc, VoiceError) else ""
        hint = text("Ellenőrizd a hangmotor beállításait és a kapcsolatot.",
                    "Check the speech engine settings and connection.")
        sys.stdout.buffer.write(f"{detail} {hint}".strip().encode("utf-8"))
        sys.exit(1)
