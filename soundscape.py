"""Local soundscapes. Generate the score and environmental sounds one stereo block at a time."""

import math
import re
import threading
from dataclasses import dataclass

import numpy as np


# Tempo, four voicings (MIDI pitches), and an eight-beat pattern of chord tones.
SCORES = {
    "sea": (68, ((38, 45, 53, 64), (34, 41, 50, 57), (41, 48, 57, 64), (36, 43, 52, 62)),
            (1, 2, 3, None, 2, None, 1, 2)),
    "forest": (81, ((43, 50, 58, 65), (41, 48, 57, 64), (34, 41, 50, 60), (36, 43, 53, 62)),
               (2, None, 3, 1, None, 2, 3, None)),
    "storm": (88, ((38, 45, 53, 60), (39, 46, 55, 62), (34, 41, 50, 57), (33, 40, 52, 58)),
              (0, 1, None, 1, 2, 1, None, 1)),
    "mystery": (54, ((38, 45, 52, 65), (34, 41, 52, 62), (31, 38, 53, 58), (33, 40, 50, 60)),
                (3, None, None, 2, None, 3, 1, None)),
    "battle": (116, ((38, 45, 50, 53), (38, 45, 50, 57), (34, 41, 50, 53), (33, 40, 49, 52)),
               (0, 1, 2, 1, 0, 2, 3, 1)),
}
TAU = math.tau
BLOCK = 2048


def story_mood(passage):
    """Use only the revealed passage, never recaps, unchosen branches or failure instructions."""
    body = "\n".join(line for line in passage.splitlines() if not line.startswith("[könyv]"))
    body = re.split(r"(?im)^kudarc\s*:", body, maxsplit=1)[0].casefold()
    for name, pattern in (
        ("battle", r"küzdelem|küzdj|harc\b|harcba|harcol|csata\b|csatá|megtámad|rátok támad|fegyvert ránt|összecsap"),
        ("storm", r"vihar|zivatar|mennydörg|villáml|felhőszakadás|orkán|zuhog"),
        ("mystery", r"rejtély|kísért|szellem|misztik|sötétség|barlang|szentély|templom|romok|ősi átok"),
        ("forest", r"erdő|dzsungel|liget|bozót|fák között|lombkoron|tisztás"),
        ("sea", r"tenger|óceán|fedélzet|hullám|vitorlá|kikötő|nyílt víz"),
    ):
        if re.search(r"\b(?:" + pattern + ")", body):
            return name
    return None


def map_mood(scene, point=None):
    """Map coordinates are relative to the original, unrotated spread."""
    if scene is None:
        return "sea"
    if point is None:
        return "storm" if scene.storms else "sea"
    x, y = (f * size for f, size in zip(point, scene.grid))

    def near(bounds, margin):
        a, b, w, h = bounds
        return a-margin <= x <= a+w+margin and b-margin <= y <= b+h+margin

    for region in scene.weather:
        if near(region["bounds"], 44):
            return "storm" if region["kind"] == "storm" else "mystery"
    if any(near(box, 18) for box in scene.forests):
        return "forest"
    return "sea"


@dataclass(frozen=True)
class Mix:
    scene: str = "sea"
    music: float = .35
    nature: float = .55
    quiet: bool = False


def _note(pitch):
    return 440 * 2 ** ((pitch - 69) / 12)


