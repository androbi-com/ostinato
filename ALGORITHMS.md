# Generative Algorithms

Ostinato currently provides thirteen registered generative algorithms. Algorithm setups are JSON files in
`%APPDATA%\ostinato\generators\` on Windows (or `~/.config/ostinato/generators/` on other platforms). Set
`OSTINATO_CONFIG_DIR` to use a different setup folder.

Missing or invalid setup files use the shipped defaults. Values with the wrong JSON type or out of range fall back
to a default or are clamped; the UI and `ostinato_generators` report validation notes. A setting that can name a
track (`scale_source`, `harmony`) takes its number as an integer. Keys beginning with `_` are
documentation fields, not parameters.

They work on every device, the virtual one included. Run an algorithm with **Apply** on the page (in the track's algorithm area) or with
`ostinato_generate` (a MIDI controller's Apply button too). The list
starts with the three that replace the pattern (`chord_progression`, `chord_melody`,
`drum_beat`). Each run writes
its result back to the track and remains undoable. The optional `seed` parameter makes a
randomized result repeatable; `null` makes the run vary.

Some algorithms ask for a few options before each run (`chord_progression`: the progression, chord length, voicing,
voice leading, register and rhythm; `chord_melody`: where the chords come from, the rhythm, style, register,
ending and method). On the page, choosing an algorithm in a track opens its area with those options, as they last
ran on the track (else as set in the Settings tab), and what a run would do: **Apply** runs it (the area stays open
to change something and apply again), and **Save as default** keeps the choices in the Settings tab (which generative
mode also uses).
Each option has a fixed, numbered place there, in groups of 4: the knob a MIDI controller turns it with (knobs 1-8 the
Launch Control 3's upper row, 9-16 its lower one). An option keeps its place whatever the others say: one that does
not matter with them (a followed rhythm's guide while the style's own rhythm plays) is shown out of use, saying when it
would be, and its knob does nothing until then. Options no knob can set (a custom progression's text) come after the
numbered ones.
Through Claude they are `ostinato_generate` `options`; `ostinato_generators` lists them with their choices.

As the options change, an algorithm with a plan says what a run would do (`chord_progression`: the chords, their
length, how many steps one pass of the progression takes) and whether the pattern's length suits it. When it does
not, the panel offers the nearest lengths that would, as buttons (**48 steps (6 bars of 4/4)**: the pattern gets
that many steps of the same length, then the run; one **Undo** reverts both); **Apply at 64 steps** runs on the
pattern as it is. An options error (an unknown chord in a custom progression) shows there and holds Apply back.
A new length keeps the time signature the run counted in: an "auto" one that the new length would change (24 beats
are guessed as 3/4) is fixed to it. Through Claude: `ostinato_generate` with `preview: true` (nothing written) and
`steps`.

## `chord_progression`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `progression`, `custom` (shown when the
progression is "custom…"), `chord_length`, `voicing`, `voice_leading`, `register`, `rhythm`.

Replaces the sequence with a known chord progression (ii-V7-I, I-IV-V-I, i-VI-III-VII...) in the track's key. The
pattern keeps its length and grid. With chord length `auto`, every chord gets the longest note value that fits the
whole progression in the pattern: four chords in 16 steps of 4/4 are quarter notes, in 32 steps half notes, in 64
whole notes; 3/4 and 6/8 count their own bars and beats. The progression then repeats until the pattern is full.

**Progressions** are roman numerals relative to the tonic of the track's key (or a borrowed one), written in the
`progressions` table, as `custom` with progression "custom" (your own, typed in the panel), or directly as
`progression` (e.g. `"I vi IV V7"`, in a call's options):

- Upper case is a major chord, lower case minor; `°` (or `o`, `dim`) diminished, `ø` half-diminished (with its
  seventh), `+` (or `aug`) augmented.
- `7` is a dominant seventh on a major chord, a minor seventh on a minor one, a diminished seventh on a diminished
  one; `maj7` (or `M7`) a major seventh; `6` a sixth; `sus2`, `sus4` replace the third.
- `b` or `#` in front lowers or raises the degree (`bVII`: Bb in C major).
- `:2` makes a chord last two chord lengths (`ii7 V7 Imaj7:2`: the I is held as long as the other two together).
- The degrees count in the major scale, or in the natural minor when the progression has `i` and no `I` (VI in C
  minor: Ab). `minor:` or `major:` in front says it. A minor progression on a major-key track (or the other way
  round) follows `other_mode`. With `"relative"` (the default) it is played in the relative key, so it keeps to the
  key's notes: `i-VI-III-VII` in C major is Am-F-C-G (A minor), `I-IV-V-I` in A minor is C-F-G-C. With `"parallel"`
  it keeps the tonic: Cm-Ab-Eb-Bb, with notes outside the key, and the result suggests setting the key to C minor.
  Modes other than major and minor (dorian, mixolydian...) always keep the tonic.

