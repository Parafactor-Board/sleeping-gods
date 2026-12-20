"""Table reminders derived only from the currently revealed Hungarian passage."""

import re
import unicodedata
from dataclasses import dataclass

from library import text
from story_icons import SUMMARY


def keyword_id(value):
    """Ignore case and OCR line wrapping but preserve accents and whole words."""
    return unicodedata.normalize("NFC", " ".join(value.split())).casefold()


@dataclass(frozen=True)
class Requirement:
    kind: str
    value: str
    excluded: bool = False

    def hint(self, keywords):
        if self.kind == "card":
            return text("Kalandkártya: {} · Ellenőrizzétek a lapot.",
                        "Adventure card: {} · Check the physical card.").format(self.value)
        label = (text("Kizáró kulcsszó", "Excluded keyword") if self.excluded
                 else text("Kulcsszó", "Keyword"))
        if keywords is None:
            status = text("Ellenőrizzétek a kártyákat.", "Check your cards.")
        elif any(keyword_id(word) == keyword_id(self.value) for word in keywords):
            status = text("Szerepel a Hajónaplóban.", "Listed in the ship's log.")
        else:
            status = text("Nincs bejegyezve. Ellenőrizzétek a kártyákat.",
                          "Not logged. Check your cards.")
        return f"{label}: {self.value}  ·  {status}"


# Only accept an explicit rule at the start. Never search across a choice or recap.
_WORD = r"[A-ZÁÉÍÓÖŐÚÜŰ]+(?:[- ](?!(?:ÉS|VAGY)\b)[A-ZÁÉÍÓÖŐÚÜŰ]+){0,3}"
_CHECK = re.compile(
    rf"(?i:(?:(nem elérhető),? )?(?:amennyiben|ha) (nem )?rendelkezel az? )"
    rf"({_WORD}) (?i:kulcsszóval)(?=[,.;:]|$)")
_NEEDED = re.compile(rf"(?i:ehhez az? )({_WORD}) (?i:kulcsszó szükséges)(?=[,.;:]|$)")
_CARD = re.compile(
    r"(?:amennyiben rendelkezel|ha rendelkezel|ehhez sz(?:ü|ii)kséged (?:lesz|van)) "
    r"az? ([1-9]\d{0,3})\s*[-–]\s*(?:as|es|os|ös) kalandkártyá(?:val|ra)\b", re.I)


def requirement(body):
    rule = " ".join(unicodedata.normalize("NFC", body[:300]).split())
    match = _CHECK.match(rule)
    if match and not (match[1] and match[2]):
        return Requirement("keyword", match[3], bool(match[1] or match[2]))
    match = _NEEDED.match(rule)
    if match:
        return Requirement("keyword", match[1])
    match = _CARD.match(rule)
    if match:
        return Requirement("card", match[1])


# Highlight source text verbatim. In particular, do not turn an OCR "I" into a quantity.
_CUES = re.compile(
    r"(?P<trial>^(?:KÜZDELEM\s*:[^\n]*|[A-ZÁÉÍÓÖŐÚÜŰ]{3,}\s+[0-9]+\b))"
    r"|(?P<cost>(?i:\bKudarc\s*:|\bFizess(?: ki)? [0-9]+ \w+|[-−–][0-9]+ (?:életerő|élet)\b"
    r"|\b[0-9]+ (?:hajósérülést|alacsony morál|elgyengült állapotjelölőt)\b))"
    r"|(?P<quest>(?i:\b(?:fejezd be|megszerezted|elveszíted) az? "
    r"[0-9]+-(?:as|es|os|ös)(?: és az? [0-9]+-(?:as|es|os|ös))? küldetést\b))"
    r"|(?P<reward>(?i:(?<![-−–])\b[0-9]+ (?:érmét|építőanyagot|ereklyét|húst|TP-t)\b"
    r"|\b[0-9]+-(?:as|es|os|ös) kalandkártyát\b))"
    r"|(?P<keyword>\b[A-ZÁÉÍÓÖŐÚÜŰ-]+ (?i:kulcsszó(?:val)?)\b)"
)


def highlights(line):
    if line.startswith(SUMMARY):
        return
    for match in _CUES.finditer(line):
        kind = match.lastgroup
        if kind == "reward" and re.search(r"(?i)(?:kudarc:|elveszíted|vesztesz|fizess)\s*(?:az?\s*)?$",
                                          line[:match.start()]):
            kind = "cost"
        yield kind, match.start(), match.end()