def _music(scene, t):
    tempo, chords, pattern = SCORES[scene]
    beat = 60 / tempo
    # Adjacent bowed chords overlap for a bar, with a slight detuning between channels.
    stereo = np.zeros((len(t), 2))
    bar = beat * 4
    for i in range(int(t[0] / bar)-1, int(t[-1] / bar)+1):
        age = t - i * bar
        envelope = np.sin(np.pi * np.clip(age / (2*bar), 0, 1)) ** 2
        for j, pitch in enumerate(chords[i % 4]):
            phase = TAU * _note(pitch) * age
            level = (.052 if j == 0 else .033) * envelope
            if scene == "forest":
                level *= .18 if j == 0 else .42
            stereo[:, 0] += level * np.sin(phase)
            stereo[:, 1] += level * np.sin(phase * (1.001 if j % 2 else .999))

    # Soft plucked notes, with a sparser echo on alternate phrases.
    for i in range(int(t[0] / beat)-3, int(t[-1] / beat)+1):
        tone = pattern[i % 8]
        if tone is None:
            continue
        pitch = chords[(i // 4) % 4][tone] + (12 if scene != "battle" else 0)
        if i % 32 in (18, 23, 29):
            pitch += 12
        age = np.clip(t - i * beat, 0, 4*beat)
        phase = TAU * _note(pitch) * age
        env = (1 - np.exp(-age * 110)) * np.exp(-age * 2.7) * (1 - age / (4*beat))
        if scene == "forest":
            # Short, hollow wooden notes leave room for the birds.
            pluck = env * (.094*np.sin(phase) + .032*np.exp(-age*19)*np.sin(phase*3.94))
        else:
            pluck = env * (.082*np.sin(phase) + .024*np.sin(phase*2.002) + .011*np.sin(phase*3))
        stereo[:, i % 2] += pluck
        stereo[:, 1 - i % 2] += .68 * pluck
    if scene in ("battle", "storm"):
        age = t % (beat if scene == "battle" else 2*beat)
        drum = np.sin(TAU * (61*age + 2*(1-np.exp(-age*32)))) * np.exp(-age*11)
        stereo += (.20 if scene == "battle" else .09) * drum[:, None]
    return stereo


def _forest(t, mid, high):
    """Dry rustles and answering birds, without the low surf layer used at sea."""
    # Each side of the canopy stirs independently, in short irregular flurries.
    leaves = np.empty_like(mid)
    for side in (0, 1):
        a = t + side*7.13
        gust = np.maximum(0, .52*np.sin(a*2.3) + .32*np.sin(a*4.1) + .25*np.sin(a*.83))
        flutter = (.68 + .19*np.sin(a*36) + .13*np.sin(a*71))
        leaves[:, side] = (.008*mid[:, side] + .006*high[:, side]) * (.45 + 2.1*gust*flutter)

    # Each bird has a different phrase. Sweep the pitch within each syllable and
    # vary the tuning between repetitions, keeping the phase continuous across blocks.
    for period, offset, pan, gain, notes in (
        (7.9, .55, .27, .044, ((0, .16, 1560, 2260), (.21, .11, 2180, 1740), (.42, .24, 1880, 1420))),
        (9.7, 2.65, .78, .032, ((0, .10, 2620, 3210), (.16, .09, 2820, 3340), (.34, .14, 3060, 2380))),
        (6.3, 5.1, .55, .021, ((0, .23, 1220, 1590), (.32, .19, 1680, 1150))),
    ):
        for delay, duration, start, end in notes:
            cycle = math.floor((t[-1]-offset-delay)/period)
            onset = cycle*period + offset + delay
            if onset + duration <= t[0]:
                continue
            u = np.clip((t-onset)/duration, 0, 1)
            tuning = 1 + .055*math.sin(cycle*2.13 + offset)
            phase = TAU*duration*tuning*(start*u + .5*(end-start)*u*u)
            phase += 1.4*np.sin(TAU*4*u) + .35*np.sin(TAU*13*u)
            song = gain*np.sin(np.pi*u)**1.6 * (np.sin(phase) + .10*np.sin(2*phase))
            leaves[:, 0] += song * math.sqrt(1-pan)
            leaves[:, 1] += song * math.sqrt(pan)

    # A short, accelerating woodpecker roll in the distance.
    age = (t + 12.5) % 19.3
    if age.min() < .65:
        beat = age*11 + age*age*3
        tap = (beat % 1) / (11 + 6*age)
        knock = (.034 * (beat < 8) * (1-beat/8) * np.exp(-tap*170)
                 * (np.sin(TAU*830*tap) + .5*np.sin(TAU*1280*tap)))
        leaves += knock[:, None] * np.array([.5, 1.])
    return leaves


def _nature(scene, t, low, mid, high):
    if scene == "forest":
        return _forest(t, mid, high)
    swell = (.5 + .5*np.sin(t*.89 + .9*np.sin(t*.42))) ** 2
    wind = .55 + .22*np.sin(t*.51) + .17*np.sin(t*1.51)
    bed = low * (.043 + .03*wind[:, None])
    if scene == "storm":
        age = (t + 16) % 21
        thunder = (1-np.exp(-age*20))*np.exp(-age*.83) * (1+.4*np.sin(age*11))
        bed += mid*.052 + high*.026 + low*(.055*wind + .19*thunder)[:, None]
        bed += (.082*thunder*np.sin(TAU*(48*age+1.8*np.sin(age*3))))[:, None]
    elif scene == "sea":
        bed += mid*(.016 + .047*swell[:, None]) + high*(.003 + .015*swell[:, None])
        # A distant gull and the flexing timbers of the hull.
        call = np.clip((t+14) % 19, 0, 1)
        bed[:, 1] += .022*np.sin(np.pi*call)**2 * np.sin(TAU*(890*call + 48*np.sin(3*call)))
        creak = np.clip((t+6) % 13.1, 0, 1)
        bed[:, 0] += .024*np.sin(np.pi*creak)**2 * np.sin(TAU*(196*creak + 5*np.sin(8*creak)))
    elif scene == "mystery":
        age = (t+4) % 7.3
        drip = (1-np.exp(-age*80))*np.exp(-age*7) * np.sin(TAU*(485*age-2*np.exp(-age*60)))
        bed += .04*drip[:, None] + mid*.008
    else:
        bed += (mid*.048 + high*.007)*wind[:, None]
    return bed


class Mixer:
    """State belongs to the audio thread; the UI supplies immutable mix snapshots."""

    def __init__(self, rate, seed=None):
        self.rate = rate
        self.frame = 0
        self.samples = np.arange(BLOCK)
        self.rng = np.random.default_rng(seed)
        self.ends = {}
        self.weights = {}
        self.levels = np.zeros(2)

    def noise(self, step):
        """Smooth random knots including the final sample of the previous block."""
        values = self.rng.normal(size=(BLOCK // step+1, 2))
        values[0] = self.ends.get(step, 0)
        self.ends[step] = values[-1]
        knots = np.arange(0, BLOCK+1, step)
        return np.column_stack([np.interp(self.samples, knots, channel) for channel in values.T])

    def render(self, mix):
        t = (self.samples + self.frame) / self.rate
        self.frame += BLOCK
        low = self.noise(256) + .45*self.noise(128)
        mid = self.noise(32) + .5*self.noise(8)
        high = self.noise(2)
        music = np.zeros((BLOCK, 2))
        nature = np.zeros_like(music)
        if not self.weights:
            self.weights[mix.scene] = 1.
        self.weights.setdefault(mix.scene, 0.)
        fade = np.exp(-(self.samples+1) / (.55*self.rate))[:, None]
        for scene, previous in list(self.weights.items()):
            target = float(scene == mix.scene)
            weight = target + (previous-target)*fade
            self.weights[scene] = weight[-1, 0]
            if not target and self.weights[scene] < .001:
                del self.weights[scene]
                continue
            music += _music(scene, t) * weight
            nature += _nature(scene, t, low, mid, high) * weight
        target = np.array([mix.music, mix.nature]) * (.24 if mix.quiet else 1.)
        # Duck quickly when speech starts; release gently when it finishes.
        tau = np.where(target < self.levels, .055, .42)
        levels = target + (self.levels-target)*np.exp(-(self.samples[:, None]+1)/(self.rate*tau))
        self.levels = levels[-1]
        out = music * levels[:, :1] + nature * levels[:, 1:]
        return np.tanh(out).astype(np.float32)


class Player:
    """One output stream per session. No sound device is opened until the user presses Play."""

    def __init__(self, mix):
        self.mix = mix
        self.error = None
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        try:
            import sounddevice as sd
            device = sd.query_devices(kind="output")
            rate = int(device["default_samplerate"])
            channels = min(2, device["max_output_channels"])
            mixer = Mixer(rate)
            with sd.OutputStream(channels=channels, samplerate=rate, dtype="float32",
                                 blocksize=BLOCK, latency=.10) as stream:
                while True:
                    last = self.stopping.is_set()
                    block = mixer.render(self.mix)
                    if last:
                        block *= np.linspace(1, 0, BLOCK)[:, None]
                    stream.write(block if channels == 2 else block.mean(axis=1, keepdims=True))
                    if last:
                        break
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
