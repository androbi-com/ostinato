# 𝄆 Ostinato

**A sequencer you can talk to, with or without hardware.** Ostinato gives you tracks of step patterns (as many as you add) that you see
as notes in your browser and shape by talking to Claude: write melodies by describing them, grow variations, choose
sounds, mix, and keep every version on your computer.

## With provided virtual midi device

**Use it on its own.** The built-in **virtual device** plays your patterns through your computer with General MIDI sounds. You need no hardware.

![Ostinato standalone in the browser: a waltz as a piano roll, and a 6/8 melody in D major on a staff](docs/virtual.png)

## With external hardware


**Or use it with a groovebox.** Today that is the **M-VAVE FM-1 running the
[SLOOP firmware](https://github.com/isod89/sloop-fm1)**, over USB. Everything musical in Ostinato is built for any device, so more can follow. Sketches move between virtual and external devices.

![Ostinato with an FM-1: first track as piano roll, second as staff](docs/ui.png)

## Interface with Claude

> *"Write a waltz in D major on track 1."*  ·  *"Show me track 2 as sheet music."*  ·
> *"Make track 2 a 6/8 vibraphone melody."*  ·  *"Take the hi-hats out of the drums."*  ·
> *"Save this as 'before the gig'."*

---

## Standalone, or with an FM-1

| | Standalone (virtual device) | FM-1 with SLOOP |
| --- | --- | --- |
| **You need** | a computer; for sound, a General MIDI synth (Windows has one) | the FM-1, connected by USB |
| **Tracks** | 3 melodic + drums, up to 64 steps each | 3 synth + drums, up to 64 steps each |
| **Sounds** | 128 General MIDI sounds, 8 drum kits | the FM-1's own presets and kits |
| **Key and scale** | the project's key, or a key per clip, set in Ostinato | the same, kept in step with each track's key on the FM-1 |
| **Time signatures** | per track | per track |
| **Staffs, writing, algorithms, undo, mix, tempo** | yes | yes |
| **Generative mode** (a knob drives an algorithm) | no: press **Apply** | yes |
| **Your patterns are kept** | on your computer, by themselves | on the FM-1 when you save the project there |
| **Saved states** | yes | yes, also as an exact copy |

With no device plugged in, Ostinato starts with the virtual device by itself. Otherwise use **Use the virtual device**
on the page, in the tray menu, or ask Claude. It never switches away from it by itself:

- **Close** leaves the virtual device; your patterns are there the next time. Closed, it does not come back by itself
  (until **Use the virtual device**).
- Plug in an FM-1, and the page offers to **switch** to it.
- A released FM-1 (e.g. for its own editor) does not bring the virtual device either.
- `ostinato-device --no-auto-virtual` (or `OSTINATO_AUTO_VIRTUAL=0`) waits for a device instead.
- **Take a sketch with you**: save a state on one, apply it on the other. The notes, time signatures, levels, pan and
  tempo go along; sounds only where both have one of that name, and the drum level not onto the FM-1.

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
  the grid). It starts in C major. Projects of before with a key per track give that key to the track's clips. With the FM-1 the keys stay in step: the FM-1's keys come over when it is read or you change them there,
  and a key you set in Ostinato is set on the FM-1 too.
- **Time signatures**: each track has its own: 2/4 to 7/4, 3/8, 6/8, 7/8, 9/8 or 12/8. *auto* goes by the pattern's length
  (12 steps of 1/16 are 3/4, 16 are 4/4); 6/8 you choose, as it is as long as 3/4. Bars, beams, rests and the roll's bar
  lines follow it.
- **Pattern length**: from 1 to 64 steps, of any step length from 2 bars down to 1/32, triplets included. Tracks of
  different lengths drift against each other as they loop.

### ✍️ Write and edit
- **Write notes** by describing them to Claude, or have it load a **MIDI file** onto a track, with its time signature.
  Ostinato fits them to what the device can play and tells you if anything had to change.
- **Clear** a whole track, every A3, or just one drum lane such as the hi-hats.
- **Undo** any of this, step by step (up to 30 steps per track).

### 🎲 Apply an algorithm
- **Start** from a known chord progression (ii-V7-I, I-V-vi-IV, a 12-bar blues... as triads, sevenths or shells,
  with smooth voice leading), a melody or a bass line (roots, root-fifth, walking, funk) over the chords of another
  track, or a four on the floor on the drums.
- **Repeat** a part of a melody you like elsewhere in the track, adapted to the chords there.
- **Vary** what is there: transpose it, swap notes within the scale, vary its rhythm (shift, syncopate, split, merge notes; the pitches stay), give it a new funky rhythm, align its rhythm with another track, mutate a phrase, add spice (gate lengths, ratchets, rests).
- **Generative mode** (FM-1) puts it on the device: turn a knob and the pattern evolves as it plays, turn it back to undo.

Choose an algorithm in a track and its area opens: the options it asks for, if any, what a run would do, and
**Apply** (change something, apply again). For a chord progression it can be your own (custom), and when the pattern's length does not suit the
progression, it offers the lengths that would. All twelve algorithms and their settings are in [ALGORITHMS.md](ALGORITHMS.md).