The chords are spelled by their degree (`Bb`, not `A#`), and the result lists each chord as it is voiced
(`Dm7/C: C4 D4 F4 A4`).

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `progression` | `"ii-V7-I"` | A name in `progressions`; `"custom"`: the one in `custom`; or roman numerals written out. Anything else: a note, and the first in the table. |
| `custom` | `"I vi IV V7"` | With progression `"custom"`: your own progression, written as in `progressions`. Not roman numerals: the run says why and writes nothing. |
| `chord_length` | `"auto"` | `"auto"` (see above), `"2 bars"`, `"bar"`, `"half"`, `"quarter"`, `"eighth"`. Lengths are rounded to the grid. |
| `voicing` | `"triad"` | `"triad"` (1-3-5, sevenths left out), `"as written"`, `"seventh"` (1-3-5-7 on every chord: the scale's seventh, so Imaj7, ii7, V7, viiø7), `"shell"` (1-3-7), `"no fifth"` (1-3 and a written seventh), `"fifth in bass"`, `"power"` (1-5-8). |
| `voice_leading` | `"smooth"` | `"root position"`: every chord stacked from its root near the register's middle. `"smooth"`: the inversions that move the notes least from chord to chord, the last chord back to the first too (the pattern loops). `"smooth, bass on root"`: the same with the root lowest. |
| `register` | `"middle"` | `"low"` (E2-E4), `"middle"` (E3-E5), `"high"` (E4-E6), or `"custom"` (`note_range`). |
| `rhythm` | `"held"` | `"held"`: each chord sounds for its whole length; `"every beat"`: struck again on every beat. |
| `repeat` | `true` | Repeat the progression until the pattern is full; `false`: once, then silence. |
| `bass_octave` | `false` | Add the lowest note again an octave lower. |
| `legato` | `1.0` | Range `0.05..1`: how much of its length a chord sounds (at least one step). |
| `velocity` | `90` | Range `1..127`. |
| `other_mode` | `"relative"` | A minor progression on a major key, or the reverse: `"relative"` plays it in the relative key (the key's notes), `"parallel"` on the same tonic. |
| `tonic` | `"key"` | `"key"`: the root of the track's key; or a note name (`C`, `C#` ... `B`). A track with no scale uses the root of its key. |
| `scale_source` | `"auto"` | `"own"`, `"auto"`, or an integer track number for a borrowed key. |
| `note_range.low` | `52` | With register `"custom"`: the lowest note (MIDI, 60 is C4). |
| `note_range.high` | `76` | With register `"custom"`: the highest note. A chord that cannot fit goes an octave beyond. |
| `progressions` | 15 progressions | Open table of names to roman numerals; the Settings tab edits, renames, adds and removes them, and the algorithm area lists them. Shipped: ii-V7-I, I-IV-V-I, I-V-vi-IV, vi-IV-I-V, I-vi-IV-V, I-vi-ii-V7, I-bVII-IV-I, i-VI-III-VII, i-iv-V-i, i-VI-VII-i, iiø7-V7-i, Andalusian (i-VII-VI-V), circle of fifths, Pachelbel, 12-bar blues. |

A chord never has more notes than the device can start together (4 on the virtual device): the fifth goes first, then the
root, the seventh, the third, never the bass. The result is always the same for the same options (no `seed`).

## `chord_melody`

**Track kinds:** melodic and chord tracks. **Asks before a run** (knobs 1-9): `harmony`, `style`, `register`,
`ending` | `rhythm`, `match`, `feel`, `extra_notes` | `method`; and `progression` (with harmony `"custom"`).

Replaces the sequence with a melody that fits the chords of another track, in the track's key: chord tones on the
beats, scale tones between them, in a line that moves by steps and small leaps. Put chords on one track (e.g. with
`chord_progression`), then run it on another. The pattern keeps its length and grid.

The chords are those sounding on the harmony track at each note's start (two or more notes together; between chords,
over rests and single notes, the last one goes on). Its pattern loops under the melody: when the two lengths do not
match (a melody of 16 steps over chords of 64 hears only the first chord), the plan says so and offers the lengths
that hold the harmony whole. With a progression as the harmony there is no chord track: the chords are those
`chord_progression` would write for that progression over the melody's length.

How it chooses: every note of the key in the register (and a chord's own notes outside the key, e.g. the leading tone
of V7 in minor) can be at each place, weighted by how it fits there (`weights`: a chord tone, a scale tone on a beat
or between beats, a note outside the key, near the middle of the register); how the melody moves from note to note is
the `style`. A constrained Markov chain combines the two: the first note is always a chord tone and the last one as
`ending` says, and a run draws a melody from exactly that distribution (`sample`), or takes the most likely one
(`best`). When no melody can meet those (a register too narrow), the plan says so and nothing is written.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `harmony` | `"auto"` | Where the chords come from: `"auto"` (the first other track with chords, not a drum track), a track number, one of `chord_progression`'s progressions by name (`"ii-V7-I"`, `"12-bar blues"`...), or `"custom"` (`progression`). No chords there: the run says why and writes nothing. (`"progression"`, as before, still works: the name or the numerals in `progression`.) |
| `progression` | `"I vi IV V7"` | With harmony `"custom"`: roman numerals (`"I vi IV V7"`). |
| `rhythm` | `"eighths"` | Which steps start a note: `"keep"` (the track's own notes: only their pitches change), `"quarters"` (every beat), `"eighths"` (every half beat), `"mixed"` (every beat, and half beats by `density`), `"follow"` (the rhythm of the harmony track: its important hits shared, see `rhythm_align`; not with a progression). |
| `match` | `"key hits"` | With rhythm `"follow"`: `"key hits"`, `"most hits"`, `"all hits"` of each bar shared (as in `rhythm_align`). |
| `feel` | `"together"` | With rhythm `"follow"`: the other notes `"together"` with its hits, or `"answer"` (in its rests). |
| `extra_notes` | `2` | Range `0..16`: with rhythm `"follow"`, notes a bar besides the shared hits. |
| `density` | `0.5` | Range `0..1`: with rhythm `"mixed"`, the share of half beats that start a note. |
| `style` | `"singable"` | `"smooth"` (mostly steps), `"singable"` (steps and thirds, a leap now and then), `"wide"` (leaps welcome). Never more than an octave. |
| `register` | `"middle"` | `"low"` (A2-A4), `"middle"` (A3-A5), `"high"` (E4-E6), or `"custom"` (`note_range`). |
| `ending` | `"tonic"` | The last note: `"tonic"` (the key's root), `"chord tone"` (of the last chord), `"free"`. |
| `method` | `"sample"` | `"sample"`: a new melody every run (`seed`: repeatable); `"best"`: the most likely one, the same every run. |
| `variety` | `1.0` | Range `0.25..4`: below 1 the likely moves become likelier (calmer), above 1 less so (bolder). |
| `weights.chord_tone` | `1.0` | How welcome a chord tone is. |
| `weights.scale_tone_strong` | `0.08` | A scale tone that is not a chord tone, on a beat. |
| `weights.scale_tone_weak` | `0.4` | The same between beats (passing and neighbour notes). |
| `weights.outside` | `0.01` | A note outside the key and the chord. |
| `weights.center_pull` | `0.5` | Range `0..4`: how much the middle of the register is preferred (0: not at all). |
| `note_range.low` / `.high` | `57` / `81` | With register `"custom"`: the lowest and highest note (MIDI, 60 is C4). |
| `legato` | `0.9` | Range `0.1..1`: how much of the time to the next note a note sounds (at least one step). |
| `velocity` | `96` | Range `1..127`. |
| `scale_source` | `"auto"` | `"own"`, `"auto"`, or a track number for a borrowed key. A track with no scale: every note, its root the tonic. |
| `seed` | `null` | `null`: a different melody every run; an integer: repeatable. |

The result names the chords, how many notes landed on chord tones, the range, the last note and the melody itself.

## `repeat_part`

**Track kinds:** melodic and chord tracks. **Asks before a run** (knobs 1-7): `repeat_from`, `repeat_to`, `repeat_at`,
`fidelity` | `harmony`, `style`, `method`; and `progression` (with harmony `"custom"`).

Plays a part of the track's own melody again elsewhere, adapted to the chords
there (read as `chord_melody` reads them): bars 1-4 that you like, again in bars 5-8 over other chords. The part's rhythm, lengths, velocities and extras
are copied. Each of its notes has a role on the chord under it: a chord tone (root, third, fifth, seventh), or so many
scale steps from the nearest one (a passing or neighbour note). The repeat aims each note at the note with the same
role on the new chord, nearest to where it was: at `fidelity` 1 exactly that (C5 B4 over Cmaj7, root and seventh,
becomes D5 C5 over Dm7). Lower, the same chain as a new melody lets notes move to fit the chord and sing better, with
each move pulled towards the original's interval, so the shape stays. The notes already at the target are replaced
(one held into it is cut where it starts); the rest of the track stays. When the target runs past the pattern's end,
the plan offers the length that holds it.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `repeat_from` / `repeat_to` | `1` / `16` | The part: its first and last step (1 is the first). |
| `repeat_at` | `0` | Where it plays again: its first step there; `0` right after the part. It may not overlap the part. |
| `fidelity` | `0.8` | Range `0..1`: 1 plays every note's role exactly on the new chord; lower lets it vary. |
| `harmony` / `progression` | `"auto"` / `"I vi IV V7"` | As in `chord_melody`. |
| `style` | `"singable"` | How freely the repeat may move where it departs from the part (as in `chord_melody`). |
| `method`, `variety`, `weights`, `scale_source`, `seed` | | As in `chord_melody`. |

Before, this was `chord_melody`'s mode `"repeat part"`.

## `bass_line`

**Track kinds:** melodic tracks. **Asks before a run** (knobs 1-9): `harmony`, `style`, `approach`, `register` |
`rhythm`, `guide`, `match`, `extra_notes` | `repeat`; and `progression` (with harmony `"custom"`).

Replaces the sequence with a bass line over the chords of another track (or of a progression), as `chord_melody` reads
them (a chord holds until the next one; the pattern loops), in the track's key. Like `chord_melody` it draws the line
from a constrained Markov chain, with a bass's own weights:

- **Each note's place and role.** The first note of a chord takes its root nearly always (the line starts on it);
  other strong beats the root or the fifth; weak places any chord tone and scale steps. The note at most a beat before
  a chord change is an **approach**: a half step below or above the next root (`approach` `"chromatic"`), a scale step
  to it (`"diatonic"`), its fifth, or the root early. The line loops: its last note approaches the first chord.
- **The moves**, by `style`: repeated notes and octaves (`roots`), fifths and fourths (`root-fifth`), steps, each chord
  mostly up or mostly down (`walking`), octave pops (`funk`). After an approach the steps onto the root are favoured, so
  it leads where it points.
- **The rhythm** (`rhythm` `"style"`): `roots` pumping eighths, `root-fifth` beats 1 and 3 with an eighth pickup now and
  then, `walking` every beat, `funk` syncopated sixteenths (the one kept) with dead notes (soft and short, in the gaps:
  `dead_notes`). Or it follows another track (as `rhythm_align`): `"follow chords"` the chords' track, `"follow kick"`
  the kick of a drum track (GM 35/36; else its lowest drum), so bass and kick play together. `repeat` `"1 bar"` / `"2
  bars"`: the first bars' rhythm in every bar.

Funk and a followed rhythm put the pattern onto 1/16 when its step is coarser (when the device has the steps for it).

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `style` | `"roots"` | `"roots"`, `"root-fifth"`, `"walking"`, `"funk"`. |
| `harmony` | `"auto"` | As in `chord_melody`: `"auto"`, a track number, a progression's name, or `"custom"`. |
| `progression` | `"I vi IV V7"` | With harmony `"custom"`: roman numerals (`"I vi IV V7"`). |
| `rhythm` | `"style"` | `"style"`, `"follow chords"`, `"follow kick"`. |
| `guide` | `"auto"` | With a followed rhythm: a track number; `"auto"`: the chords' track, or the first drum track. |
| `match` | `"most hits"` | With a followed rhythm: `"key hits"`, `"most hits"`, `"all hits"` of each bar shared. |
| `extra_notes` | `1` | Range `0..16`: with a followed rhythm, notes a bar besides the shared hits. |
| `approach` | `"mixed"` | `"chromatic"`, `"diatonic"`, `"mixed"`, `"none"` (the note before a change: as any other). |
| `register` | `"standard"` | `"standard"` (E1-D3), `"low"` (E1-A2), `"high"` (A1-A3), `"5-string"` (B0-C3), `"custom"` (`note_range`). |
| `repeat` | `"1 bar"` | `"1 bar"`, `"2 bars"`: that rhythm in every bar; `"none"`: each bar its own. |
| `dead_notes` | `0.3` | Range `0..1`: funk, how likely a dead note fills a gap. |
| `inversions` | `false` | `true`: a chord's lowest note is the bass's root (C/E: E). |
| `variety` | `1.0` | Range `0.25..4`: below 1 the likely moves more likely, above 1 bolder. |
| `velocity` | `100` | On the beats and the changes; the others 85% of it, dead notes 40. |
| `note_range` | E1-D3 | With register `"custom"`. |
| `scale_source` | `"auto"` | The key: `"auto"`, `"own"`, or a track number. |
| `seed` | `null` | `null` for a new line every run; otherwise a number. |

## `drum_beat`

**Track kinds:** drum tracks. **Asks before a run:** `preset`. (Its name before: `initialize_fotf`, still accepted.)

Replaces the pattern with a preset beat, repeated until the pattern is full; the pattern's length and grid stay.
Presets: four on the floor (the bass drum on every beat of the track's time signature: quarters; dotted quarters in
6/8, 9/8 and 12/8; a 3/8 bar is one beat), straight 8ths, rock, straight 16ths, half-time, disco, funk, boom bap,
shuffle, reggae one drop, dembow, bossa nova, samba, salsa (2-3 son clave over two bars).

On the page, **Save as preset…** keeps the clip's beat as a preset (a name already taken: that preset is replaced,
once confirmed) and **Delete preset** deletes the one chosen. All of them are in Settings → Algorithms → drum beat.

| Parameter | Default | Meaning |
|---|---|---|
| `preset` | `"four on the floor"` | The name of one in `presets`. |
| `presets` | the ones above | Name -> beat. |

A beat is a line of text, a lane per sound, `|` between lanes: `kick x...x...x...x... | snare ....x.......x...`. A
character per step: `x` a hit, `X` an accent, `o` a ghost note, `.` nothing. Steps are sixteenths unless the beat
starts with another length (`1/8T: kick x.....x.....`). A sound is a name (kick, snare, hat, open hat, rim, clap,
ride, cowbell, conga, low conga, claves...) or a GM note; `beats` instead of steps hits every beat of the time
signature. Hits between the pattern's steps (sixteenths on an eighth-note grid) are left out, and the run says so.

## `melodic_swapper`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `variance`, `closeness`, `vary_from`,
`harmony`.

Makes a variation of the melodic line: a few notes change, the rhythm stays. Event timing, length, articulation,
velocity, levels, ratchets and backend-specific data are kept.

1. **How many notes:** a Gaussian draw around `changes.mean` with standard deviation `variance`, cut off below
   `changes.min` (drawn again from the part at or above it: with the minimum at the mean, only the upper half), rounded. At
   least `changes.min`, at most `changes.max_fraction` of the notes (at least 1), and no more than the notes that may change.
2. **Which notes:** drawn one after the other. Each note's weight is its place in its group (`positions`: the first
   note, the last, the ones between; the group is the pattern, each bar or each phrase) times where it starts
   (`metric`). With `clustering`, notes next to those already drawn are more likely.
3. **Into what:** a constrained Markov chain over the whole line. The notes that stay are fixed, so each new note
   leads from the note before it and into the one after it (the pattern loops). A new note is never the old one. It
   is weighted by how it fits the chord at its place (another track's, `harmony`, or the key's tonic triad), how near
   the old note it is (`closeness`), the interval to its neighbours (`style` mixed with the melody's own intervals by
   `self_similarity`, `max_leap`), and whether it keeps the melody's direction (`keep_contour`). A note outside the
   key is likely only as a chromatic approach to a root or third (`approach`).
4. **Nothing fits** (for example a tight `max_leap` between two distant notes): `max_leap` and `keep_contour` are
   loosened, then a note that still cannot change is kept. The result says so.

With `vary_from` `"original"`, every run of a series varies the melody as it was before the series started, so
variations do not drift away from it. A series ends when the track is edited or another algorithm runs; an undo stays
in it. Because of this, several runs in a row (`ostinato_generate times`) give one variation; for more changes raise
`changes.mean`, or use `"current"`.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `changes.mean` | `1.0` | Range `0..64`: the average number of notes that change. |
| `changes.min` | `1` | Range `1..64`: the fewest notes that change. The Gaussian is cut off below it rather than clamped, so the draws that would fall short are drawn again from above (mean 1, minimum 1: only the upper half, about a quarter of the runs change 1 note at ± 1 note instead of about two thirds). The cap (`max_fraction`, the notes that may change) still wins. |
| `changes.max_fraction` | `0.3` | Range `0..1`: at most this share of the notes changes (at least 1 note). |
| `variance` | `1.5` | Range `0..16`: the Gaussian's standard deviation. The page offers `0.5` (*steady: the mean*), `1.5` (*± 1 note*), `2.5` (*± 2 notes*), `3.5` (*± 3 notes*): in 68% of the runs (one standard deviation) the count is that close to the mean, after rounding. `0` always gives the mean. |
| `intensity_gain` | `0.5` | Range `0..4`. Multiplies the mean by `1 + intensity_gain * (intensity - 1)`. Direct runs use intensity 1. |
| `vary_from` | `"original"` | `"original"`: the melody before this series of runs; `"current"`: the last result. |
| `positions.start` | `0.0` | Weight of the first note of each group to change; `0` never changes it. |
| `positions.middle` | `1.0` | Weight of the notes between the first and the last. |
| `positions.end` | `0.0` | Weight of the last note of each group. |
| `positions.per` | `"pattern"` | The group: `"pattern"`, `"bar"`, or `"phrase"` (notes up to a rest of a beat or more). |
| `metric.downbeat` | `0.5` | Times the weight of a note on a bar's first beat. |
| `metric.beat` | `0.8` | Times the weight of a note on another beat. |
| `metric.offbeat` | `1.0` | Times the weight of a note between beats. |
| `clustering` | `0.0` | Range `0..1`: `0` draws positions independently; towards `1` next to the ones already drawn. |
| `closeness` | `0.5` | Range `0..1`: how near the old note the new one stays (a Gaussian over the distance, its width `1 + 11 x (1 - closeness)` semitones). The page offers `1` (*very close, a step*), `0.75` (*a third*), `0.5` (*a fifth*), `0.25` (*an octave*), `0` (*anywhere* in the range). |
| `keep_contour` | `0.5` | Range `0..1`: how strongly a new note keeps the direction from and to its neighbours; `1` always. |
| `style` | `"singable"` | Preferred intervals: `"smooth"` (steps), `"singable"` (steps and some leaps), `"wide"` (leaps welcome). |
| `self_similarity` | `0.5` | Range `0..1`: `0` the style's intervals; `1` the melody's own intervals; between: a mix. |
| `harmony` | `"auto"` | `"auto"`: the first other track with chords, else the key's tonic triad; `"none"`: the tonic triad; or a track number. |
| `weights.chord_tone` | `1.6` | Weight of a tone of the chord at the note's place. |
| `weights.scale_tone` | `1.0` | Weight of another scale tone between beats. |
| `weights.scale_tone_on_beat` | `0.6` | Weight of another scale tone on a beat. |
| `weights.outside` | `0.05` | Weight of a note outside the key that is not an approach note. |
| `approach.weight` | `0.4` | Weight of a chromatic approach note: outside the key, a semitone from a target of the next note's chord. |
| `approach.targets` | `["root", "third"]` | Targets: `root`, `third` and/or `fifth` of the next note's chord. |
| `approach.below` | `0.6` | Times the weight of an approach from below. |
| `approach.above` | `0.4` | Times the weight of an approach from above. |
| `scale_source` | `"auto"` | `"own"` uses the track's own scale, `"auto"` uses it or borrows the first usable scale from another track, and an integer uses that track number. |
| `fallback_scale` | `"pattern"` | When no usable scale exists, `"pattern"` infers a scale from at least three pitch classes in the pattern, or `"chromatic"` is used. |
| `chords` | `"top"` | `"top"` changes the highest note of a chord; `"parallel"` moves the other notes by as many scale steps; `"skip"` leaves chord events unchanged. |
| `range.below` | `2` | Range `0..24`: semitones below the pattern's lowest pitch at which new notes may be chosen. |
| `range.above` | `3` | Range `0..24`: semitones above the pattern's highest pitch at which new notes may be chosen. |
| `max_leap` | `7` | Range `1..24`: the largest interval in semitones from or to a changed note (loosened when nothing fits). |
| `seed` | `null` | `null` for a fresh random sequence; otherwise a number for repeatable results. |

## `rhythmic_swapper`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `amount`, `variance`, `style`, `push` (with the
syncopated style), `density`, `anchor`, `vary_from`.

