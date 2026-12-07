# Suno-to-Screenplay Shotlist Generator

Turn a lyric sheet, a BPM, and a track length into a beat-synced AI video shotlist.

You drop in a `.txt` with `[Section: style notes]` headers. The tool estimates how long each section lasts, snaps everything to a bar grid, splits the song into video-generation chunks (4 or 8 seconds, aligned to bars), and writes a CSV you can paste into an image- or video-generation workflow. Every prompt ends with the same style-lock block so the character, wardrobe, lighting, and lens stay consistent from the first chunk to the fade out.

Built for Way (@3chosenone) as a Grok for Builders proof project. V1 is the parser, the bar math, the CSV, and a style lock. It is meant to be small enough to ship in a week and clear enough to demo in a short clip: timestamp sheet on one side, finished cut on the other.

## Usage

```bash
python shotlist.py \
  --lyrics lyrics.txt \
  --bpm <BPM> \
  --duration 167.48 \
  --chunk 4 \
  --out shotlist.csv
```

Optional flags:

| Flag | What it does |
| --- | --- |
| `--chunk 4` or `--chunk 8` | Target chunk length in seconds. Snapped to the nearest whole number of bars (halves round up). Default: `4`. |
| `--beats-per-bar 4` | Time signature. Default: `4`. |
| `--style-config style.json` | Character, wardrobe, lighting, lens, and the style-lock string appended to every prompt. Defaults to `style.json` next to the script. |
| `--style "..."` | Override just the `style_lock` string from the config. |
| `--sections sections.json` | Manual section start times in seconds. Use this when you have measured timestamps. See `sections.example.json`. |
| `--preview preview.md` | Write a human-readable markdown table of the first 15 rows. |

Python 3, standard library only. No extra packages.

### Rerun with the real BPM

BPM is not measured from the audio. When you have the real tempo, run:

```bash
python shotlist.py --lyrics lyrics.txt --bpm <BPM> --duration 167.48 --chunk 4 --out shotlist.csv
```

Replace `<BPM>` with the confirmed tempo. Do not ship the estimate files below as if they were measured.

## Example: *Misery & Motives*