### 🎛️ Sound and mix
- **Choose a sound** for each track: General MIDI standalone, every factory preset on the FM-1 (153 on SLOOP 2.8, across
  12 synth engines), or a drum kit.
- Set **level** and **pan**, **mute** or **solo** tracks (solo: on the virtual device), set the **tempo**, and **start / stop** playback. You hear changes as it plays.

### 🎚️ MIDI controllers
Turn knobs instead of typing into boxes. A **Novation Launch Control 3** works as soon as it is plugged in (Ostinato puts
it into its DAW mode):
- **DAW Mixer mode**: the upper row of encoders pans eight tracks, the lower row sets their levels, the buttons mute
  them (or solo them, or pick the **active track**: one at a time, Shift + a button). The screen names the tracks.
- **DAW Control mode**: the first encoder chooses the active track's algorithm, the others set its options (the same
  ones as on the page); the buttons **Apply**, **Undo**, **Clear** (with Shift), and start **sequences** 1-5 (with
  Shift 6-8). With Shift: save the options as the default, the previous / next track.
  The screen shows each option's name and value as you turn it.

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
  its options in one line; Undo, Clear, Save as default), what a run would do and its notes. On the clip the track
  plays, a controller's knob or pad can drive the algorithm (**Arm**; Disarm, Restore).
- Under the grid, each track's solo, mute, level and pan; its instrument in the column's header. **+ Track** in the
  header after the last track adds a melodic or a drum track. New clips are
  named after the instrument ("Piano 1", "Piano 2"...).