Makes a variation of the rhythm: the pitches stay in their order, and a few notes move, change length, split into
repeats or merge. Velocities, levels, accents, ratchets and backend-specific data go with the notes (a split's accent
and slide stay on its first part); a chord moves as one; muted events stay where they are.

**With `melodic_swapper`:** run one after the other, in any order. Running another algorithm starts a new series, so
each varies the other's last result: a rhythmic variation of a melodic variation, and so on. With `vary_from`
`"original"`, repeated runs of the same swapper vary what that swapper started from, as with `melodic_swapper`.

How many places and which: as `melodic_swapper` (`changes`, `variance`, `positions`, `metric`, `clustering`);
`amount` "about half" or "most" counts on the notes instead (a mean of half / 80% of them, at most 70% / all). The
places are drawn in order; each gets one operation, drawn by weight among those that fit there; where none fits, the
next place drawn is tried, until the count is reached.

| Operation | What it does | Notes |
|---|---|---|
| shift | the note moves by 1..`max_shift` grid steps, its length kept; a note before that joined it (or would overlap) follows | same count |
| trade | the border with the next note (joined to it) moves: one longer, the other shorter (dotted figures) | same count |
| syncopate | a note on a beat starts earlier (`push`: an eighth or a sixteenth, or as much as there is room for), held over the beat, or short: a sixteenth push, the rest of the note a rest | same count |
| gap | the note is shortened, leaving a rest; or a rest after it is filled | same count |
| split | the note becomes 2 or 3 repeats of its pitch: even, dotted (3+1, 1+3) or 2+1+1 | one or two more |
| merge | the note joins the next (or the one before) of the same pitch(es) | one fewer |
| absorb | a short note (a beat or less) is left out; the note before holds on (with `absorb`, or `density` "sparser") | one fewer, and its pitch |