This repo includes the lyrics for *Misery & Motives* (pop-punk, southern trap, hip hop, R&B). Track duration from the [Suno page](https://suno.com/s/qrQ32Z2AuHEBBJAX): **167.48 seconds**. The audio itself could not be downloaded (Suno returned forbidden), so BPM was never tapped from the file.

Two example outputs live in `examples/`:

### `examples/sample_shotlist_bpm140_TEST.csv`

**Test file only.** Generated at **140 BPM** to prove the CLI runs and the CSV shape is right. 140 is a made-up test value, not a reading from the song. Do not use this sheet to cut the video.

```bash
python shotlist.py \
  --lyrics lyrics.txt \
  --bpm 140 \
  --duration 167.48 \
  --chunk 4 \
  --out examples/sample_shotlist_bpm140_TEST.csv \
  --preview examples/sample_shotlist_bpm140_TEST.md \
  --preview-title "TEST shotlist at 140 BPM (not the song tempo)" \
  --preview-note "TEST FILE. 140 BPM is a dummy value used only to verify the tool. Do not cut *Misery & Motives* to this sheet."
```

### `examples/misery_and_motives_bpm150_ESTIMATE.csv`

**Working estimate, not a measured tempo.** The lyric style notes describe a **fast-tempo** pop-punk intro and southern trap with bouncy 808s. That language is consistent with a mid-150s pop-punk / trap-punk click, so this sheet uses **150 BPM** as a working estimate. The bridge is marked **slow tempo**; the tool keeps 150 BPM and treats that section as **half-time feel** (same click, doubled chunk length, slower camera language).

This is still an estimate from style notes. When the real BPM is known, regenerate with the command above.

```bash
python shotlist.py \
  --lyrics lyrics.txt \
  --bpm 150 \
  --duration 167.48 \
  --chunk 4 \
  --out examples/misery_and_motives_bpm150_ESTIMATE.csv \
  --preview examples/misery_and_motives_bpm150_ESTIMATE.md \
  --preview-title "ESTIMATE shotlist at 150 BPM (from style notes, not measured)" \
  --preview-note "ESTIMATE. 150 BPM is inferred from the lyric sheet's 'Fast Tempo' pop-punk intro and bouncy-808 southern trap notes. The bridge ('slow tempo') is half-time feel at the same BPM. Section start times are auto-allocated, not tapped from the mix. Do not treat this as a measured tempo map."
```

At 150 BPM in 4/4, one bar is 1.6 seconds. A 4-second chunk target snaps to 3 bars (4.8 seconds). Half-time sections snap to 6 bars (9.6 seconds).

## How auto timing works

Seconds per bar:

```
sec_per_bar = 60 / BPM * beats_per_bar
```

All starts and chunk boundaries snap to that grid. Duration is rounded to a whole number of bars; the last chunk is clipped to the real duration if that rounding overshoots.

Auto allocation (when you do not pass `--sections`):

1. Parse `[Section: notes]` headers. Lines in `(parentheses)` are ad-libs; other non-empty lines are lyric lines. Headers with no body (`[Sudden Silence]`, `[Cinematic Build]`, `[Fade Out ...]`) become cue sections.
2. Give every section a floor in whole bars:
   - intro with few or no lyric lines: 8 bars
   - sudden silence / silence: 2 bars
   - cinematic build / riser: 4 bars
   - beat drop: 2 bars
   - fade out: 4 bars
   - everything else: 1 bar
3. Remaining bars are split by weight with the largest-remainder method:

   ```
   weight = lyric_line_count + 0.25 * adlib_count
   ```

   Cue-only sections with no lines keep only their floor.
4. Notes that include `slow tempo` stay at the same BPM but get half-time feel: chunk length is doubled so cuts land on a slower pulse.
5. Optional `sections.json` maps `0`-based section index to measured start seconds. Starts snap to the nearest bar. Unlisted sections keep auto starts, then get pushed or clipped so times stay monotonic. The end of section `i` is the start of section `i+1`, or the track duration.

Lyric lines are spread evenly across a section's chunks, in order. Empty leftover chunks carry the previous line forward so every row still has a prompt.

## Output columns

`chunk`, `start` (MM:SS.s), `end`, `bar_start` (1-indexed), `section`, `lyric_or_cue`, `energy` (low / mid / high), `shot_type`, `camera`, `visual_prompt`, `broll_idea`.

`visual_prompt` is a ready-to-paste AI video prompt: shot and camera, imagery pulled from the lyric line, the section mood, and the style-lock block from `style.json`.

## Limitations

- **Timings are estimates** unless you provide `sections.json` with measured starts. Line counts are a rough proxy for section length. A sung chorus and a rapid-fire verse with the same number of lines will not actually last the same time.
- **BPM is an input, not a detection.** This tool will not tap tempo from an audio file. The 140 BPM example is a test value. The 150 BPM example is inferred from style notes, not measured.
- The Suno audio for *Misery & Motives* could not be downloaded (the host returned forbidden), so tempo was never read from the waveform.
- Half-time on the bridge changes chunking and camera language only. It does not change the click.
- Energy, shot type, and visual imagery are keyword-driven. Unfamiliar lines fall back to a generic "perform the line" prompt. They will be tighter once the style-lock dictionary grows.
- Chunk length is snapped to bars, so a `--chunk 4` request at 150 BPM becomes 4.8-second chunks, not exactly 4.0.
- The style lock is a text block appended to prompts. It cannot by itself force a video model to keep the same face.

## Roadmap

- **Dec 22, 2026** — Style-lock dictionary improvements: a larger, reusable lookup so character, lighting, and lens prompts stay consistent across every timestamp row, including lines the V1 keyword list does not know.
- **Jan 5, 2027** — Publish this workflow as a public GitHub repo and attach it to a YouTube breakdown of a @3chosenone single cut from the sheet.

## License

MIT. See [LICENSE](LICENSE).
