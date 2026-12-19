# 𝄆 Ostinato

**An Ableton-inspired session player for experimenting with generative algorithms.** Ostinato gives you tracks of
step patterns (as many as you add), clips and scenes in a grid as in Ableton's session view, and a set of algorithms
that create and vary them. You see them as notes in your browser and shape them on the page or by talking to Claude:
write melodies by describing them, grow variations, choose sounds, mix, and keep every version on your computer.

The built-in **virtual device** plays your patterns through your computer with General MIDI sounds, or sends the notes
to an instrument of yours (a DAW, an MPC, a hardware synth). You need no hardware.

![Ostinato standalone in the browser: a waltz as a piano roll, and a 6/8 melody in D major on a staff](docs/virtual.png)

## Interface with Claude

> *"Write a waltz in D major on track 1."*  ·  *"Show me track 2 as sheet music."*  ·
> *"Make track 2 a 6/8 vibraphone melody."*  ·  *"Take the hi-hats out of the drums."*  ·
> *"Save this as 'before the gig'."*

Ostinato starts with no device and an empty project ("Untitled 1", kept as a project once you change it; the main
menu reopens the one you used last). Choose the device on the page (or ask Claude): the virtual device, or Ableton
Live. **Close** in the page's header closes it (your patterns are there the next time); **Start** (on the page, in
the tray menu, or ask Claude) starts it again.

