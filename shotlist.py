#!/usr/bin/env python3
"""Suno-to-Screenplay Shotlist Generator.

Turn lyrics, BPM, and track duration into a beat-aware AI-video shotlist.

Timing
------
Seconds per bar come from BPM and --beats-per-bar (default 4):

    sec_per_bar = 60.0 / bpm * beats_per_bar

Section starts and chunk boundaries snap to this bar grid. Track duration
is converted to a whole number of bars (rounded). The final chunk is
clipped to the real duration if that rounding overshoots.

Section time allocation (auto; used when --sections is omitted)
--------------------------------------------------------------
Auto timing is an *estimate*. Vocal entries will not match a real mix
unless you pass a sections.json override with measured start times.

1. Parse [Section: notes] headers. Lines in (parentheses) are ad-libs;
   other non-empty lines are lyric lines. Headers with no body (for
   example [Sudden Silence], [Cinematic Build], [Fade Out ...]) become
   cue sections.

2. Give every section a floor in whole bars:

       intro (few or no lyric lines)   8 bars
       sudden silence / silence        2 bars
       cinematic build / riser         4 bars
       beat drop                       2 bars
       fade out                        4 bars
       everything else                 1 bar

3. Remaining bars are split by weight with the largest-remainder method:

       weight = lyric_line_count + 0.25 * adlib_count

   Cue-only sections with no lines keep only their floor.

4. Sections whose notes include "slow tempo" stay at the same BPM but
   are treated as half-time feel: chunk length is doubled so cuts land
   on a slower pulse (the Misery & Motives bridge, for example).

5. Optional --sections JSON maps 0-based section index -> start seconds.
   Starts snap to the nearest bar. Unlisted sections keep auto starts,
   then get pushed or clipped so times stay monotonic. The end of
   section i is the start of section i+1, or the track duration.

Chunking
--------
--chunk is a target length in seconds (4 or 8). It is snapped to the
nearest whole number of bars (halves round up). The last chunk in a
section may be shorter.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path


HEADER_RE = re.compile(r"^\[(.+)\]\s*$")
ADLIB_RE = re.compile(r"^\((.+)\)\s*$")

CSV_COLUMNS = [
    "chunk",
    "start",
    "end",
    "bar_start",
    "section",
    "lyric_or_cue",
    "energy",
    "shot_type",
    "camera",
    "visual_prompt",
    "broll_idea",
]

# (needles, visual, broll) — first case-insensitive substring match wins.
IMAGERY = [
    (
        "concrete cracking",
        "cracked concrete splits under the lead's boots as silhouettes of predators pace a chain-link fence at the edge of a floodlit lot",
        "macro of asphalt fracturing; long-lens silhouettes pacing behind chain-link",
    ),
    (
        "predators pacing",
        "the lead walks a cracked lot while out-of-focus figures pace the fence line like predators",
        "telephoto fence-line pacing; boots on broken concrete",
    ),
    (
        "metal is clashing",
        "sparks off colliding metal, the lead wincing as if a devil is tapping at his temple",
        "spark hits on steel; tight shot of a hand to the temple",
    ),
    (
        "devil is tapping",
        "extreme close-up: a finger-tap rhythm on the lead's temple, industrial metal flashing behind him",
        "insert of a tapping finger; glinting scrap metal",
    ),
    (
        "temple is aching",
        "tight profile of the lead, jaw tight, a pulse of pain behind the eyes under cold sodium light",
        "profile close-up; heat-haze over a street lamp",
    ),
    (
        "swallow the venom",
        "the lead knocks back a dark liquid in a grimy alley, grimacing as he swallows",
        "slow-motion pour of dark liquid; throat close-up",
    ),
    (
        "living illicit",
        "the lead cuts through a red-light alley, looking back once, denim jacket catching a neon streak",
        "neon signage smear; alley puddle reflection",
    ),
    (
        "phantom in denim",
        "the lead as a denim-clad phantom, half in shadow under an overpass, the jacket the only solid thing in frame",
        "silhouette in denim against sodium light; jacket texture insert",
    ),
    (
        "rise from the ashes",
        "ash falls around the lead as he straightens up from a crouch, stitching a gash on his palm",
        "ash falling through a practical beam; hands wrapping a cut",
    ),
    (
        "stitching the gashes",
        "close-up of the lead stitching a gash on his palm, ash drifting through the light",
        "needle and thread insert; blood-on-denim detail",
    ),
    (
        "levy is breaking",
        "water sheets over a crumbling curb as the lead stands his ground, a heavy trigger weight in his hand",
        "flooded curb overflow; close-up of a tense trigger finger (no discharge)",
    ),
    (
        "praying i drown",
        "high angle on the lead waist-deep in street floodwater, distant figures watching from a dry stoop",
        "overhead floodwater; faces watching from a porch",
    ),
    (
        "blood on the pavement",
        "the lead lifts a battered crown from blood-dark pavement and sets it on his head, taking the empty street",
        "crown in a puddle; boots stepping through red-reflected water",
    ),
    (
        "bought a crown",
        "the lead lifts a battered crown from blood-dark pavement and claims the empty street",
        "crown catching siren light; wide of an empty avenue",
    ),
    (
        "taking the town",
        "wide tracking shot as the lead walks the center line of a deserted wet avenue like he owns it",
        "center-line tracking; storefront neon going by",
    ),
    (
        "horizon bleed",
        "from the driver's seat, the rearview holds a horizon bleeding out in red-orange, the road ahead cold blue",
        "rearview-mirror insert; two-tone sky through the windshield",
    ),
    (
        "rearview",
        "close on a cracked rearview: a bleeding sunset behind, the lead's eyes hard in the glass",
        "cracked rearview glass; sunset flare",
    ),
    (
        "bulletproof",
        "the lead stares down the lens, rain beading on the denim, unflinching, a question hanging in the air",
        "rain on denim texture; locked-off portrait",
    ),
    (
        "why do they fear you",
        "slow orbit around the lead in the middle of the street as shadows stretch toward him",
        "360 orbit; elongated shadow on wet asphalt",
    ),
    (
        "cutting the wire",
        "the lead snips a taut wire in a dark stairwell, shadows stretching up the walls as tension holds",
        "wire cutters insert; stretching wall shadows",
    ),
    (
        "shadows are stretching",
        "time-lapse feel of shadows stretching across an empty lot while the lead stands still in the middle",
        "elongating shadows; locked-off wide",
    ),
    (
        "misery loves a motive",
        "the lead throws his arms wide on a rooftop or overpass, grinning into the storm, in love with the thrill not the motive",
        "wide rooftop in weather; reckless grin close-up",
    ),
    (
        "love the thrill",
        "the lead runs the length of a wet overpass, laughing into the wind, chase energy without a pursuer",
        "low-angle run on wet concrete; hair and chain in the wind",
    ),
    (
        "candy pill",
        "the lead swallows a bright candy-colored pill like it is nothing, poison glinting for a frame",
        "macro of a candy pill on the tongue; neon smear",
    ),
    (
        "swallowing down the poison",
        "slow-motion swallow of a candy-bright pill, the lead's eyes flicking to camera after",
        "pill macro; aftertaste grimace",
    ),
    (
        "tragic youth",
        "broken glass and old photographs scatter at the lead's feet; he steps over them without looking down",
        "shattered glass and Polaroids; boots walking past",
    ),
    (
        "broken pieces",
        "hands offer up broken pieces — glass, jewelry, a cracked phone — the lead refuses and walks on",
        "hands full of shards; walk-away steadicam",
    ),
    (
        "bitter truth",
        "the lead stands on a rain-slick stoop that feels like a throne, a kingdom built on the bitter truth",
        "stoop-as-throne wide; rain off the gold chain",
    ),
    (
        "built a fucking kingdom",
        "wide heroic frame: the lead on the steps of a battered building, rain and neon crowning him",
        "low-angle kingdom wide; lightning far off",
    ),
    (
        "demons are fed",
        "inside a parked car, an empty bottle on the dash, the lead's foot restless on an imaginary throttle, a shadow in the passenger seat",
        "empty bottle insert; foot hovering over a pedal",
    ),
    (
        "foot on the throttle",
        "night drive: the lead's foot buries the throttle, empty bottle rolling in the footwell, city lights streaking",
        "speed-streak tail lights; bottle rolling on the floor",
    ),
    (
        "price on my head",
        "a ghostly double sits in the passenger seat beside the lead, city lights passing through the ghost",
        "double-exposure passenger; wanted-poster texture in passing glass",
    ),
    (
        "ghost in the passenger",
        "the lead drives; a translucent passenger watches him, streetlights passing through the body",
        "ghost passenger in passing light; two hands on a wheel that only one can feel",
    ),
    (
        "i am the reaper",
        "vultures wheel above a vacant lot; the lead looks up and matches them, more reaper than prey",
        "vultures against storm clouds; low-angle lead looking up",
    ),
    (
        "vultures are circling",
        "low angle on circling birds over a vacant lot while the lead walks unhurried underneath",
        "circling birds; vacant-lot wide",
    ),
    (
        "snakes in the grass",
        "the lead digs a trench in a dark lot and buries something glinting, snakes in the weeds at the edge of frame",
        "shovel in wet dirt; grass parting around a snake",
    ),
    (
        "bury them deeper",
        "dirt falls on a shallow trench, the lead packing it down with a boot, no ceremony",
        "boot on shovel; dirt close-up",
    ),
    (
        "gold on the collarbone",
        "close on the gold chain against skin, then a pull-back as the lead walks alone down a catacomb-dark underpass",
        "gold chain macro; lone figure in a long underpass",
    ),
    (
        "walking alone",
        "long-lens of the lead walking alone through a catacomb-dark underpass, gold chain catching one practical",
        "underpass vanishing point; single practical flare",
    ),
    (
        "oxygen's made of the lies",
        "the lead gasps in a tight room, breath fogging the glass, as if the air itself is untrustworthy",
        "breath on glass; claustrophobic wide",
    ),
    (
        "how do you breathe",
        "slow push on the lead sitting at a piano in a dim room, struggling to take a full breath",
        "piano hammers insert; chest rising in a close-up",
    ),
    (
        "siren lights burning",
        "red and blue siren light strobes across the lead's closed eyelids; he cannot sleep",
        "siren color wash on a pillow; eyelids flickering",
    ),
    (
        "how do you sleep",
        "the lead lies on a bare mattress as siren light crawls the walls, eyes open",
        "bare mattress; wall crawl of red-blue light",
    ),
    (
        "struck a match in the hurricane",
        "in driving wind and rain, the lead strikes a match and cups it close just to feel warm",
        "match flare in rain; cupped hands around a tiny flame",
    ),
    (
        "eye of the storm",
        "the lead and a second figure dance in a sudden calm, debris hanging midair at the edge of a storm-wall",
        "debris frozen at the storm's edge; two bodies dancing in a clear circle",
    ),
    (
        "dance in the eye",
        "explosive dance in the storm's eye: bodies, rain, and flash frames of lightning, still the same denim and gold chain",
        "lightning flash frames; feet splashing a puddle in time",
    ),
    (
        "right on the bitter truth",
        "lingering wide of the lead on the stoop-throne as the storm eases, repeating the kingdom image quieter",
        "echo of the earlier kingdom wide; rain thinning",
    ),
    (
        "built it all on the truth",
        "the camera pulls back from the lead until he is a small figure in a huge wet street, the kingdom already receding",
        "crane pull-back; last glint of the gold chain",
    ),
]

ADLIB_IMAGERY = [
    (
        "ethereal wail",
        "empty wet street, a distant figure under a sodium lamp, a wail carried on reverb-heavy wind",
        "long empty street; lamp haze",
    ),
    (
        "reverb-heavy breath",
        "extreme close-up of breath fogging cold air, the frame almost still",
        "breath in cold air; faint vapor in a backlight",
    ),
    (
        "deep vocal hum",
        "slow push on the lead's closed mouth, a hum you can almost see in the chest",
        "throat and chest close-up; subtle camera drift",
    ),
    (
        "slurred harmony",
        "a slightly offset double of the lead, two faces slipping in and out of register",
        "ghosted double-exposure; focus pull between two faces",
    ),
    (
        "background melodic hum",
        "soft-focus city bokeh behind the lead, a quieter pocket before the hook",
        "out-of-focus tail lights; profile in thought",
    ),
    (
        "emotional sigh",
        "the lead lets out a visible sigh, shoulders dropping, the frame holding him a little too long",
        "shoulder drop; breath leaving the body",
    ),
    (
        "vibrato vocal trail",
        "the camera trails a smear of neon as the lead turns away, the note hanging in the air",
        "neon smear pan; hair and chain still moving",
    ),
    (
        "washed-out vocal harmony",
        "overexposed white wash over the lead and a backing figure, colors bleeding like a ruined print",
        "blown highlights; two figures in a wash of light",
    ),
    (
        "pitched-down echo",
        "the lead's image lags a frame behind itself, a pitched-down afterimage in the passenger-side glass",
        "lagged afterimage; glass reflection delay",
    ),
    (
        "melodic pain riff",
        "sparse piano hammers in the dark, the lead walking away down a narrow hall",
        "piano string close-up; hallway receding",
    ),
    (
        "layered ad-libs",
        "several exposures of the lead stacked in one frame, all in the same wardrobe, moving almost in unison",
        "stacked exposures; chorus of the same face",
    ),
]

CUE_IMAGERY = {
    "intro": (
        "cold open on a clean-tone pop-punk guitar riff: the lead walks into a fast, wet night, city lights already in motion",
        "guitar-in-hands insert or amp grill; wide of the street coming alive",
    ),
    "sudden silence": (
        "hard cut to near-black: an empty street, one flickering practical, all motion frozen for two bars",
        "hard cut to black; a single flickering streetlight",
    ),
    "silence": (
        "hard cut to near-black: motion stops, one leftover practical still buzzing",
        "near-black hold; leftover practical buzz",
    ),
    "cinematic build": (
        "rising crane as a snare roll and guitar feedback swell, debris starting to lift in the wind, the drop one cut away",
        "crane rise; snare-roll montage of tightening faces and sky",
    ),
    "beat drop": (
        "impact cut into an aggressive trap-punk explosion: bodies, rain, and flash frames, same character still in frame",
        "smash cut on the downbeat; rain kicked up from a puddle",
    ),
    "fade out": (
        "slow fade: the lead recedes down the wet street, piano and a lingering 808 under distant guitar feedback, then silence",
        "long receding figure; gradual exposure drop",
    ),
    "outro": (
        "melancholic piano and a lingering 808: the lead stands still as the night exhales",
        "piano silhouette; last 808 visualized as a slow pulse of light",
    ),
}


def round_half_up(value: float) -> int:
    """Round halves away from zero toward positive infinity for positive values."""
    return int(math.floor(value + 0.5))


def format_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS.s (one decimal place)."""
    seconds = max(0.0, seconds)
    minutes = int(seconds // 60)
    remainder = seconds - minutes * 60
    # Width 4 so 7.5 becomes 07.5
    return f"{minutes:02d}:{remainder:04.1f}"


def slug(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class Line:
    __slots__ = ("kind", "text")

    def __init__(self, kind: str, text: str) -> None:
        self.kind = kind  # "lyric" or "adlib"
        self.text = text


class Section:
    __slots__ = (
        "index",
        "name",
        "notes",
        "header_raw",
        "lines",
        "display_name",
        "start_bar",
        "n_bars",
        "start_s",
        "end_s",
    )

    def __init__(self, index: int, name: str, notes: str, header_raw: str) -> None:
        self.index = index
        self.name = name
        self.notes = notes
        self.header_raw = header_raw
        self.lines: list[Line] = []
        self.display_name = name
        self.start_bar = 0
        self.n_bars = 0
        self.start_s = 0.0
        self.end_s = 0.0

    @property
    def lyric_count(self) -> int:
        return sum(1 for line in self.lines if line.kind == "lyric")

    @property
    def adlib_count(self) -> int:
        return sum(1 for line in self.lines if line.kind == "adlib")

    @property
    def weight(self) -> float:
        return self.lyric_count + 0.25 * self.adlib_count

    @property
    def combined_notes(self) -> str:
        return f"{self.name} {self.notes}".strip()

    @property
    def half_time(self) -> bool:
        return "slow tempo" in self.combined_notes.lower()

    def floor_bars(self) -> int:
        blob = self.combined_notes.lower()
        if re.search(r"\bfade\s*out\b", blob) or blob.startswith("fade out"):
            return 4
        if "cinematic build" in blob or re.search(r"\briser\b", blob):
            return 4
        if re.search(r"sudden\s+silence", blob) or (
            re.search(r"\bsilence\b", blob) and "fade" not in blob
        ):
            return 2
        if "beat drop" in blob:
            return 2
        if re.search(r"\bintro\b", blob) and self.lyric_count == 0:
            return 8
        return 1


def parse_lyrics(text: str) -> list[Section]:
    sections: list[Section] = []
    current: Section | None = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        header = HEADER_RE.match(line)
        if header:
            body = header.group(1).strip()
            if ":" in body:
                name, notes = body.split(":", 1)
                name, notes = name.strip(), notes.strip()
            else:
                name, notes = body, ""
            current = Section(len(sections), name, notes, body)
            sections.append(current)
            continue
        if current is None:
            current = Section(0, "Untitled", "", "Untitled")
            sections.append(current)
        adlib = ADLIB_RE.match(line)
        if adlib:
            current.lines.append(Line("adlib", slug(adlib.group(1))))
        else:
            current.lines.append(Line("lyric", slug(line)))

    name_counts: dict[str, int] = {}
    seen: dict[str, int] = {}
    for section in sections:
        name_counts[section.name] = name_counts.get(section.name, 0) + 1
    for section in sections:
        if name_counts[section.name] > 1:
            seen[section.name] = seen.get(section.name, 0) + 1
            section.display_name = f"{section.name} {seen[section.name]}"
        else:
            section.display_name = section.name
    return sections


def allocate_bars(sections: list[Section], total_bars: int) -> None:
    """Assign whole bars to sections. See module docstring for the rules."""
    if not sections:
        raise SystemExit("No sections found in the lyrics file.")
    if total_bars < 1:
        raise SystemExit("Duration is too short to fit a single bar at this BPM.")

    floors = [section.floor_bars() for section in sections]
    floor_sum = sum(floors)
    if floor_sum > total_bars:
        # Scale floors down so they fit, keeping at least 1 bar each when possible.
        raws = [floor / floor_sum * total_bars for floor in floors]
        min_bar = 1 if total_bars >= len(sections) else 0
        wholes = [max(min_bar, int(math.floor(r))) for r in raws]
        deficit = total_bars - sum(wholes)
        order = sorted(
            range(len(sections)),
            key=lambda i: raws[i] - math.floor(raws[i]),
            reverse=True,
        )
        idx = 0
        while deficit > 0 and order:
            wholes[order[idx % len(order)]] += 1
            deficit -= 1
            idx += 1
        while deficit < 0:
            shrinkable = [i for i in range(len(wholes)) if wholes[i] > min_bar]
            if not shrinkable:
                break
            j = max(shrinkable, key=lambda i: wholes[i])
            wholes[j] -= 1
            deficit += 1
        for section, n_bars in zip(sections, wholes):
            section.n_bars = n_bars
    else:
        remaining = total_bars - floor_sum
        weights = [section.weight for section in sections]
        weight_sum = sum(weights)
        extras = [0] * len(sections)
        if remaining and weight_sum > 0:
            raws = [w / weight_sum * remaining for w in weights]
            wholes = [int(math.floor(r)) for r in raws]
            leftover = remaining - sum(wholes)
            order = sorted(
                range(len(sections)),
                key=lambda i: (raws[i] - math.floor(raws[i]), weights[i]),
                reverse=True,
            )
            for i in range(leftover):
                wholes[order[i]] += 1
            extras = wholes
        elif remaining and weight_sum == 0:
            # Split leftover evenly across sections (largest remainder).
            raw = remaining / len(sections)
            wholes = [int(math.floor(raw))] * len(sections)
            leftover = remaining - sum(wholes)
            for i in range(leftover):
                wholes[i] += 1
            extras = wholes
        cursor = 0
        for section, floor, extra in zip(sections, floors, extras):
            section.start_bar = cursor
            section.n_bars = floor + extra
            cursor += section.n_bars

    cursor = 0
    for section in sections:
        section.start_bar = cursor
        cursor += section.n_bars


def bars_to_times(sections: list[Section], sec_per_bar: float, duration: float) -> None:
    for section in sections:
        section.start_s = section.start_bar * sec_per_bar
        section.end_s = (section.start_bar + section.n_bars) * sec_per_bar
    if sections:
        sections[-1].end_s = min(sections[-1].end_s, duration)
        if sections[-1].end_s < sections[-1].start_s:
            sections[-1].end_s = sections[-1].start_s


def snap_to_bar(seconds: float, sec_per_bar: float) -> tuple[int, float]:
    bar = max(0, round_half_up(seconds / sec_per_bar))
    return bar, bar * sec_per_bar


def apply_overrides(
    sections: list[Section],
    overrides: dict[int, float],
    sec_per_bar: float,
    duration: float,
    total_bars: int,
) -> None:
    """Apply optional measured start times, then keep the timeline monotonic."""
    starts: list[float] = [section.start_s for section in sections]
    for index, seconds in overrides.items():
        if index < 0 or index >= len(sections):
            raise SystemExit(
                f"sections.json refers to section index {index}, "
                f"but there are only {len(sections)} sections (0-{len(sections) - 1})."
            )
        starts[index] = seconds

    # Snap, then enforce non-decreasing starts.
    snapped: list[int] = []
    for i, start in enumerate(starts):
        bar, _ = snap_to_bar(start, sec_per_bar)
        if snapped and bar < snapped[-1]:
            bar = snapped[-1]
        # Leave at least 1 bar for every remaining section when possible.
        max_start = max(0, total_bars - (len(sections) - i))
        bar = min(bar, max_start)
        if snapped and bar < snapped[-1]:
            bar = snapped[-1]
        snapped.append(bar)

    for i, section in enumerate(sections):
        section.start_bar = snapped[i]
        end_bar = snapped[i + 1] if i + 1 < len(snapped) else total_bars
        if end_bar <= section.start_bar:
            end_bar = section.start_bar + 1
        section.n_bars = end_bar - section.start_bar
    bars_to_times(sections, sec_per_bar, duration)


def load_overrides(path: Path) -> dict[int, float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "starts" in data and isinstance(data["starts"], dict):
        data = data["starts"]
    if not isinstance(data, dict):
        raise SystemExit("sections.json must be an object mapping section index to start seconds.")
    overrides: dict[int, float] = {}
    for key, value in data.items():
        if str(key).startswith("_"):
            continue
        try:
            index = int(key)
            seconds = float(value)
        except (TypeError, ValueError) as exc:
            raise SystemExit(f"Invalid sections.json entry {key!r}: {value!r}") from exc
        overrides[index] = seconds
    return overrides


def load_style(path: Path | None, style_override: str | None) -> dict[str, str]:
    builtin = {
        "character": "A consistent lead character, same face and energy in every shot",
        "wardrobe": "A single locked wardrobe across the video",
        "lighting": "A consistent cinematic lighting setup and color grade",
        "lens": "35mm anamorphic, shallow depth of field, subtle film grain",
        "world": "One continuous world; do not reset the location language at random",
        "style_lock": (
            "Keep the same lead character, wardrobe, color grade, and lens in every shot. "
            "No random costume or location resets."
        ),
    }
    if path and path.exists():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise SystemExit("style.json must be a JSON object.")
        for key, value in loaded.items():
            if isinstance(value, str):
                builtin[key] = value
    elif path is not None and style_override is None:
        # Caller asked for a missing file; warn on stderr and keep builtin.
        print(f"Warning: style config {path} not found; using built-in style lock.", file=sys.stderr)
    if style_override:
        builtin["style_lock"] = style_override
    return builtin


def infer_energy(section: Section, lyric_or_cue: str) -> str:
    blob = f"{section.combined_notes} {lyric_or_cue}".lower()
    if section.half_time:
        # Half-time feel sits under the mid/low line even if later words get loud.
        if any(word in blob for word in ("storm", "yeah", "explosion", "drop")):
            return "mid"
        return "low"
    high_keys = (
        "maximum energy",
        "high-energy",
        "high energy",
        "beat drop",
        "explosion",
        "aggressive",
        "thrill",
        "kingdom",
        "yeah",
        "dance in the eye",
        "rapid-fire",
        "fast tempo",
    )
    low_keys = (
        "sudden silence",
        "fade out",
        "melancholic",
        "silence",
        "slow tempo",
        "piano",
        "how do you",
        "lingering",
    )
    if any(key in blob for key in high_keys):
        return "high"
    if any(key in blob for key in low_keys):
        return "low"
    return "mid"


def shot_and_camera(section: Section, energy: str, lyric_or_cue: str) -> tuple[str, str]:
    blob = f"{section.combined_notes} {lyric_or_cue}".lower()
    name = section.name.lower()
    if "sudden silence" in blob or (
        "silence" in blob and "fade" not in blob and section.lyric_count == 0
    ):
        return "hard cut to hold", "locked-off wide, almost no camera move"
    if "cinematic build" in blob or "riser" in blob:
        return "rising crane", "crane up and in, tightening toward the drop"
    if "beat drop" in name or "eye of the storm" in blob:
        return "impact cut / smash zoom", "handheld crash-in on the downbeat, 35mm anamorphic"
    if "fade out" in blob:
        return "slow pull-back fade", "locked-off then gentle recede, exposure dropping"
    if "intro" in name:
        return "establishing track", "wide-to-medium track introducing the lead and the street"
    if section.half_time or energy == "low":
        if "how do you" in blob or "sleep" in blob or "breathe" in blob:
            return "slow push-in close-up", "locked body, slow dolly in, half-time hold"
        return "lingering wide / slow dolly", "locked-off or half-time dolly, 35mm anamorphic"
    if "rearview" in blob or "throttle" in blob:
        return "vehicle tracking / whip glance", "in-car handheld plus a whip to the rearview"
    if energy == "high" and (
        "chorus" in name or "thrill" in blob or "kingdom" in blob or "candy pill" in blob
    ):
        return "whip pan / crash zoom", "handheld, short fast moves, 35mm anamorphic"
    if "verse" in name:
        return "steadicam follow", "medium steadicam, eye-level, walking pace"
    if "pre-chorus" in name or "prechorus" in name:
        return "tightening orbit", "slow orbit tightening, mid shot to close-up"
    if energy == "high":
        return "whip pan / crash zoom", "handheld, short fast moves, 35mm anamorphic"
    return "medium tracking shot", "steadicam or dolly, mid shot, 35mm anamorphic"


def first_match(text: str, table: list[tuple[str, str, str]]) -> tuple[str, str] | None:
    lower = text.lower()
    for needle, visual, broll in table:
        if needle in lower:
            return visual, broll
    return None


def cue_kind(section: Section) -> str | None:
    blob = section.combined_notes.lower()
    for key in (
        "sudden silence",
        "cinematic build",
        "beat drop",
        "fade out",
        "intro",
        "outro",
        "silence",
    ):
        if key in blob:
            return key
    return None


def visuals_for(section: Section, lyric_or_cue: str, line_kind: str | None) -> tuple[str, str]:
    kind = cue_kind(section)
    if line_kind != "lyric":
        adlib_hit = first_match(lyric_or_cue, ADLIB_IMAGERY)
        if adlib_hit:
            return adlib_hit
        if not any(line.kind == "lyric" for line in section.lines) and kind and kind in CUE_IMAGERY:
            return CUE_IMAGERY[kind]
    hit = first_match(lyric_or_cue, IMAGERY)
    if hit:
        return hit
    if kind and kind in CUE_IMAGERY and line_kind != "lyric":
        return CUE_IMAGERY[kind]
    # Generic fallback: use the line itself as the brief.
    cleaned = lyric_or_cue.strip()
    if cleaned:
        return (
            f"the lead in the locked wardrobe, performing the image of the line: \"{cleaned}\"",
            "detail insert that literalizes one noun from the line, plus a wide of the same street world",
        )
    if kind and kind in CUE_IMAGERY:
        return CUE_IMAGERY[kind]
    return (
        "the lead in the locked wardrobe, holding a mid shot in the same nighttime street world",
        "establishing wide of the wet street; wardrobe insert (chain, denim)",
    )


def style_lock_string(style: dict[str, str]) -> str:
    lock = style.get("style_lock", "").strip()
    extras = []
    for key in ("character", "wardrobe", "lighting", "lens", "world"):
        value = style.get(key, "").strip()
        if value:
            extras.append(f"{key.capitalize()}: {value}")
    if extras:
        joined = " ".join(extras)
        return f"{lock} {joined}".strip() if lock else joined
    return lock or "Keep character, wardrobe, lighting, and lens consistent in every shot."


def build_prompt(
    section: Section,
    lyric_or_cue: str,
    energy: str,
    shot_type: str,
    camera: str,
    visual: str,
    style: dict[str, str],
) -> str:
    mood_bits = []
    if section.notes:
        mood_bits.append(section.notes.rstrip("."))
    if section.half_time:
        mood_bits.append("half-time feel (same BPM, slower pulse)")
    mood_bits.append(f"{energy} energy")
    mood = ", ".join(mood_bits)
    prompt = (
        f"{shot_type}; {camera}. {visual.rstrip('.')}."
        f" Section mood: {mood}."
        f" Style lock: {style_lock_string(style)}"
    )
    return slug(prompt)


def chunk_bars_for(section: Section, default_chunk_bars: int) -> int:
    if section.half_time:
        return max(1, default_chunk_bars * 2)
    return default_chunk_bars


def split_section_chunks(section: Section, default_chunk_bars: int) -> list[tuple[int, int]]:
    """Return a list of (start_bar, n_bars) for this section."""
    width = chunk_bars_for(section, default_chunk_bars)
    chunks = []
    remaining = section.n_bars
    cursor = section.start_bar
    while remaining > 0:
        take = min(width, remaining)
        chunks.append((cursor, take))
        cursor += take
        remaining -= take
    return chunks


def assign_lines_to_chunks(
    section: Section, chunks: list[tuple[int, int]]
) -> list[tuple[str, str | None]]:
    """Spread lyric and ad-lib lines across a section's chunks, in order.

    Returns (lyric_or_cue, line_kind) per chunk. line_kind is "lyric", "adlib",
    or None when the chunk only carries a section cue.
    """
    events = list(section.lines)
    n = len(chunks)
    assigned: list[list[Line]] = [[] for _ in range(n)]

    if events and n:
        for i, event in enumerate(events):
            # Spread events in order across the section.
            # If there are more events than chunks, later chunks hold more than one line.
            idx = min(n - 1, int((i * n) / len(events)))
            assigned[idx].append(event)

        # Empty leftover chunks carry the previous line forward so every row has a prompt.
        carry: list[Line] = []
        for i in range(n):
            if assigned[i]:
                carry = assigned[i]
            elif carry:
                assigned[i] = carry

    results: list[tuple[str, str | None]] = []
    for group in assigned:
        if not group:
            results.append((section.header_raw or section.display_name, None))
            continue
        text = " / ".join(
            f"({line.text})" if line.kind == "adlib" else line.text for line in group
        )
        # Kind is lyric if any lyric is present, else adlib.
        kind = "lyric" if any(line.kind == "lyric" for line in group) else "adlib"
        results.append((text, kind))
    return results


def build_rows(
    sections: list[Section],
    default_chunk_bars: int,
    sec_per_bar: float,
    duration: float,
    style: dict[str, str],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    chunk_number = 1
    for section in sections:
        chunks = split_section_chunks(section, default_chunk_bars)
        placed = assign_lines_to_chunks(section, chunks)
        for (start_bar, n_bars), (lyric_or_cue, line_kind) in zip(chunks, placed):
            start_s = start_bar * sec_per_bar
            end_s = min((start_bar + n_bars) * sec_per_bar, duration)
            if end_s <= start_s:
                continue
            energy = infer_energy(section, lyric_or_cue)
            shot_type, camera = shot_and_camera(section, energy, lyric_or_cue)
            visual, broll = visuals_for(section, lyric_or_cue, line_kind)
            rows.append(
                {
                    "chunk": str(chunk_number),
                    "start": format_timestamp(start_s),
                    "end": format_timestamp(end_s),
                    "bar_start": str(start_bar + 1),  # 1-indexed for musicians
                    "section": section.display_name,
                    "lyric_or_cue": lyric_or_cue,
                    "energy": energy,
                    "shot_type": shot_type,
                    "camera": camera,
                    "visual_prompt": build_prompt(
                        section, lyric_or_cue, energy, shot_type, camera, visual, style
                    ),
                    "broll_idea": broll,
                }
            )
            chunk_number += 1
    return rows


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def preview_markdown(
    rows: list[dict[str, str]],
    title: str,
    note: str,
    limit: int = 15,
    prompt_chars: int = 140,
) -> str:
    lines = [f"# {title}", "", note, ""]
    # Compact table — full visual_prompt lives in the CSV.
    headers = ["chunk", "start", "end", "bar_start", "section", "lyric_or_cue", "energy", "shot_type", "camera", "visual_prompt", "broll_idea"]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")

    def cell(text: str) -> str:
        text = text.replace("|", "/").replace("\n", " ")
        return text

    for row in rows[:limit]:
        prompt = row["visual_prompt"]
        if len(prompt) > prompt_chars:
            prompt = prompt[: prompt_chars - 1].rstrip() + "…"
        values = [
            row["chunk"],
            row["start"],
            row["end"],
            row["bar_start"],
            cell(row["section"]),
            cell(row["lyric_or_cue"]),
            row["energy"],
            cell(row["shot_type"]),
            cell(row["camera"]),
            cell(prompt),
            cell(row["broll_idea"]),
        ]
        lines.append("| " + " | ".join(values) + " |")
    if len(rows) > limit:
        lines.append("")
        lines.append(f"_Showing first {limit} of {len(rows)} chunks. Full prompts are in the CSV._")
    else:
        lines.append("")
        lines.append(f"_{len(rows)} chunks. Full prompts are in the CSV._")
    lines.append("")
    return "\n".join(lines)


def print_allocation(sections: list[Section], bpm: float, sec_per_bar: float, duration: float) -> None:
    print(f"BPM {bpm:g} | {sec_per_bar:.4f}s/bar | duration {duration:.2f}s")
    print(
        f"{'#':>3}  {'section':<24} {'bars':>5}  {'start':>8}  {'end':>8}  "
        f"{'lyrics':>6}  {'adlibs':>6}  {'half':>4}"
    )
    for section in sections:
        print(
            f"{section.index:>3}  {section.display_name:<24} {section.n_bars:>5}  "
            f"{format_timestamp(section.start_s):>8}  {format_timestamp(section.end_s):>8}  "
            f"{section.lyric_count:>6}  {section.adlib_count:>6}  "
            f"{'yes' if section.half_time else '':>4}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Turn lyrics + BPM + duration into a beat-synced AI video shotlist CSV."
    )
    parser.add_argument("--lyrics", required=True, help="Path to a lyrics .txt with [Section: notes] headers.")
    parser.add_argument("--bpm", required=True, type=float, help="Beats per minute. Do not guess for a final deliverable.")
    parser.add_argument("--duration", required=True, type=float, help="Track length in seconds.")
    parser.add_argument(
        "--chunk",
        type=float,
        default=4,
        help="Target chunk length in seconds (typically 4 or 8). Snapped to whole bars. Default: 4.",
    )
    parser.add_argument("--beats-per-bar", type=int, default=4, dest="beats_per_bar", help="Beats per bar. Default: 4.")
    parser.add_argument(
        "--style",
        default=None,
        help="Optional style-lock string appended to every visual prompt (overrides style.json's style_lock).",
    )
    parser.add_argument(
        "--style-config",
        default=None,
        help="Path to style.json (character, wardrobe, lighting, lens, style_lock). Default: style.json next to this script.",
    )
    parser.add_argument(
        "--sections",
        default=None,
        help="Optional JSON mapping 0-based section index to measured start seconds.",
    )
    parser.add_argument("--out", required=True, help="Output CSV path.")
    parser.add_argument(
        "--preview",
        default=None,
        help="Optional markdown preview path (first 15 rows).",
    )
    parser.add_argument(
        "--preview-title",
        default=None,
        help="Title used in the markdown preview.",
    )
    parser.add_argument(
        "--preview-note",
        default=None,
        help="Note paragraph used in the markdown preview.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.bpm <= 0:
        raise SystemExit("--bpm must be greater than 0.")
    if args.duration <= 0:
        raise SystemExit("--duration must be greater than 0.")
    if args.beats_per_bar <= 0:
        raise SystemExit("--beats-per-bar must be greater than 0.")
    if args.chunk <= 0:
        raise SystemExit("--chunk must be greater than 0.")

    lyrics_path = Path(args.lyrics)
    if not lyrics_path.exists():
        raise SystemExit(f"Lyrics file not found: {lyrics_path}")

    text = lyrics_path.read_text(encoding="utf-8")
    sections = parse_lyrics(text)
    if not sections:
        raise SystemExit("No sections found. Use [Section] or [Section: notes] headers.")

    sec_per_bar = 60.0 / args.bpm * args.beats_per_bar
    total_bars = max(1, round_half_up(args.duration / sec_per_bar))
    default_chunk_bars = max(1, round_half_up(args.chunk / sec_per_bar))

    allocate_bars(sections, total_bars)
    bars_to_times(sections, sec_per_bar, args.duration)

    if args.sections:
        overrides = load_overrides(Path(args.sections))
        apply_overrides(sections, overrides, sec_per_bar, args.duration, total_bars)

    style_path = Path(args.style_config) if args.style_config else Path(__file__).resolve().parent / "style.json"
    style = load_style(style_path, args.style)

    rows = build_rows(sections, default_chunk_bars, sec_per_bar, args.duration, style)
    out_path = Path(args.out)
    write_csv(out_path, rows)

    print_allocation(sections, args.bpm, sec_per_bar, args.duration)
    print(
        f"\nChunk target {args.chunk:g}s -> {default_chunk_bars} bar(s) "
        f"({default_chunk_bars * sec_per_bar:.2f}s); "
        f"half-time sections use {default_chunk_bars * 2} bar(s)."
    )
    print(f"Wrote {len(rows)} chunks -> {out_path}")

    if args.preview:
        title = args.preview_title or f"Shotlist preview ({args.bpm:g} BPM)"
        note = args.preview_note or (
            f"{len(rows)} chunks from `{out_path.name}`. "
            "Auto section times are estimates unless a sections.json override was used. "
            "Visual prompts may be shortened here; the CSV has the full text."
        )
        preview_path = Path(args.preview)
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        preview_path.write_text(
            preview_markdown(rows, title, note),
            encoding="utf-8",
        )
        print(f"Wrote preview -> {preview_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