The rules: `anchor` notes keep their start; no note gets shorter than `min_length` grid steps; notes never overlap and
stay on the grid; the pattern's length stays; with `keep_phrase_ends` a note before a rest of a beat or more keeps its
end; with `keep_count` there is no split, merge or absorb.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `amount` | `"a few"` | `"a few"`: as `changes`; `"about half"`, `"most"`: a share of the notes. |
| `changes.mean`, `changes.min`, `changes.max_fraction`, `variance`, `intensity_gain` | as `melodic_swapper` | How many places vary per run. |
| `vary_from` | `"original"` | `"original"`: the line before this series of runs (when it still has the track's length); `"current"`: the last result. |
| `style` | `"subtle"` | The operations' weights: `"subtle"` (shift, trade), `"syncopated"` (syncopate), `"dotted"` (trade, dotted splits), `"breathe"` (gap, merge, absorb), `"ornamental"` (split, 2+1+1 preferred). |
| `push` | `"1/8 held"` | How syncopate pushes: `"1/8 held"`, `"1/16 held"`, `"1/16 short"` (funk), `"mixed"`. |
| `density` | `"as it is"` | `"busier"`: split x3, merge and absorb x0.25; `"sparser"`: the other way round, gap x3, absorb allowed, notes shortened more and rests never filled. |
| `operations.*` | `1.0` each | Times the style's weight, per operation (`shift`, `trade`, `syncopate`, `gap`, `split`, `merge`, `absorb`); `0`: never. |
| `anchor` | `"downbeat"` | Notes that keep their start: on the bar's first beat, on every beat (`"beat"`), or `"none"`. |
| `keep_count` | `false` | `true`: the number of notes stays (no split, merge or absorb). |
| `absorb` | `false` | `true`: allows absorb (a pitch is lost). |
| `keep_phrase_ends` | `false` | `true`: a note before a rest of a beat or more keeps its end. |
| `max_shift` | `2` | Range `1..16`: grid steps a shift moves at most. |
| `min_length` | `1` | Range `1..16`: the shortest note a change may leave, in grid steps. |
| `positions.start` / `middle` / `end` | `0.5` / `1.0` / `0.5` | As `melodic_swapper`. |
| `positions.per` | `"phrase"` | As `melodic_swapper`. |
| `metric.downbeat` / `beat` / `offbeat` | `0.5` / `1.0` / `1.0` | As `melodic_swapper`. |
| `clustering` | `0.0` | As `melodic_swapper`. |
| `seed` | `null` | `null` for a fresh random sequence; otherwise a number for repeatable results. |

**For funk from a simple line**, `rhythm_reshaper` (below) is the better start; this swapper then varies its result.

## `rhythm_reshaper`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `notes_per_bar`, `syncopation`, `length`, `repeat`,
`ghosts`.

Gives a line a new rhythm on sixteenths, sparse and syncopated as in funk, and keeps its harmony: each new note takes
the notes (a chord as one) sounding there in the line, and a push (a note on the sixteenth before a beat) takes the next
beat's, so the chords change a sixteenth early. Start from something simple, such as quarter notes over a chord
progression. A pattern on a coarser step goes onto 1/16 (when the device has the steps for it). Bars where the line
rests stay silent. Each run reshapes the line it started from (`reshape_from` `"original"`), so the harmony never
drifts; `rhythmic_swapper` and `melodic_swapper` can then vary the result.

The rhythm: per bar, `notes_per_bar` onsets drawn among its sixteenths, weighted by their place in the beat: on the
beat `1 - 0.7 s`, the "and" `0.6`, the "e" `0.3 + 0.7 s`, the "a" (the push) `0.4 + 0.9 s`, with `s` the `syncopation`.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `notes_per_bar` | `5` | Range `1..16`: notes a bar (fewer: sparser). |
| `syncopation` | `0.6` | Range `0..1`: from the beats towards the off-sixteenths. |
| `length` | `"short"` | `"short"` (a sixteenth), `"mixed"` (a sixteenth or an eighth), `"held"` (up to the next note). |
| `repeat` | `"1 bar"` | `"1 bar"`, `"2 bars"`: that rhythm repeated; `"none"`: a new rhythm in every bar. |
| `ghosts` | `0.0` | Range `0..1`: how likely a note gets a soft repeat on the sixteenth after it. |
| `keep_one` | `true` | The bar's first beat always has a note. |
| `push_pitch` | `true` | A push takes the next beat's chord; `false`: the one sounding there. |
| `reshape_from` | `"original"` | `"original"`: the line before this series of runs; `"current"`: the track as it is. |
| `seed` | `null` | `null` for a fresh random rhythm; otherwise a number for repeatable results. |

## `rhythm_align`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `guide`, `match`, `feel`, `extra_notes`, `length`.

Aligns a line's rhythm with another track's, for example a melody with chords that `rhythm_reshaper` made funky. Aligned
does not mean the same: the guide's important hits are shared, and the line keeps notes of its own besides. Its pitches
stay in their order: each new note takes the line's note sounding there (else the last one before it), so a long note
may be heard twice and a short one between two new notes left out; a push takes the note the line has on the next beat.
A pattern on a coarser step goes onto 1/16 when the guide's hits fall between its steps (when the device has the steps
for it). Each run aligns the line it started from (`align_from` `"original"`): apply again for another try.
`chord_melody` does the same when it writes a melody, with rhythm `"follow"`.

