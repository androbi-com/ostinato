# Groove extraction (prototype)

Measures the microtiming of a recording and prints it per grid position. It also prints it as an Ostinato groove
you can paste. This is a prototype for a later `ostinato_extract_groove`. It is standalone: it imports nothing from
`ostinato`, and its dependencies are not Ostinato's.

## How it works

1. Loads the file with librosa (wav/mp3/flac; mono, 44.1 kHz by default).
2. Tracks beats and downbeats with [Beat This!](https://github.com/CPJKU/beat_this) (`beat-this` on PyPI, model
   `final0`, no DBN). If Beat This! is missing it falls back to `librosa.beat.beat_track`, which has no downbeats,
   and says so.
3. Cleans the beats, so they can be counted through the song (`--no-clean-beats` turns this off). Two beats
   closer than 3/4 of the local period (a double beat, or a stretch tapped at twice the tempo): the one that fits
   the intervals around it is kept. An interval of about k periods (a missed beat, or a gap of whole beats): k − 1
   beats are filled in. An interval more than 1/4 period from a whole number of periods (e.g. 1.6: an "artistic"
   gap, a fermata, or tracker errors) is counted as the nearest whole number and reported as *uncertain*. The clave
   count after it may be off: listen there and restart the count with a second `--first-downbeat`.
4. Smooths the beats with a local straight-line fit over 8 beats (`--smooth-beats`). This removes the tracker's
   frame jitter (Beat This! runs at 50 frames/s, so ±10 ms) but still follows tempo drift.
5. Builds a **local grid**: each interval between two consecutive beats is split into N parts (`--subdivisions`,
   default 4 = sixteenths). Tempo drift is therefore not counted as groove.
6. Finds onsets with `librosa.onset.onset_detect`: hop 128 (2.9 ms), n_fft 512, backtracked. With
   `--highpass`/`--lowpass` it looks only in one frequency band. The filter is a zero-phase Butterworth, so it does
   not shift onset times.
7. Assigns each onset to the nearest grid point. Deviation is in % of the local subdivision (+ late, − early). An
   onset more than 40% of a step (`--max-dev`) from any grid point is ignored and counted. If two onsets fall on the
   same grid point, the nearer one is kept.
8. Folds the results onto a cycle of `--cycle-beats` beats (4 = one bar of 4/4, 8 = two bars, e.g. a clave cycle).
   The cycle starts at the first downbeat; `--start-offset-beats` shifts it.
9. Prints, per cycle position (beat.sub: 1, 1.25, 1.5 …): the number of onsets, the median and mean deviation (in %
   of a step and in ms at the measured tempo), and the standard deviation.
10. Prints the Ostinato groove: one value per position in 1/64 of a step (`round(median% * 64 / 100)`, clamped to
   −32..31). Positions with fewer than `--min-count` onsets (default 3) are 0. It prints the same groove as
   `ostinato_set_groove(percents=[...])`; these percents are exactly what Ostinato stores.

## Run

From the repository root (Python 3.12; torch's CPU wheel is about 120 MB, downloaded once; the model, about 78 MB,
is downloaded on first use into `~/.cache/torch/hub`):

```powershell
uv run --no-project --python 3.12 --with-requirements tools/groove_extract/requirements.txt tools/groove_extract/groove_extract.py song.wav --cycle-beats 4
```

Useful options:

