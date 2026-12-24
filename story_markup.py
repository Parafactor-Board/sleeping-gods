"""Map the narrator's choices and routes back to exact positions in the editable scan."""

import re
from dataclasses import dataclass

from library import text
from story_book import (CHOICE_LETTERS, FAILURE, HEADER, LINK, NUMBER, RETURN, SUCCESS, TRIAL, branch_ranges,
                        failure_modes, routes, shared_penalty)
from story_icons import SUMMARY
from story_ocr import incomplete_links


@dataclass(frozen=True)
class Block:
    section: str
    letter: str
    first: int
    detail: int
    end: int
    line: int

    @property
    def label(self):
        name = text("{}. rész", "Section {}").format(self.section) if self.section else text("Folytatás", "Continued")
        if self.letter:
            name += " / " + self.letter
        return name + text("  ·  {}. sor", "  ·  Line {}").format(self.line)


@dataclass(frozen=True)
class Target:
    kind: str
    label: str
    first: int
    end: int


def blocks(body):
    """Include the introductions and stand-alone tests, not just A/B choices."""
    starts = {0: ("", "", 0)}
    for match in re.finditer(r"(?m)^#.*$", body):
        heading = HEADER.fullmatch(match[0].strip())
        starts[match.start()] = (heading[1] if heading else "?", "", match.end())
    for key, letter, first, detail, _, _ in branch_ranges(body):
        starts[first] = (key, letter, detail)
    order = sorted(starts)
    for first, stop in zip(order, order[1:] + [len(body)]):
        section, letter, detail = starts[first]
        end = first + len(body[first:stop].rstrip())
        yield Block(section, letter, first, detail, end, 1 + body.count("\n", 0, first))


def inspect_block(body, block):
    """Return semantic colour spans and clickable targets in source order."""
    offset = block.detail
    detail = body[offset:block.end]
    spans, targets = [], []
    if block.letter:
        spans.append(("branch_" + block.letter, block.first, block.end))
        spans.append(("option", block.first, block.detail))
    failure = re.search(r"(?im)^Kudarc\s*:", detail)
    modes = failure_modes(detail)
    clauses = []
    if failure:
        rest = detail[failure.end():]
        boundary = re.search(r"(?m)^\[könyv\]|(?i:\(\s*lapozz\b)", rest)
        end = failure.end() + boundary.start() if boundary else len(detail)
        penalty = shared_penalty(detail[failure.start():end].rstrip())
        if penalty:
            end = failure.start() + len(penalty[0])
        spans.append(("failure", offset+failure.start(), offset+end))
        if modes:
            for kind, rule in (("normal", modes.normal_rule), ("brutal", modes.brutal_rule)):
                start = detail.index(rule, failure.end())
                clauses.append((kind, start, start+len(rule)))
                spans.append((kind, offset+start, offset+start+len(rule)))
    outcomes = routes(detail)
    for link in LINK.finditer(detail):
        key = link[1].upper()
        kind = "link"
        if modes:
            kind = next((kind for kind, a, b in clauses if a <= link.start() < b), "link")
            if kind == "link" and modes.success == key and link.start() >= end:
                kind = "success"
        elif (SUCCESS, key) in outcomes and (FAILURE, key) in outcomes:
            kind = "shared"
        elif (SUCCESS, key) in outcomes:
            kind = "success"
        elif (FAILURE, key) in outcomes or (failure and failure.start() <= link.start() < end):
            kind = "failure"
        label = {"normal": text("Normál", "Normal"), "brutal": text("Brutális", "Brutal"),
                 "success": text("Siker", "Success"), "failure": text("Kudarc", "Failure"),
                 "shared": text("Közös", "Both"),
                 "link": text("Lapozás", "Go to")}[kind]
        spans.append((kind, offset+link.start(), offset+link.end()))
        targets.append(Target(kind, f"{label} → {key}", offset+link.start(1), offset+link.end(1)))
    for match in incomplete_links(detail):
        success = failure and detail[:match.start()].rstrip().endswith("(") and match.start() >= end
        label = text("Siker → ?", "Success → ?") if success else text("Lapozás → ?", "Go to → ?")
        targets.append(Target("broken", label, offset+match.start(), offset+match.end()))
    for ship in RETURN.finditer(detail):
        spans.append(("ship", offset+ship.start(), offset+ship.end()))
        targets.append(Target("ship", text("Hajóra", "Ship"), offset+ship.start(), offset+ship.end()))
    return spans, sorted(targets, key=lambda target: target.first)


def format_rows(value, role):
    """Convert selected complete rows into the same markers used by the story reader."""
    lines = value.split("\n")
    if role == "heading":
        key = lines[0].strip().lstrip("#").strip()
        if len(lines) != 1 or not HEADER.fullmatch("# " + key):
            raise ValueError(text("A sorban csak a részszám legyen, pl. 1.3 vagy H1.3.", "Use a section number only."))
        return "# " + key
    if any(line.lstrip().startswith("#") for line in lines):
        raise ValueError(text("A részcímet hagyd ki a kijelölésből.", "Exclude section headings."))
    for row in lines[1:]:
        line = row.lstrip()
        if (re.match(rf"[{CHOICE_LETTERS}]\.(?:\s|$)", line) or TRIAL.match(line) or RETURN.match(line)
                or re.match(r"(?i)\(?\s*(?:lapozz|folytasd)\b|kudarc\s*:", line)
                or (line.startswith("[könyv]") and role not in ("plain", "summary"))):
            raise ValueError(text("Egyszerre egy választást vagy utasítást jelölj ki.",
                                  "Select one choice or instruction at a time."))
    if role == "join":
        if len(lines) < 2 or any(not line.strip() for line in lines):
            raise ValueError(text("Egy bekezdés összetartozó sorait jelöld ki.", "Select lines of a single paragraph."))
        return " ".join(line.strip() for line in lines if line.strip())
    clean = [re.sub(rf"^(?:[{CHOICE_LETTERS}]\.\s+|\[könyv\]\s*|(?i:Kudarc)\s*:\s*)", "", line, count=1)
             for line in lines]
    if role == "summary":
        return "\n".join(SUMMARY + line if line.strip() else line for line in clean)
    if role == "plain":
        return "\n".join(clean)
    if role in ("success", "link"):
        key = value.strip().upper().replace(",", ".")
        if not re.fullmatch(NUMBER, key):
            raise ValueError(text("A sorba írd be a cél számát, pl. 1.3.", "Enter the destination number on this line."))
        return f"(Lapozz {key})" if role == "success" else f"Lapozz {key}"
    if role == "ship":
        if value.strip() and not RETURN.fullmatch(value.strip().rstrip(".!")):
            raise ValueError(text("A hajóra visszatérést üres sorba illeszd be.", "Insert a ship return on a blank line."))
        return "Térj vissza a hajóra."
    lines[0] = ("Kudarc: " if role == "failure" else role + ". ") + clean[0]
    return "\n".join(lines)