The guide's hits (where it starts its notes, a chord as one; its pattern loops over the line's length) are scored by how
much they carry the groove: their place in the bar (the bar's first beat `1`, a beat `0.6`, a half beat `0.35`, else
`0.2`), a push (a hit at most a sixteenth before a beat that has no hit of its own: `+0.8`), an accent `+0.3`, a long note
(up to `+0.4`), a chord change `+0.3`. In each bar the best scored are anchors, always taken: `"key hits"` 40% of the
bar's hits (one at least), `"most hits"` 75%, `"all hits"` all. Then `extra_notes` more a bar: `"together"` on its other
hits (the better scored first; then the bar's other places), `"answer"` in its rests (where none of its notes sounds),
weighted by their place in the bar.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `guide` | `"auto"` | A track number, or `"auto"`: the first other track with chords, else with notes (not drums: a drum track by its number). |
| `match` | `"key hits"` | `"key hits"` (a similar feel), `"most hits"`, `"all hits"` (locked together). |
| `feel` | `"together"` | `"together"`: the other notes with the guide's hits; `"answer"`: in its rests (call and response). |
| `extra_notes` | `1` | Range `0..16`: notes a bar besides the shared hits. |
| `length` | `"held"` | `"held"` (up to the next note), `"short"` (one step), `"mixed"` (one to three steps). |
| `push_pitch` | `true` | A push takes the line's note on the next beat; `false`: the one sounding there. |
| `align_from` | `"original"` | `"original"`: the line before this series of runs; `"current"`: the track as it is. |
| `seed` | `null` | `null` for a fresh random rhythm; otherwise a number for repeatable results. |

## `transpose`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `semitones`, `part`, `from_bar`, `to_bar`.

Moves the notes of the track up or down by the same number of semitones: all of them, or only those of a part of the
pattern (the first or the second half, or some bars; a note belongs to the part it starts in). Start, length, velocity, level, ratchets
and the device's extras stay. A note that would leave the MIDI range (0..127) moves by octaves back into it, and the
result says how many did. The track's key stays as it is: unless it is an octave, the result says that the notes may
now be outside it (change the key in the track card to follow them).

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `semitones` | `1` | Range `-12..12`: how far; negative is down, `12` an octave. `0` changes nothing. |
| `part` | `all` | `all`, `first half`, `second half` (of the pattern's length), `bars` (`from_bar` to `to_bar`). |
| `from_bar` | `1` | With `part` `bars`: the first bar whose notes move (bars of the track's time signature). |
| `to_bar` | empty | With `part` `bars`: the last bar whose notes move; empty: to the end. Past the end counts as the end. |

## `art_mutate`

**Track kinds:** melodic and chord tracks. **Asks before a run:** `probability`, `random`, `polyphony`,
`density` (the device's own four).

Mutates a segment of a pattern and keeps its musical identity. Runs are cumulative: each run changes the result of
the previous run, and normal undo restores the previous result.

For patterns longer than `phrase_steps`, the algorithm chooses a phrase segment. With `phrases: "abac"`, it selects
only the even-numbered phrases (B and C) where an A-B-A-C pattern is detected. With `"all"`, any phrase can be
selected.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `probability` | `0.5` | Range `0..1`: segment size as a share of one phrase. |
| `random` | `0.4` | Range `0..1`: share of notes in the segment that change. |
| `polyphony` | `0.1` | Range `0..1`: probability that a changed note gains a third or fifth. |
| `density` | `null` | Range `0..1` or `null`: target share of segment steps holding notes. `null` does not add or remove notes. |
| `length` | `0.25` | Range `0..1`: probability that a changed note also gets a new length. |
| `operations.pattern_note` | `0.35` | Weight for choosing another pitch already used by the pattern. |
| `operations.octave` | `0.2` | Weight for shifting a pitch an octave up or down. |
| `operations.fifth` | `0.15` | Weight for shifting a pitch by an in-scale fifth up or fourth down. |
| `operations.step` | `0.15` | Weight for moving one scale step up or down. |
| `operations.swap` | `0.15` | Weight for swapping notes with another event in the segment. |
| `intensity_gain` | `0.6` | Range `0..4`: widens both the segment and changed-note share by `1 + gain * (intensity - 1)`. |
| `phrase_steps` | `16` | Range `2..64`: steps per phrase. |
| `phrases` | `"abac"` | `"abac"` targets B/C phrases in long patterns; `"all"` allows every phrase. |
| `scale_source` | `"auto"` | `"own"`, `"auto"`, or an integer track number for scale-based operations. |
| `fallback_scale` | `"pattern"` | `"pattern"` infers pitch classes from the pattern; `"chromatic"` otherwise uses all pitches. |
| `range.below` | `12` | Range `0..24`: semitones below the pattern minimum. |
| `range.above` | `12` | Range `0..24`: semitones above the pattern maximum. |
| `new_spice` | `true` | Rolls a new spice pattern after mutation. Existing spice is reapplied on top of the mutation. |
| `keep_first_note` | `true` | Never changes the pattern's first sounding event. |
| `seed` | `null` | `null` for a fresh random sequence; otherwise a number for repeatable results. |

## `art_spice`

**Track kinds:** melodic, chord, and drum tracks. **Asks before a run:** `amount`.

Applies deterministic gate, ratchet, and silence variations over a saved pre-spice pattern. It is non-destructive:
amount `0` restores the base pattern, larger amounts retain smaller-amount changes and add more, and the same seed
and amount reproduce the same result. The base is updated when the track changes outside spice.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `amount` | `0.4` | Range `0..1`: amount of spice applied. |
| `amount_per_level` | `0.15` | Range `0..1`: extra amount added for each encoder intensity level. |
| `gate.share` | `1.0` | Range `0..1`: share of eligible notes receiving a changed gate at full amount. |
| `gate.short` | `0.5` | Relative weight for a one-step short gate. |
| `gate.long` | `0.5` | Relative weight for a longer gate tail. |
| `max_tail_steps` | `4` | Range `2..64`: maximum long-gate length in steps, never beyond the next note. |
| `ratchet.share` | `0.35` | Range `0..1`: share of eligible notes receiving ratchets at full amount. |
| `ratchet.max` | `3` | Range `2..8`: maximum ratchet hits. |
| `silence.share` | `0.3` | Range `0..1`: share of eligible notes silenced at full amount. |
| `keep_first_note` | `true` | Never spices the pattern's first event. |
| `seed` | `null` | `null` creates a seed for the track; otherwise a number makes spice repeatable. |

Spice changes event length and ratchet values and can remove events. It does not change the underlying notes used
for the returned pitch sequence.

## `art_dice`

**Track kinds:** melodic, chord, and drum tracks. **Asks before a run:** `amount` (empty: the track's last).

Rerolls the spice seed without changing the pattern's pitches or explicitly mutating notes. It uses
`art_spice`'s gate, ratchet, silence, and tail settings.

| Parameter | Default | Description / accepted values |
|---|---:|---|
| `amount` | `null` | Range `0..1` or `null`: spice amount for the rolled pattern. `null` uses the track's last spice amount, then `art_spice.amount`. |
| `seed` | `null` | `null` produces a fresh spice pattern; otherwise a number makes repeated runs repeatable. |