| option | |
|---|---|
| `--first-downbeat 11.24 [130.5 …]` | start the cycle at the beat nearest this time (s, in the whole file), set by ear: overrides the tracker's downbeats. Beat This! marks a "1" on every bar it hears, and cannot tell the 3-side of the clave from the 2-side. More times restart the count there (e.g. after a gap the report calls uncertain) |
| `--cycle-beats 8` | a two-bar cycle (e.g. son clave). Which bar comes first is a guess: fix it with `--start-offset-beats 4` |
| `--highpass 5000` / `--lowpass 150` | only hi-hat/bell or kick/bass onsets (both together: a band) |
| `--beats-from a.wav b.wav …` | track beats on these files, summed, instead of the analysed one: for a stem, give all stems (= the mix). A single stem (e.g. piano) often gives a messy pulse and nonsense bars |
| `--start 10.7 --duration 30` | analyse only an excerpt (also applied to `--beats-from`). The exported beats/onsets keep the whole file's times. Lower `--min-count` for short excerpts: 30 s is only about 10 cycles |
| `--tempo-factor 2` | the tracker counted half notes (e.g. salsa at 100 minim): adds a beat halfway. `0.5` for the opposite |
| `--subdivisions 3` | triplet grid (the groove then needs 1/12 steps in Ostinato, via `ostinato_set_length`) |
| `--anchor beats\|downbeat\|none` | removes a constant offset: the on-beat positions average 0, or position 1 is 0. `auto` (the default) uses `beats` with the librosa fallback (its beats lag the onsets by about 10 ms) and `none` with Beat This! |
| `--anchor=-18.1` | a number: that unanchored value (% of a step) becomes 0. To measure one stem against another's 1: run both with the same `--beats-from` and the same `--first-downbeat`, take the reference stem's unanchored position-1 median, and give it here (e.g. bass and piano against the drums' 1) |
| `--ref-highpass/--ref-lowpass` | reference mode, below |
| `--beats-out b.csv --onsets-out o.csv` | write the beats used (labelled with their beat in the cycle) and the onsets on the grid (labelled with position and deviation, e.g. `3.5 -26%`) as `time,label` CSV, in the whole file's times. In Sonic Visualiser: File → Import Annotation Layer, each row "a point in time", columns Time and Label |
| `--tracker librosa` | force the fallback |

Test (synthetic clicks at 120 BPM: every second 16th +10%, beat 2 +5%; must come back within 2% of a step):

```powershell
uv run --no-project --python 3.12 --with-requirements tools/groove_extract/requirements.txt --with pytest pytest tools/groove_extract -q
```

In Ostinato's own environment (`uv run pytest`) the test is skipped, because librosa is not installed there.

## Example output (the synthetic test file, Beat This!)

```
Beat tracker: beat_this; 97 beats, 29 downbeats.
Tempo: 120.0 BPM (beats as tracked; may be half or double the felt tempo: 60.0 or 240.0 - see --tempo-factor). Step (1/4 beat) = 125.0 ms.
Onsets (full band): 384 found, 381 on the grid; 0 further than the limit from any grid point, 0 doubles at a taken point, 3 outside the tracked beats.
Reference: beat grid (Beat This!, smoothed over 8 beats).
Note: downbeats: 4 beats per bar; cycle starts at the first downbeat (t=0.51s)

   pos     n  median%   mean%    sd%  median ms  mean ms
     1    24     -1.1    -1.3    1.5       -1.4     -1.6
  1.25    24      9.3     9.0    1.3       11.6     11.3
   1.5    24     -1.3    -1.4    1.4       -1.6     -1.7
  1.75    24      8.9     8.8    1.5       11.2     11.0
     2    24      3.9     3.9    1.1        4.9      4.9
  2.25    24      9.1     8.9    0.9       11.4     11.1
   ...
  4.75    23      8.7     9.0    1.0       10.9     11.2

Ostinato groove (16 steps of 1/4 beat; 1/64 of a step; positions with < 3 onsets as 0):
  values   = [-1, 6, -1, 6, 3, 6, -1, 6, -1, 6, 0, 6, -1, 6, -1, 6]
  ostinato_set_groove(percents=[-1.5625, 9.375, -1.5625, 9.375, 4.6875, 9.375, ...])
```

The true values are +10 / +5 / 0. The whole grid sits about 1% of a step (1.3 ms) late against the clicks, because
it is the averaged pulse and the late beat 2 pulls it. Relative to that, every position comes back within 1.2%.

## Limits

- **Precision per note.** On real recordings, onset detection is off by about 5–10 ms per note (soft attacks,
  overlapping instruments, backtracking to an energy minimum). The numbers are only meaningful as medians over many
  cycles: use 20 or more per position and look at the sd column. At 120 BPM, one 16th is 125 ms, so 5 ms is 4% of a
  step.
- **Reference.** By default the reference is the beat tracker's smoothed, averaged pulse, not an instrument. A
  constant offset between that pulse and the onsets shifts all positions equally. For Ostinato that only delays the
  whole track, but it matters when comparing with published tables. Use `--anchor` or the reference mode.
- **Mixed onsets.** In a full mix, all instruments' onsets fall into one table. Use `--highpass`/`--lowpass` for a
  rough split. Clean per-instrument values need stem separation (next steps).
- **Bar phase.** The bar phase comes from Beat This!'s downbeats. Two-bar cycles (clave 3-2 vs 2-3) need
  `--start-offset-beats` set by ear. The librosa fallback has no downbeats, so its cycle starts on the first
  tracked beat.
- **Half/double tempo.** The tracker may count half or double the felt tempo. The output prints both alternatives;
  use `--tempo-factor`.
- **Nearest grid point.** Deviations near ±50% (very heavy swing, e.g. triplet feel on a 16th grid) can be assigned
  to the wrong point. Use `--subdivisions 3` (or 6) for triplet feels.

## Reference mode (first version)

`--ref-highpass` / `--ref-lowpass` detect a second set of onsets in a reference band (e.g. the bell, `--ref-highpass
3000`). The target onsets are then measured against these, as Poole 2021 does against the bell: at each grid point
where both bands have an onset, the asynchrony is (target − reference) / local step. Grid points where the
reference does not play are left out. The beat grid is still used to find matching points and the bar phase.
Frequency bands overlap in a real mix, so this works best with stems.

## Next steps

- Demucs stems (drums / bass / other) as input instead of band filters. Demucs is MIT-licensed; its pretrained
  models are trained partly on MUSDB.
- Reference mode on stems, and a reference built from several instruments.
- Confidence: bootstrap intervals per position. Warn when positions disagree across sections of the song.
- `ostinato_extract_groove` in Ostinato itself (optional dependency group, or run as a separate process).

## Licences

- librosa: ISC. scipy: BSD-3. soundfile/libsndfile: BSD/LGPL (pulled in by librosa).
- Beat This!: MIT for both the code and the published model weights. Its authors note that some of the training
  data is copyrighted or under limited CC licences, and leave it to the user to assess that.
- torch / torchaudio: BSD-style.
- Deliberately **not** used: madmom's pretrained models (CC BY-NC-SA, non-commercial; Beat This!'s optional
  `--dbn` would need madmom, so it stays off) and Essentia (AGPL).