- **+ Scene** adds an empty row to fill cell by cell; a scene's menu renames, moves or deletes it (with its clips).
- Claude works with them too: `ostinato_clips` (a track's clips), `ostinato_scene_clip` (a cell),
  `ostinato_start_scene`, `ostinato_new_scene`... A controller's buttons start scenes 1-8.

While it plays, the next clip or scene starts at the end of the pattern (a track's own: at the end of its own pattern),
without a gap: the cell or scene blinks yellow until then (or at the next bar, beat, or at once: Settings →
Ostinato). Gapless on the virtual device; a hardware device switches at once. A controller's sequence buttons 1-8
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
- On the FM-1, which has room for very few songs, an export can also keep an **exact copy** of its project, byte for
  byte, to put back later (with the song stopped).
- A project of an older version (a folder of sequences) becomes one of these the first time it is opened: each
  sequence a scene; the tracks' sounds and mix are its current sequence's (`converted.txt` in its folder lists what
  the others had otherwise; their files are kept in `sequences.old`).

### 🖥️ A page in your browser
Tracks with live step rolls and staffs, folded to their sound and mix (**S**olo, **M**ute, level, pan) or open to the key, the
pattern and the algorithms (**Apply** / Undo / Clear); the active track for a MIDI controller (click its number); the keys; play and tempo; saved states; settings for every algorithm and the sound output; and a log of everything
that happened. You can use the page without Claude. Writing particular notes is Claude's part.

---

## How it works

```mermaid
graph LR
    claude[Claude Desktop or Code] --> ostinato[Ostinato on your computer]
    browser[Your web browser] --> ostinato
    ostinato -->|standalone| virtual[Virtual device]
    virtual -->|MIDI| synth[General MIDI synth]
    ostinato -->|USB| fm1[FM-1 with SLOOP]
```

Ostinato is a small program you leave running on your computer while you make music. Claude and the browser page both talk
to it, and it works on one device at a time: the virtual one, or the FM-1, where it also notices what you change on the device
itself. Ostinato itself sends nothing anywhere else; Claude sees what its tools answer.

Standalone, every change is kept by itself. On the FM-1, changes go to its memory, as edits on the device do: to keep them, save
the project on the FM-1, or save a state in Ostinato.

---

## Install on Windows (no Python needed)

1. Download **`Ostinato-Setup-<version>.exe`** from the
   [Releases page](https://github.com/androbi-com/ostinato/releases) and run it.
2. Leave **"Connect Ostinato to Claude Desktop"** ticked if you use Claude Desktop, and choose whether Ostinato
   should start when you sign in to Windows.
3. Start **Ostinato** from the Start menu. It waits in the **tray, next to the clock**, and opens its page in your browser.
   - **Standalone**: without an FM-1 the virtual device is used by itself: **Apply** an algorithm on a track and **Play**.
   - **With an FM-1**: plug it in. The tray icon has a green dot when it is connected.
4. If you connected Claude Desktop, restart it once.

Windows may say *"Windows protected your PC"* the first time, because the installer is not signed: click
**More info**, then **Run anyway**. Uninstall from Windows' *Installed apps*: your saved states are kept unless you
choose otherwise.

---

## Quick start (from source, any system)

You need [uv](https://docs.astral.sh/uv/). An FM-1 is optional.

**1. Install**

```bash
git clone https://github.com/androbi-com/ostinato.git
cd ostinato
uv sync
```

**2. Start the device server** and leave it running (Ctrl+C stops it). Standalone:

```bash
uv run ostinato-device --virtual
```

With an FM-1 (it finds it by itself, and keeps looking every few seconds if it is not plugged in yet):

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

### Sound, standalone
- **Windows**: the built-in *Microsoft GS Wavetable Synth*, found by itself.
- **macOS, Linux**: start a General MIDI synth with a MIDI port, such as FluidSynth or TiMidity.
- **Any other MIDI output**, such as a synth, a DAW or a loopback port: choose it under **Settings → Virtual device** (there while it is in use). The
  melodic tracks play on MIDI channels 1, 2, 3 ... (skipping 10), the drum tracks on channel 10; for more than 15
  melodic tracks, add **more outputs** (the next tracks play there).
- **External sound** (a DAW's instruments, an MPC, a hardware synth): set **sound** to *external* and choose the
  **output**. Then only notes are sent, with no General MIDI program changes. The drum tracks play on the **drum
  channel** you set, the melodic tracks on the others in order. The **drum keys** are a piano, upright as in a piano roll: beside each key, the drum voice it plays (black keys
  on the left, white keys on the right). Load a **preset** and change single keys; a voice on no key is not played.
  Presets: General MIDI; MPC classic and MPC chromatic C1 (bank A, shown as the MPC's 4 x 4 pads); Live Impulse (its
  8 slots, C3-C4 in Live's names, shown in a row). Impulse's slots start empty, since each kit holds other sounds: tell
  Claude what they are (*"Slot 1 is a muted conga, slot 2 a conga"*), or choose them on the page. Click a key or a pad
  to hear it. The presets are a JSON file: to add your own, put a `drummaps.json` in `%APPDATA%\ostinato\virtual_gm\`
  (the same layout as the shipped `defaults/drummaps.json`). Level and pan are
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
| **Standalone** | *"Use the virtual device."* · *"Set the key to A minor."* · *"Switch to the FM-1."* |
| **Look** | *"What's on the device right now?"* · *"Show track 1 as a staff."* · *"Which scale is track 2 in, and which notes fit?"* |
| **Write** | *"Write C4 E4 G4 C5 as quarter notes on track 1."* · *"Put this MIDI file on track 3."* · *"Write a four-on-the-floor beat with offbeat hats on track 4."* |
| **Meter** | *"Write a waltz on track 1."* · *"Track 2 is in 6/8."* · *"Make track 3 a 7/8 loop of 14 steps."* |
| **Edit** | *"Clear track 2."* · *"Remove every A3 from track 1."* · *"Undo that."* |
| **Vary** | *"Make a variation of track 1 with melodic_swapper."* · *"Spice up the drums a little."* · FM-1: *"Arm generative mode on track 2 with the knob."* |
| **Sound** | *"Which sounds can track 3 have?"* · standalone: *"Give track 3 the marimba."* · FM-1: *"Give track 3 the Rhodes."* |
| **Mix** | *"Turn track 2 down 3 dB and pan it 30% left."* · *"Mute track 4."* · *"Start playing."* / *"Stop."* · *"Set the tempo to 124."* |
| **Keep** | *"Save this as 'verse idea'."* · *"Which states have I saved?"* · *"Load 'verse idea' and tell me what's different."* · *"Put back only the drums from it."* |

---

## Troubleshooting

**The virtual device is silent.** The page's header says which MIDI output it plays on; *no sound output* means no synth
was found (see [Sound, standalone](#sound-standalone)). *"Another program may be using it"*: the Microsoft synth takes one
program at a time; close the other one, or choose another output in the settings.

**The FM-1 is not found.** Check the USB cable and that SLOOP is running. To pick the port by name:
`uv run ostinato-device --midi-port Felucca` (any part of the port's name).

**The FM-1 is plugged in, but Ostinato stays on the virtual device.** It does not switch by itself: press **Switch to ...** in
the header, or ask Claude.

**You want to use the SLOOP web editor.** Only one program can talk to the FM-1 at a time. Press **Release** in the
page (or ask Claude to disconnect), use the editor, then **Reconnect**. Meanwhile you can use the virtual device.

**The staff has the wrong bars.** Choose the track's time signature: *auto* only knows the pattern's length.

**Claude doesn't show the newest tools.** Restart Claude once after the device server first starts, or after an
update.

**"Failed to canonicalize script path"** after moving or renaming the folder: run `uv sync --reinstall` once.

---

## More

- [README_TECHNICAL.md](README_TECHNICAL.md): how it is built, every tool, the file formats, the virtual device, the
  SLOOP protocol details, and how to add a device.
- [ALGORITHMS.md](ALGORITHMS.md): the generative algorithms and all their settings.

---

## License

Ostinato is free software under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-only): you may use, share
and change it, and versions you pass on stay under the same license.

It talks to the FM-1 through the editor protocol of [SLOOP](https://github.com/isod89/sloop-fm1) by Leo Kuroshita
(Hügelton Instruments), also GPL-3.0-only, and parts of Ostinato are based on SLOOP's web editor. Thank you!

Ostinato is an independent project. M-VAVE and FM-1 are trademarks of their respective owners, who do not endorse or
support it.