Ableton Live is only used when you choose it (on the page, or **Connect Ableton Live…** in the header), and nothing is written into
your Live set until you confirm it: Ostinato shows what the set has and which clips would be replaced, each time
Live connects and after you open another project. In Live, open the set you saved for the project (Ostinato marks
the set as the project's when you confirm), or start an empty one. Ostinato never connects by itself: if Live is
not running, start it and press **Try again**. [connection.md](connection.md) describes it all.

Earlier versions also worked with the M-VAVE FM-1 groovebox running SLOOP; that version is kept as the git tag
`fm1-last` (and the branch `fm1`). [DeviceFM-1.md](DeviceFM-1.md) says what was removed and how to bring a hardware
device back.

---

## What you can do

### 🎼 See your music
- Every track as a step grid, a piano roll, a detailed note list or **real notation on a staff**, updated live.
- Export a track or the whole song as **MusicXML** for MuseScore, Sibelius or Dorico.
- Ask about keys and scales: which key a track is in, which notes fit, which ones step outside.

### 🎵 Any key, any time signature
- **Chord names**: chords on a staff get their names above it (Am, G7, Ab/C) wherever the chord changes, so a
  progression reads at a glance; exported MusicXML carries them as chord symbols.
- **Key signatures**: staffs show the track's key and spell its notes accordingly (Db, not C#, where the key says so), and
  the algorithms stay in the scale. Choose among 12 roots and 15 scales, from major and the modes to blues and
  diminished: the **project's key**, which every clip has unless you give the clip **its own** (in the Edit view under
  the grid). It starts in C major. Projects of before with a key per track give that key to the track's clips.
  With **Ableton Live 12** the project's key is Live's scale too, both ways: change it in either and the other follows
  (a scale only Live has leaves Ostinato's key as it is).
- **Time signatures**: each track has its own: 2/4 to 7/4, 3/8, 6/8, 7/8, 9/8 or 12/8. *auto* goes by the pattern's length
  (12 steps of 1/16 are 3/4, 16 are 4/4); 6/8 you choose, as it is as long as 3/4. Bars, beams, rests and the roll's bar
  lines follow it.
- **Pattern length**: from 1 to 1024 steps, of any step length from 2 bars down to 1/32, triplets included. Tracks of
  different lengths drift against each other as they loop.

### ✍️ Write and edit
- **Write notes** by describing them to Claude, or have it load a **MIDI file** onto a track, with its time signature.
  Ostinato fits them to the step grid and tells you if anything had to change.
- **Clear** a whole track, every A3, or just one drum lane such as the hi-hats.
- **Undo** any of this, step by step (up to 30 steps per track).

### 🎲 Apply an algorithm
- **Start** from a known chord progression (ii-V7-I, I-V-vi-IV, a 12-bar blues... as triads, sevenths or shells,
  with smooth voice leading), a melody or a bass line (roots, root-fifth, walking, funk) over the chords of another
  track, or a beat on the drums (four on the floor, straight 8ths, disco, funk, bossa nova, samba, salsa... and
  your own: a clip's beat saved as a preset).
- **Repeat** a part of a melody you like elsewhere in the track, adapted to the chords there.
- **Vary** what is there: transpose it, swap notes within the scale, vary its rhythm (shift, syncopate, split, merge notes; the pitches stay), give it a new funky rhythm, align its rhythm with another track, mutate a phrase, add spice (gate lengths, ratchets, rests).

In the Edit view under the grid, choose an algorithm: the options it asks for, if any, what a run would do, and
**Apply** (change something, apply again). For a chord progression it can be your own (custom), and when the pattern's length does not suit the
progression, it offers the lengths that would. All thirteen algorithms and their settings are in [ALGORITHMS.md](ALGORITHMS.md).

### 🎛️ Sound and mix
- **Choose a sound** for each track: one of the 128 General MIDI sounds, or a drum kit (with an external instrument,
  the sounds are chosen there).
- Set **level** and **pan**, **mute** or **solo** tracks, set the **tempo**, and **start / stop** playback. You hear changes as it plays.

### 🎚️ MIDI controllers
Turn knobs instead of typing into boxes. A **Novation Launch Control 3** works as soon as it is plugged in (Ostinato puts
it into its DAW mode):
- **DAW Mixer mode**: the upper row of encoders sets the levels of eight tracks, the lower row pans them, the buttons
  mute them; **Function** switches the buttons to solo, then to picking the **active track**, then back to mute
  (Shift + a button: that track active at any time). **Track ◀ ▶** pick the active track, **Page ▲ ▼** the next eight
  tracks. The screen names the tracks and what the buttons do.
- **DAW Control mode**: **Page ▲ ▼** choose the active track's algorithm, the 16 encoders set its options (the same
  ones as on the page, by the numbers shown there: upper row 1-8, lower row 9-16; each option always on the same
  knob, one out of use dimmed); the buttons **Apply**, **Undo**, **Clear** (with Shift), and start
  **sequences** 1-5 (with Shift 6-8). With Shift: save the options as the default, the previous / next track.
  The screen shows each option's name and value as you turn it.
- **Sequencer** (in Control mode, Shift + button 2): the active track's clip as an **analog sequencer**, eight steps
  at a time (**Page ▲ ▼**: the eight before, after). Each button is a step: a press turns a note into a pause and a
  pause into a note (the key's root, level 100); Shift + the button makes the step a continuation of the one before
  (the note held a step longer). The upper encoders set the notes' pitches in the key's scale, an octave either side
  of the root; the lower ones their levels. Lit: a note in its level's colour, a continuation dim, the step playing
  white. The page has the same 16 knobs and 8 buttons (**Sequencer** in a clip's view), its eight steps marked in the
  piano roll. It needs a clip with one note at a time (no chords, no overlaps); the mode button leaves it.
  On a **drum track** it is a drum machine's steps, a sound at a time: the first upper encoder chooses the sound (in a
  TR-909's order: kick, snare, low, mid and high tom, clap, closed and open hi-hat, crash, ride; then any other sound
  the clip has), the second upper encoder turns all of that sound's hits in the clip louder or quieter together (the loudest stops
  at 127, the quietest at 1, so accents and ghost notes keep their difference); the buttons and the lower encoders
  are that sound's hits and their levels, as above.

Any other controller, such as an **Akai MPC One** in its controller mode, works by **Learn**: in Settings →
Controllers, press Learn next to what a control should do, then touch the control. The page and the controller stay
in step: a knob turned on the controller moves the option on the page.

### ▶️ Clips and scenes: switch while it plays
Like Ableton's session view, each track has **clips** of its own (patterns) and plays one of them at a time; its
sound, mix, key and groove stay the same whatever it plays. A **scene** is a row of the grid: it starts the clips in
it together. The **Session** tab, the page's first, shows them: a column per track, a row per scene, 8 × 8 at a time.
- A cell holds a clip of its own (a clip is in one cell only): filled when it has notes, outlined when it is empty;
  an empty cell (■) stops the track when its scene starts.
- Click a cell to play its clip in its track (the others go on), an empty cell to stop the track; **▶** on the right
  starts the whole scene. **⋯** in a track's header: Delete, Move left, Move right.
- **Play** at the top starts every track's chosen clip from the first beat; **Stop** stops them all and keeps them
  chosen. While nothing plays, clicking a clip or a scene starts the playback too (Settings → Ostinato: off, and it
  is only chosen: outlined until Play). "all tracks stopped" next to Stop: it plays, but no track has a clip on.
- A cell's menu (**⋯**, a right click, or keys on it: Ctrl+C, Ctrl+V, Delete): play, copy, paste into it,
  **Edit** (in the active track's column), clear, rename, delete; an empty cell: new empty clip, paste. Pasting into
  the row under the last scene makes that row a new scene.
- **R** under a track makes it the active track (a controller's knobs work on it; its column is lighter). The
  **Edit** view under the grid then shows a clip of it: the one it plays, or the one chosen with Edit (outlined,
  playing or not): its pattern length, step, time signature, its own scale, the algorithms (Apply, the algorithm,
  its options in one line; Undo, Clear, Save as default), what a run would do and its notes.
- Under the grid, each track's solo, mute, level and pan; its instrument in the column's header. **+ Track** in the
  header after the last track adds a melodic or a drum track. New clips are
  named after the instrument ("Piano 1", "Piano 2"...).
- **+ Scene** adds an empty row to fill cell by cell; a scene's menu renames, moves or deletes it (with its clips).
- Claude works with them too: `ostinato_clips` (a track's clips), `ostinato_scene_clip` (a cell),
  `ostinato_start_scene`, `ostinato_new_scene`... A controller's buttons start scenes 1-8.

While it plays, the next clip or scene starts at the end of the pattern (a track's own: at the end of its own pattern),
without a gap: the cell or scene blinks yellow until then (or at the next bar, beat, or at once: Settings →
Ostinato). A controller's sequence buttons 1-8
start the first eight scenes ("scene 1" to "scene 8" in its settings).

### 💾 Keep your work
Ostinato keeps the **whole project** (every track and its sequences, the scenes, sounds, mix and settings) in its
folder on your computer (Documents\Ostinato) as it changes: nothing to save, and undo per track.
- **Save as** keeps what the tracks play as a new scene (a row under the current one), of copies: the original
  clips stay as they are. When they play the current scene's clips, there is nothing to save.
- **☰ and the project's name** at the top open the main menu: New project…, Save as…, Open (the other projects), and
  the project's Key. **Save as…** makes a new project of it: all of it, or only the scenes you tick, with
  their clips (tracks with no clip in them are left out). That way one project holding several songs (the
  Demo of before) becomes a project per song; the project you left stays as it was.
- **Export** the whole project to a file anywhere; opening such a file (or a sequence file of an older version) takes
  what it plays into the project as a new scene.
- A project of an older version (a folder of sequences) becomes one of these the first time it is opened: each
  sequence a scene; the tracks' sounds and mix are its current sequence's (`converted.txt` in its folder lists what
  the others had otherwise; their files are kept in `sequences.old`).

### 🖥️ A page in your browser
The **Session** tab: the grid of clips and scenes, each track's mix (**M**ute, **S**olo, **R** the active track, level,
pan) and the Edit view of a clip (its pattern, key, the algorithms, its notes as a live step roll or a staff). The
**Groove** tab, settings for every algorithm and the sound output, and a log of everything that happened. You can use the page without Claude. Writing particular notes is Claude's part.

---

## How it works

```mermaid
graph LR
    claude[Claude Desktop or Code] --> ostinato[Ostinato on your computer]
    browser[Your web browser] --> ostinato
    ostinato --> virtual[Virtual device]
    virtual -->|MIDI| synth[General MIDI synth, or your DAW / instrument]
```

Ostinato is a small program you leave running on your computer while you make music. Claude and the browser page both talk
to it. Ostinato itself sends nothing anywhere else; Claude sees what its tools answer. Every change is kept by itself.

---

## Install on Windows (no Python needed)

1. Download **`Ostinato-Setup-<version>.exe`** from the
   [Releases page](https://github.com/androbi-com/ostinato/releases) and run it.
2. Leave **"Connect Ostinato to Claude Desktop"** ticked if you use Claude Desktop, and choose whether Ostinato
   should start when you sign in to Windows.
3. Start **Ostinato** from the Start menu. It waits in the **tray, next to the clock**, and opens its page in your browser.
   The virtual device is used by itself: **Apply** an algorithm on a clip and **Play**.
4. If you connected Claude Desktop, restart it once.

Windows may say *"Windows protected your PC"* the first time, because the installer is not signed: click
**More info**, then **Run anyway**. Uninstall from Windows' *Installed apps*: your saved states are kept unless you
choose otherwise.

---

## Quick start (from source, any system)

You need [uv](https://docs.astral.sh/uv/).

**1. Install**

```bash
git clone https://github.com/androbi-com/ostinato.git
cd ostinato
uv sync
```

**2. Start the device server** and leave it running (Ctrl+C stops it):

```bash
uv run ostinato-device
```

**3. Open the browser page**, from a second terminal in the same folder:

```bash
uv run ostinato-device ui
```

**4. Connect Claude Desktop** (optional). Add this to `claude_desktop_config.json` (on Windows in
`%APPDATA%\Claude\`, on macOS in `~/Library/Application Support/Claude/`), with your own paths:

```json
"mcpServers": {
  "ostinato": {
    "command": "C:\\Users\\<you>\\.local\\bin\\uv.exe",
    "args": ["--directory", "C:\\path\\to\\ostinato", "run", "ostinato-mcp"]
  }
}
```

Restart Claude Desktop, and Ostinato's tools are there. Claude Code works the same way (`claude mcp add`).

### Sound
- **Windows**: the built-in *Microsoft GS Wavetable Synth*, found by itself.
- **macOS, Linux**: start a General MIDI synth with a MIDI port, such as FluidSynth or TiMidity.
- **Drum tracks: layouts and maps.** Each drum track has a **layout**: which drum sounds it shows, in which order
  (the kick the bottom row): *909 kit*, *808 kit*, *Latin*, or *General MIDI (all)*. Its rows are the sequencer's
  sounds, in the same order, so the sound knob goes one row up or down per click. And it has a **map**: which key
  (MIDI note) of the instrument each sound is sent as, on any device, Ableton Live included: *General MIDI* (a General
  MIDI synth, Live's own kits), the MPC's, Live's Impulse, or **My map**. Choose both in the clip's bar (Layout, Map);
  the defaults, and My map, are under **Settings → Drums**. My map is a piano, upright as in a piano roll: beside each
  key, the drum voice it plays. Load a **preset** and change single keys. Impulse's slots start empty, since each kit
  holds other sounds: tell Claude what they are (*"Slot 1 is a muted conga, slot 2 a conga"*), or choose them on the
  page. Click a key or a pad to hear it. A sound on no key is sent on its own General MIDI note when no other sound is
  there, else not at all. Your own layouts and map presets are JSON files in `%APPDATA%\ostinato\`:
  `drumlayouts.json` and `drummaps.json` (the same layout as the shipped ones in `defaults/`).
- **Any other MIDI output**, such as a synth, a DAW or a loopback port: choose it under **Settings → Virtual device** (there while it is in use). The
  melodic tracks play on MIDI channels 1, 2, 3 ... (skipping 10), the drum tracks on channel 10; for more than 15
  melodic tracks, add **more outputs** (the next tracks play there).
- **External sound** (a DAW's instruments, an MPC, a hardware synth): set **sound** to *external* and choose the
  **output**. Then only notes are sent, with no General MIDI program changes. The drum tracks play on the **drum
  channel** you set, the melodic tracks on the others in order. Which key each drum sound is sent as is the drum
  track's **drum map** (see *Drum tracks: layouts and maps* below). Level and pan are
  left to the instrument's mixer; turn on **mix cc** to send them as CC 7 and 10. The sounds are chosen on the instrument.
- **External clock**: set **clock** to *external* and choose the **clock input**. Ostinato then follows that input's
  MIDI clock, start, stop and song position, and the playback is started and stopped there. **latency ms** sends the
  notes that much early, so they sound together with the DAW's own tracks.
- **Ableton Live** (Windows, with [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html)): set output and
  clock input to *loopMIDI Port*. In Live, set each MIDI track's input to *loopMIDI Port* on its channel, with
  monitoring *In*. For the clock, open Preferences → Link, Tempo & MIDI and turn on **Sync** for the *loopMIDI Port*
  output.
- Without a synth, everything works silently.

---

## Things to ask Claude

| | |
| --- | --- |
| **Device** | *"Use the virtual device."* · *"Set the key to A minor."* |
| **Look** | *"What's on the device right now?"* · *"Show track 1 as a staff."* · *"Which scale is track 2 in, and which notes fit?"* |
| **Write** | *"Write C4 E4 G4 C5 as quarter notes on track 1."* · *"Put this MIDI file on track 3."* · *"Write a four-on-the-floor beat with offbeat hats on track 4."* |
| **Meter** | *"Write a waltz on track 1."* · *"Track 2 is in 6/8."* · *"Make track 3 a 7/8 loop of 14 steps."* |
| **Edit** | *"Clear track 2."* · *"Remove every A3 from track 1."* · *"Undo that."* |
| **Vary** | *"Make a variation of track 1 with melodic_swapper."* · *"Spice up the drums a little."* |
| **Sound** | *"Which sounds can track 3 have?"* · *"Give track 3 the marimba."* |
| **Mix** | *"Turn track 2 down 3 dB and pan it 30% left."* · *"Mute track 4."* · *"Start playing."* / *"Stop."* · *"Set the tempo to 124."* |
| **Keep** | *"Save this as 'verse idea'."* · *"Which states have I saved?"* · *"Load 'verse idea' and tell me what's different."* · *"Put back only the drums from it."* |

---

## Troubleshooting

**The virtual device is silent.** The page's header says which MIDI output it plays on; *no sound output* means no synth
was found (see [Sound](#sound)). *"Another program may be using it"*: the Microsoft synth takes one
program at a time; close the other one, or choose another output in the settings.

**The staff has the wrong bars.** Choose the track's time signature: *auto* only knows the pattern's length.

**Claude doesn't show the newest tools.** Restart Claude once after the device server first starts, or after an
update.

**"Failed to canonicalize script path"** after moving or renaming the folder: run `uv sync --reinstall` once.

---

## More

- [README_TECHNICAL.md](README_TECHNICAL.md): how it is built, every tool, the file formats, the virtual device, and
  how to add a device.
- [ALGORITHMS.md](ALGORITHMS.md): the generative algorithms and all their settings.

---

## License

Ostinato is free software under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-only): you may use, share
and change it, and versions you pass on stay under the same license.

Earlier versions (the tag `fm1-last`) talked to the M-VAVE FM-1 through the editor protocol of
[SLOOP](https://github.com/isod89/sloop-fm1) by Leo Kuroshita (Hügelton Instruments), also GPL-3.0-only, and parts of
them were based on SLOOP's web editor. Thank you!
