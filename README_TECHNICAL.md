# Ostinato: technical notes

Ostinato is an Ableton-inspired session player for experimenting with generative algorithms. Claude (Desktop and
Code) and a browser page read and write its music, which plays on a device. There is one today: the **virtual device**
(`virtual_gm`), a sequencer in the computer that plays on a General MIDI synth (or sends the notes to an instrument of
yours). Ostinato began as a generative backend for the M-VAVE FM-1 running SLOOP; that backend is kept in git (tag
`fm1-last`, branch `fm1`); [DeviceFM-1.md](DeviceFM-1.md) lists what went with it (and the generic parts only it used)
and how to bring a hardware device back.

Everything musical (sequences, scales and key signatures, time signatures, staffs, note import, generative algorithms,
undo, scenes) is generic; only getting things into a device is device-specific, in a **backend** that offers what it
can as **capabilities**.

## How it fits together

```
 Claude Desktop chat --stdio--> ostinato-mcp (shim) --+
 Claude Code session --stdio--> ostinato-mcp (shim) --+--HTTP 127.0.0.1:5317--> ostinato-device --pipe--> virtual-player --MIDI--> a GM synth
 browser (ostinato-device ui) ------------------------+
```

Inside `ostinato-device`:

```
 tools (generic)       ostinato_show_track, ostinato_write_notes, ostinato_generate, ostinato_start_scene ...
 ui_server (generic)   the browser page and /api/ui/*
       |               both offer only what the backend's capabilities allow; + the backend's own extra tools
 session (generic)     the active backend, undo (Sequence snapshots), change log, generative engine, saved states,
       |               time signatures
 music (generic)       Sequence model, scales, keys and spelling, meters, text views, staffs, JSON / MIDI in, fitting
       |               to a device's limits, generative algorithms
 backends              virtual_gm (the virtual device: standalone); later: others (hardware, a DAW)
```

- **`ostinato-device`** is the device server: the only program that talks to the device. You start it yourself and
  it runs until you stop it. It starts the virtual device with a session (`DeviceManager`); `ostinato_disconnect`
  (Close on the page, the tray) closes it, `ostinato_connect` (Start) starts it again. It serves the tools over MCP at
  `http://127.0.0.1:5317/mcp` and the browser page, on this computer only; every request needs the token it writes
  to `device.json` in the setup folder at start (Host and Origin are checked too, so web pages cannot reach it). A
  new token is made at every start.
- **`ostinato-mcp`** is what Claude starts: a stdio shim that knows nothing about devices. It gets the tools from the
  device server (and shows the list it saved last, `tools.json`, while it is not running), forwards each call, and
  tells Claude when the list changes. Claude Code does not refresh a running session's tools on that notice (tested):
  after the very first start of `ostinato-device` or after an update that adds tools, restart Claude once. With the
  device closed its tools are offered already (each says how to start it), so starting it needs no restart.

## The generic model (`ostinato/model.py`)

- **Sequence**: a list of events, not a grid. An event has a start and a length in beats, one or more notes (pitch,
  velocity, level ghost/soft/normal/hard, ratchet), accent, slide, muted, a timing offset, and `extras`: the
  backend's own per-event data (e.g. a step sequencer's fill conditions or parameter locks), carried through untouched. A step sequencer
  reports an optional **Grid** (step length, number of steps). Kind: melodic, chords, drums; drum notes are General
  MIDI voices (36 kick, 38 snare, 42 closed hat...), mapped by each backend to its own sounds.
- **Meter**: a time signature (bar and beat lengths; 6/8, 9/8 and 12/8 have dotted-quarter beats), attached to each
  Sequence the session reads (below). It is not part of the notes: two Sequences compare equal whatever theirs.
- **TrackInfo** (how many tracks and which kind: the backend says), **Key** (root, generic scale name),
  **WriteLimits** (what a writer takes: step lengths, steps, notes at once, which articulations), **WriteReport**,
  **MixValue** (a level or pan on the device's own scale, with its text and, for a level in dB, where 0 dB is and dB
  per unit), **DeviceEvent**.

## Keys and key signatures (`ostinato/music/scales.py`)

The keys are Ostinato's, whatever device plays the tracks (`ostinato/keys.py`, kept in the project; a project without
keys of its own starts from the `keys.json` of before): the **project's key** (`ostinato_set_key` without a track, the
Key in the page's main menu, ☰ in the header; default C major), which every melodic clip has unless it has a **key of its own** (`Clip.key`:
`ostinato_set_key` with a track sets the clip it plays, the page's Edit view any clip). A track's key is the one in
force: its playing clip's own, else the project's (`Session._key_in_force`). Tracks had keys of their own before: a
project of then gives them to the track's clips without one (`Project.track_keys_to_clips`). Sixteen scales, chromatic
(no key) included.

A track's key decides:

- the **key signature** and the spelling of a staff (the scales with a major / minor / modal signature; whole tone, diminished
  and chromatic have none), accidentals as a score has them, and note names everywhere else;
- the notes the algorithms choose from (`scale_source`), and what `ostinato_scales` calls outside the scale.

Notes already written do not change with the key. Drum tracks have none.

## Time signatures (`ostinato/music/meter.py`, `session.py`)

The sequencers do not know them, so they are Ostinato's, a setting per track: **auto** or fixed (2/4 to 7/4, 3/8, 6/8,
7/8, 9/8, 12/8), kept in `signatures.json` per kind of device and in saved states (applied with the notes).

- **auto** goes by the length in beats, not in steps (12 triplet steps are four beats): whole threes are 3/4, whole
  fours 4/4; a length that is both (12 beats) follows the other tracks when they agree, else it is 3/4; any other is
  4/4 with an incomplete last bar. 6/8 is as long as 3/4, so it is never guessed.
- **Used by** staffs (bars, beams, rests, ties over the beat), the piano roll's bar lines, the text views' groups and
  rows, the length of a cleared pattern, and writing: `ostinato_write_notes` rounds up to whole bars of a fixed
  signature, with auto to whole beats. A MIDI file's signature is taken over when the track's is auto.
- **A score of several tracks** shares its bars: equally long ones (3/4 with 6/8) keep their own signature, else the
  score is in the one most tracks have, and its caption says so.

`Session.set_length` changes a pattern's steps and step length through the writer (undoable; the notes stay on their
steps, those past the new end go).

## Backends and capabilities (`ostinato/backends/base.py`)

A backend implements only what it can; the levels above check and degrade (no instrument name: a staff without part
names; no key: no key signature, sharps; no writer: no writing tools; no transport: no play button).

| Capability | Interface | What it gives | Virtual device |
| --- | --- | --- | --- |
| `connection` | Connection | connect / disconnect / status / overview (always) | yes (its process) |
| `tracks` | Tracks | the tracks and their kind | any number (`set_track_kinds`) |
| `writer` | SequenceWriter | write a track's Sequence within the device's WriteLimits | yes (Sequences as they are) |
| `instruments` | InstrumentInfo | a track's sound name | GM sound, drum kit |
| `tempo` | TempoInfo | tempo | yes |
| `tempo_control` | TempoControl | set the tempo, within the device's range | whole BPM, 40..240 |
| `changes` | ChangeFeed | notices of edits made on the device | its process or output failing |
| `mixer` | TrackMixer | a track's mute, level and pan (as MixValues); optional solo (`soloed`, `set_soloed`) | yes (dB on every track) |
| `sounds` | SoundSelector | the sounds a track can take, grouped (e.g. by engine); set one by name | 128 GM sounds, 8 GS kits |
| `transport` | TransportControl | play / stop / toggle, and whether it plays | yes |

**Tracks on a device.** A sequence has 1 to 256 tracks (`model.MAX_TRACKS`), melodic or
drums in any order; an empty one has one melodic track. They are added at the end and removed anywhere (+ Track and
a track's ⋯ menu on the Session tab, `ostinato_add_track` / `ostinato_remove_track`): the tracks after a removed one
move up one, with their undo, time signatures, keys and grooves (pool assignments, push / lay back, the tracks "one
groove" plays on); not the last track. A track moves to another place the same way
(Move left / right in a track's ⋯ menu on the Session tab, `ostinato_move_track`; `project.moved_to`): the ones between move one place, with all that is
theirs (the algorithm choices and the active track too). The device is given the tracks' kinds
(`set_track_kinds`) before the sequence is pushed, and plays each track on its own number; until then a track it does
not have (or has of the other kind) gets Ostinato's limits and is left out of its writes (`Session._on_device_tracks`).

Adding a backend (e.g. a DAW, or a hardware device again: see DeviceFM-1.md): a package
`ostinato/backends/<name>/` with a `Backend` subclass, added to `BACKENDS` in `ostinato/backends/__init__.py`.

## Install and run

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+ (uv provides it). `uv sync` in the checkout; again after
pulling changes. In `%APPDATA%\Claude\claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`):

```json
"mcpServers": {
  "ostinato": {
    "command": "C:\\Users\\<you>\\.local\\bin\\uv.exe",
    "args": ["--directory", "C:\\path\\to\\ostinato", "run", "ostinato-mcp"]
  }
}
```

Start the device server in a terminal (Ctrl+C stops it and closes the device):

```
uv run --directory C:\path\to\ostinato ostinato-device
```

| Command | |
| --- | --- |
| `ostinato-device` | Run the device server here |
| `ostinato-device status` / `stop` | Is it running (which backend, connected?) / stop it from anywhere |
| `ostinato-device ui` | Open the browser UI of the running device server |
| `ostinato-device --port 5318` | Another HTTP port (or `OSTINATO_HTTP_PORT`) |

Settings: `settings.json` in the setup folder (the page's Settings tab, group General): the projects folder
(`projects_folder`, `OSTINATO_PROJECTS_DIR`; empty: `Documents\Ostinato`), the staffs' names (`staff_names`), the chord names over them (`chord_symbols`), the HTTP port, how a scene or clip switches while it plays (`sequence_switch`), whether starting one starts the playback (`launch_starts_playback`) and the log level. Each can also be
set by an environment variable, which wins over the file (a command-line option wins over both): `OSTINATO_STAFF_NAMES`, `OSTINATO_CHORD_SYMBOLS`,
`OSTINATO_HTTP_PORT`, `OSTINATO_SEQUENCE_SWITCH`, `OSTINATO_LAUNCH_STARTS`, `OSTINATO_LOG`.
Only environment variables: `OSTINATO_CONFIG_DIR` (the setup folder, default
`%APPDATA%\ostinato`, elsewhere `~/.config/ostinato`).

The setup folder holds `settings.json` (the settings above), `device.json` / `device.lock` (while the device server runs), `tools.json` (its last tool
list), `generators\` (the algorithms' setups), `current_project.json` (the project in use) and one folder per backend
(`virtual_gm\device.json`: its output and key, `virtual_gm\project.json`: its patterns).

If the checkout is moved or renamed, uv's launchers in `.venv\Scripts` still point at the old path ("Failed to
canonicalize script path"): `uv sync --reinstall`, or `uv run python -m pytest` meanwhile.

## Browser UI

`ostinato-device ui` opens the device server's page in your browser. It shows:

- **Header**: the device, its sound and MIDI output, **▶ Play / ■ Stop** (with the `transport` capability), the
  tempo (a number field with the `tempo_control` capability: Enter, the arrows or leaving the field sends it, Escape
  puts it back), and **Close** for the virtual device (**Start** after Close, **Restart** if its process ended).
- **Session** (the first tab, `ui/grid.js`, its parts in `ui/clip.js`): the grid of clips (below, *The grid*); under it
  each track's mix: **M** (mute; orange while muted), **S** (solo, where the device has it, so far the virtual device:
  exclusive, Shift- or Ctrl-click adds; the others keep their mute; soloing a muted track unmutes it; yellow while
  soloed), **R** (the active track, which the controllers' knobs work on), **Level** and **Pan** sliders (folded away
  with "Level, pan"; sent when let go; double-click Pan to centre it); the sound menu in a column's header (presets
  grouped by engine; kits on a drum track), ⋯ (delete, move left / right). Under it the **Edit view** of a clip of the
  active track (the one it plays, or the one chosen with Edit / Shift-click): the pattern's **steps**, **step length**
  and **time signature**, the clip's key (the project's or its own), **Steps** / **Staff**; one line with **Apply**,
  the algorithm (grouped into *Create*, which replaces the notes, and *Vary*), the options it `asks` for (as they last
  ran on the track, kept by the browser per track and algorithm; else the Settings tab's), **Undo**, **Clear** (asks
  first), **Save as default**; under it the plan of a run; then the notes as a step roll (or a drum grid: all the rows of the track's drum layout, kick
  at the bottom, then any other sound the pattern uses) or a
  staff, live: writes from Claude, a controller and generative runs show up within a second.
- **Settings**: a form for every setup (Ostinato's, the algorithms, the controllers, the backend's own: the virtual
  device's sound, clock and drum keys), generated from the defaults files and their `_ui` hints (`ui/form.js`, which
  the algorithm area shares; a choice `"@name"` offers the names in the setup's table `name`; `show_if`:
`{"path": {"other path": value}}` shows a setting only with that value, e.g. a custom text with "custom"). Every change is saved
  at once (typing: after a pause) to your file in the setup folder (checked: a bad value falls back to its default, and
  the card says so; the form is drawn again only when the server changed a value); **Reset to defaults** removes it.
- **Activity**: the change log (writes, runs, undos, sounds, mix, states, time signatures, play / stop, tempo, connection,
  changes of device).

The page is for this computer only. The server listens on 127.0.0.1 and checks the `Host` header (against DNS
rebinding). `ostinato-device ui` opens `/ui/login?key=<token>` (the token from `device.json`), which sets an
HttpOnly, SameSite=Strict cookie; the page and `/api/ui/*` need that cookie (or the bearer token), and every write
also needs the `X-Ostinato: 1` header and a same-origin `Origin`. The shim's routes (`/mcp`, `/api/status`...)
accept the bearer token only. After a restart of the device server the token changes: `ostinato-device ui` again.

## Tools

All named `ostinato_*`; tracks are numbered from 1, notes with 60 = C4.

| Tool | Needs | What it does |
| --- | --- | --- |
| `ostinato_status`, `ostinato_connect`, `ostinato_disconnect`, `ostinato_list_midi_ports` | (the device server) | Status and overview (incl. playback); start / close the device; MIDI ports |
| `ostinato_drum_kit` | a drum track | Its drum layout (rows, the sequencer's sounds) and drum map (keys sent); the ones there are |
| `ostinato_drum_map` | - | My map: read, load a preset, give keys (by note, name or label such as "Slot 1") their voices |
| `ostinato_show_track`, `ostinato_show_all_tracks` | - | Text: `grid`, `list` (every detail), `roll` (piano roll); drums as a voice x step grid |
| `ostinato_show_staff`, `ostinato_export_musicxml` | - | Notation as an image, with key and time signatures and the names of written chords (Am, G7, Ab/C; `chord_symbols`); the same score as MusicXML, the names as `<harmony>` chord symbols |
| `ostinato_track_data` | - | A track's Sequence as structured data |
| `ostinato_changes` | - | The change log |
| `ostinato_scales`, `ostinato_set_key` | - | Key (the project's, or the playing clip's own), scale notes, notes outside the scale; the scales; set the project's key or a playing clip's own |
| `ostinato_mute_track` | mixer | Mute or unmute one track (its notes stay) |
| `ostinato_set_level` | mixer | Level (`-12dB`, `75%`, `off`, a number; `relative` for `+3dB` / `-10%`) and pan (`center`, `L30`, `R50`, `-30%`); without values: the mix of every track |
| `ostinato_instruments`, `ostinato_set_instrument` | sounds | The sounds a track can take (by engine; kits on drums); set one by name (`RHODES`, `DIGITAL / RHODES`, `909`), with suggestions for near misses |
| `ostinato_play` | transport | `play`, `stop`, `toggle` (as PLAY), `status` |
| `ostinato_set_tempo` | tempo_control | The tempo in BPM (`relative` for `+5` / `-10`); without a value: the tempo and its range |
| `ostinato_set_signature` | - | A track's time signature (`auto`, `3/4`, `6/8`...); without one: every track's |
| `ostinato_set_length` | writer | The pattern's steps and / or step length |
| `ostinato_write_notes`, `ostinato_write_midi` | writer | JSON notes / a .mid file onto a track, fitted to the device's limits (what was adapted is reported) |
| `ostinato_clear_track` | writer | Remove all notes (length and step length kept, or `keep_length=false`: one bar of 1/16, of the fixed time signature or 4/4), or only one note (`note_only="A3"`) / one drum lane (`"HAT"`) |
| `ostinato_undo` | writer | Undo the last write to a track (notes: writes, clears, runs, applied states; up to 30) |
| `ostinato_generators`, `ostinato_generate` | writer | The algorithms and their setups; run one now |
| `ostinato_project`, `ostinato_open_project`, `ostinato_new_project` | - | The project in use (its tracks' clips, its scenes), other projects: see below |
| `ostinato_save_project_as` | - | The project in use as a new project (in use from then on): all of it, or only some scenes, with their clips; tracks with no clip in them go |
| `ostinato_new_scene`, `ostinato_rename_scene`, `ostinato_move_scene` | - | A new scene (new empty clips, started; or `empty`: it stops every track, not started), its name, its place (the grid's rows; a controller's scene buttons 1-8) |
| `ostinato_scene_clip` | - | A cell of the grid: the clip a scene has in a track (new, clear, paste, delete) |
| `ostinato_add_track`, `ostinato_remove_track` | - | A track added at the end (melodic or drums), or removed (the ones after it move up one): see Backends, tracks on a device |
| `ostinato_move_track` | - | A track moved to another place (e.g. the drums from 3 to 4); the ones between move one place |
| `ostinato_clips` | - | A track's clips: list, play, stop, new, duplicate, rename, delete, move |
| `ostinato_save_scene`, `ostinato_list_scenes`, `ostinato_start_scene`, `ostinato_show_scene`, `ostinato_delete_scene` | - | The project's scenes: keep what plays as one, list, start, show, delete; export and import files |

A JSON note: `{"note": "E4" | 64 | ["C4","E4","G4"], "start": 1, "length": 2, "accent", "slide", "velocity",
"level", "ratchet"}`; drums `{"lane": "KICK" | GM note, ...}`; positions in steps of the track's grid or in beats
(`unit`), where the grid is chosen to hold every position (the current one, else the finest that does).

What can and cannot be undone: `ostinato_undo` restores a track's **notes** (Sequence snapshots). Sound, level, pan,
mute, play, tempo, key and time signature are not undoable: all but play and key report the previous value, so it can
be set again. Undo does not go over a restart of the device.

## Projects, tracks, clips and scenes (`ostinato/project.py`, `ostinato/projects.py`, `ostinato/states.py`)

As in Ableton's session view, a **project** has tracks (columns), and each **track** has **sequences** of its own (its
clips): patterns, each with its time signature. A track plays one of them at a time, its **active** clip, which the
Edit view (by default) and the tools edit. What is a track's own stays the same whatever it plays: its kind, sound, level, pan,
mute (and solo), its key, its groove (per-track mode) and push / lay back. A **scene** is a row: for some tracks, a
clip of each, started together (a track not in the scene goes on with what it plays). The tempo, the project's key,
and the grooves (the one groove, the pool) are the project's.
Tracks and clips have fixed ids (scenes refer to them); a track's number is its place.

The project is kept in its folder as it changes (there is no working copy, and nothing to revert to: undo per track).
A track's patterns are its **clips** (`Clip`; the code still calls the operations on them `*_sequence`), a row of
them a **scene**. The grid's scene column, `ostinato_start_scene` and the
controllers' "scene N" (a setup file's "sequence N" of before still works: `surfaces.base.canonical`) start scenes
(`Session.load_state`).

```
<projects folder>\<name>\project.json     ostinato_project 2, name, created_at, tempo, tracks [{id, track, kind,
                                           sound, sound_group, level_db, pan, muted, active, sequences [{id, name,
                                           signature, seq}]}], scenes [{name, slots {track id: clip id}, note}],
                                           scene (started last), grooves, keys, song, next_id
<setup folder>\current_project.json      {"project": "<name>"}
```

The projects folder is `Documents\Ostinato` (the setting `projects_folder`, or `OSTINATO_PROJECTS_DIR`). Until it
exists, the projects are kept in `<setup folder>\projects` and the page offers to create it, under the header (the projects then
move there). A project is deleted by deleting its folder (not from Ostinato).

- **A track's clips** (`ostinato_clips`, `Session.play_sequence` / `stop_track` / `new_track_sequence`
  ...): a track starts one of its clips by itself (while playing, at the switch; the other tracks go on), or stops
  (the device gets an empty pattern of its length; the active sequence is kept and still edited, and taking the
  device's sequence leaves it alone). New (empty, as long as the active one) or Duplicate: it becomes the active one.
  Deleting a clip empties its cell (that scene stops the track); deleting the active one stops the track. Undo is
  each sequence's own (by its id), so it survives switching.
- **The grid** (the Session tab, the page's first, `ui/grid.js`, its parts in `ui/clip.js`; `Session.cell`, the page's `project/cell` and `project/empty_sequence`):
  tracks as columns, scenes as rows, 8 × 8 at a time, a scene's start button on the right. The page calls a track's
  sequence (`Clip`) a **clip**, as the tools and their texts do (`ostinato_scene_clip` for a cell). A cell is a scene's slot
  in a track (`Project.slot` / `set_slot`). The grid is **positional**, as in Ableton: every scene has a cell for
  every track, holding a clip (filled: it has notes; outlined: empty) or `null` (empty: the scene stops the track),
  and each clip is in exactly one cell. `Project.normalize()` keeps it so (on loading, saving, and after the
  operations that move rows): a clip two scenes shared gets a copy, a missing slot (a project of before: "leave the
  track as it is") becomes `null`, a clip in no cell goes into a free one (`Project.place`: the current scene's,
  the next free one below, above, else a new row), and `t.clips` is kept in row order. The notes of that
  conversion go to the log. New and duplicated clips go through `place`; moving a clip (`move_sequence`) swaps
  cells. Clicking a cell plays it in its track (an empty one stops the track). Its menu: play, copy, paste (into
  the cell's clip, in place; a drum track's only into a drum track), Edit (only in the active track's column: the clip goes
  into the Edit view under the grid, which otherwise shows the clip the active track plays; `Session.on_clip`
  makes a clip the track's active one for a call, without pushing it to the device; the page's routes take
  `clip`, Clear too), clear, rename, delete; an empty cell: new, paste. Clear and paste get the clip's own undo
  entry (`Session._set_clip`). The row under the last scene takes new / paste too (`Session.cell(None, ...)`): it
  becomes a new scene. `project_info` gives the grid: `tracks[].clips` (id, name, notes, steps, `row`, `key`,
  `undo`) and `scenes[].slots` (track -> clip id, or null). A clip may have a key of its own (`Clip.key`; the
  page's `clip_key` route), in force while it plays.
- **Start a scene** (`ostinato_start_scene`, the Scene dropdown, the grid's scene column): its clips become their tracks'
  active ones (a stop slot stops the track); sounds, mix, tempo, keys, grooves stay.
- **Save** (`ostinato_save_scene`): no name: nothing to do when the tracks play the current scene's clips, else
  what they play is kept as a new scene; a name, "save as" (`Project.capture`): copies of the clips they play, as a
  new row under the current one (or, with overwrite, in place of that scene's clips), which they play (and the
  tools edit) from now on; a `.json`
  path: an **export** of the whole project (`ostinato_state` 3: `project`, `keys`, `made_with`), anywhere.
- **Open a file** (a path): what it plays (an export's current scene, or a sequence file of before, `ostinato_state`
  2 or 1) is taken into the project as a new scene: its track i into track i where it is of the same kind (else a new
  track with its sound and mix); a pattern a track has already is that sequence.
- **Save the project as** (`ostinato_save_project_as`, the page's Save as…; `Session.save_project_as`): a copy of
  the project under a new name, which is then in use (the one left is saved as it is). With scenes: only those stay
  (`Project.keep_only`), with their clips; the tracks with no clip in them are then removed (`Session.remove_track`: their keys, grooves, device places follow).
- **New scene** (`ostinato_new_scene`): a new, empty clip in every track, started (`empty`: none, it stops every track, not started). **Delete**: the scene, and its
  clips (a track playing one stops; a track's only clip stays, in another row); the current one starts the one next
  to it first.
- **New project** (`ostinato_new_project`): one melodic track with a piano, one scene, no key (a drum track added
  later gets the standard kit).
- The first time, the sequences saved before there were projects (`<setup folder>\states\`) become the project
  **Demo**; with none, the first project is **Project 1** (what Ostinato held then, if anything).

**Projects of before** (a folder of sequences, `project.json` `ostinato_project` 1 with their order and the current
one; and Ostinato's working copy of the current one, `<setup folder>\project.json`) become projects of now when they
are first read (`projects.convert`): each sequence a scene, in their order; track i of each the project's track i
(another kind at that place: a track of its own); the same pattern in several sequences, one sequence of the track. The
tracks' sounds and mix, the tempo, keys and grooves are the current sequence's (in the project in use, the working
copy's: the edits not kept yet); what the other sequences had otherwise is listed in `converted.txt` and in the log. The
`sequences\` folder is kept as `sequences.old\`, the working copy as `project.json.old`.

## Generative algorithms (`ostinato/generative/`)

One module per algorithm (a `Generator` with `@register`) and its defaults in `generative/defaults/<name>.json`, also
the schema. Your setup: `%APPDATA%\ostinato\generators\<name>.json` (`ostinato_generators create_config` writes it):
a missing or broken file means the defaults, a wrong value its default, and the tools say which. A setting whose
`_ui.choices` include `"#track"` also takes a track number (`setup._track_paths`). All parameters:
[ALGORITHMS.md](ALGORITHMS.md).

A run gets a `GenContext`: a copy of the track's sequence (with its meter), the track's key and every track's (to
borrow one), a random generator, the intensity, `max_notes` (what the device can start together) and `max_steps`
(how long a pattern can be), and `tracks`: the other tracks' patterns, each read (a copy) only when the algorithm
asks for it (`engine.OtherTracks`), and `origin`: the track before the first of this series of runs of the algorithm
(`engine._origin`: a series goes on while the track is as its start or one of its runs left it, so an undo stays in
it; an edit or another algorithm starts a new one), to vary the original rather than the last result. `asks` names the few settings the page asks for before each run (`/api/ui/state` gives
them with each algorithm; the panel reads the setup from `GET /api/ui/setups/generators:<name>` and sends its choices
as the run's `options`, over the setup); the rest stay in the Settings tab.

For any algorithm, `base.py` has:
- `plan(ctx)`: what a run would do, before it: `{"text", "fits", "lengths": [{"steps", "text"}]}` or `{"error"}`.
  `engine.preview` gives it (`POST /api/ui/track/<n>/preview`, `ostinato_generate preview`). The panel shows it as
  the options change and offers the `lengths` when the pattern does not fit.
- `fit_lengths(steps, cycle, ...)`: does a pattern hold whole passes of `cycle` steps, and which lengths nearest it
  would (whole passes, or `others`: lengths that suit another way, labelled), within `max_steps`.
  `pattern_size` says a length as steps and bars.
- `table_choice(cfg, key, table)`: a setting that names an entry of a table, or `"custom"` for the setting `custom`
  (the form shows that one only then: `_ui.show_if`).

`engine.run_once(..., steps=n)` (the generate route's `steps`, `ostinato_generate steps`) first sets the pattern's
length (same step length; notes past the end left out), then runs, in one write: one undo. An "auto" time signature
the new length would change is fixed to the one the run counted in.

**melodic_swapper** varies the line, keeping its rhythm. How many notes: a Gaussian draw (`changes.mean`, times
`1 + intensity_gain x (intensity - 1)`, width `variance`, cut off below `changes.min`), at most `changes.max_fraction` of the notes.
Which: drawn without replacement, weighted by place in the pattern, bar or phrase (`positions`: start / middle / end)
times metric place (`metric`), pulled towards those drawn by `clustering`. Into what: one constrained Markov chain
(`music/markov.py`) over the whole line, rotated to start and end on a note that stays (the loop): kept notes fixed
(phi one-hot), changed ones any pitch of the range but the old, weighted by fit (`weights`: chord tone of `harmony`,
else of the key's tonic triad; scale tone on / off the beat) and a Gaussian around the old pitch (`closeness`). The
transitions (unnormalised factors: the backward pass samples in proportion to their product with phi) weigh the
interval by `style` mixed with the line's own interval histogram (`self_similarity`), the original's direction
(`keep_contour`), `max_leap`, and a note outside the key as a chromatic approach to a target of the next chord
(`approach`) or `weights.outside`. Unsatisfiable: `max_leap` and `keep_contour` are loosened, then the changed note
nearest the failure is kept, until it samples. `vary_from` "original" starts from `GenContext.origin` (when its rhythm
is still the track's). Chords: the top note, or `parallel` (the others by as many scale steps), or `skip`.

**rhythmic_swapper** varies the rhythm, keeping the pitches in their order. Counting and placing are shared with
melodic_swapper (`generative/variation.py`: the cut-off Gaussian count, position and metric weights, clustering). The
places are drawn in order; each gets one operation (shift, trade, syncopate, gap, split, merge, absorb) drawn by
`style` x `operations` x `density` among those that fit (anchors, `min_length`, no overlap, the grid, the pattern's
length, `keep_phrase_ends`, `keep_count`); a place where none fits passes to the next drawn. It and melodic_swapper
chain: another algorithm starts a new series, so each varies the other's last result. `amount` counts on the notes
instead of `changes`; `push` sets syncopate's anticipation (an eighth or a sixteenth, held or short); `density`
"sparser" weights gap and allows absorb, cuts notes short and never fills a rest.

**rhythm_reshaper** draws a new onset set on sixteenths per bar (or two bars, repeated; or every bar) by slot weights
(beat, "e", "and", "a", tilted by `syncopation`), each onset taking the event sounding there in the line it started
from (`GenContext.origin`), a push the next beat's; lengths short / mixed / held, ghost repeats. A coarser grid goes
to 1/16 when `max_steps` allows (the engine writes the new length).

**drum_beat** (drums) replaces the pattern with a preset beat (four on the floor, straight 8ths, disco, funk, bossa nova, samba, salsa..., and the user's own: a clip's beat saved as a preset, `POST /api/ui/track/{n}/drum_preset`), repeated to fill the pattern. Its old name `initialize_fotf` is an alias (`generative.ALIASES`).

**chord_progression** replaces a sequence with a progression of roman numerals (`parse`) on the tonic of the track's
key: each chord's tones by `voicing` (trimmed to `max_notes`), every close-position placement in the register
(`candidates`), and either the one nearest the register's middle or, smooth, the path with the least voice movement
around the loop plus a pull towards the middle (`lead`: a shortest path over the chords for each first placement).
The chord length is the longest of bars, half notes, beats, eighths and a step that fits the whole progression.

**bass_line** reuses chord_melody's chords and key (a helper instance) and the same chain, with a bass's weights:
per note its place (a chord change, a strong or weak beat, an approach: the note within a beat before a change, weighed
by its distance to the next root) and role (root, fifth, third, seventh, scale, outside), per style a table of moves;
transitions are per position (`ConstrainedChain` takes a function): into a change after an approach the steps onto
the root are favoured, walking leans each chord's line up or down. Its rhythm: the style's pattern, or
`music/align.py` on the chords' track or a drum track's kick.

**chord_melody** writes a melody over the chords of another track (`harmony`: auto, a track, or a progression
through chord_progression on a blank copy). `music/harmony.py` names the chord sounding at each step
(`chords_by_step`: templates, the bass preferred; rests and single notes carry the last chord; the pattern loops).
The rhythm comes first (keep / quarters / eighths / mixed / follow: `music/align.py`, also behind **rhythm_align**:
the guide track's note starts, looped and scored by their place in the bar, pushes, accents, length and chord changes;
the best of each bar shared as anchors, extra notes on its other hits or in its rests), then a constrained Markov chain (`music/markov.py`,
after Pachet, Roy & Barbieri 2011) over the key's notes in the register: transitions are interval weights by `style`
(tempered by `variety`), each position's weights how a note fits its chord and beat, with hard constraints (the
first note a chord tone, the ending). The backward pass makes sampling exact and dead-end free; `best` is the
Viterbi path; `Unsatisfiable` names the earliest position no melody can fill. `plan` gives the harmony's length to
`fit_lengths` when it comes from a track.
`repeat_part` (a subclass of `chord_melody`, the same chords and key) copies a part's rhythm to another place: `adapt` maps each note's role on its chord (the chord
function, or scale steps from the nearest chord tone) onto the chord there; the chain's phi is a Gaussian around those
goals (hard at fidelity 1) times the fit weights to the power 1 - fidelity, its per-position transitions a Gaussian
around the original's intervals.

**transpose** adds `semitones` (-12..12) to every note, folding by octaves into 0..127; everything else stays.

**art_mutate, art_spice, art_dice** rebuild the generative functions of a well-known keyboard step sequencer
(`generative/art.py`):
- **art_mutate** changes one segment of the pattern (`probability` x a 16-step phrase; on long patterns only the B /
  C phrases, for an A-B-A-C form): `random` of its notes move by the pattern's own material (another of its notes, an
  octave, a fifth, a scale step, a swap), some change length, `polyphony` stacks thirds / fifths, `density` adds or
  removes notes. Cumulative; a longer knob turn changes more. It also rolls a new spice pattern.
- **art_spice** randomizes gate lengths, ratchets and silences by `amount` (0..1), non-destructively: it always works
  from the pattern before spice, the same amount gives the same changes, amount 0 gives the pattern back. Drums too.
- **art_dice** rolls a new spice pattern at the track's last amount; the notes stay.

## MIDI controllers (`ostinato/surfaces/`)
Control surfaces for the page's knobs and buttons.
- `params.py`: an algorithm's options before a run (its `asks`) as turnable params, by the same `_ui` rules as the
  page's form (choices, `#track`, `@table`, ranges by path or `a.*`, labels, `show_if`). Lists, tables and texts are
  left to the page. `layout`: the option at each of 16 knobs, fixed whatever the values (the algorithm's `knobs`, else
  its turnable `asks` in order; the page numbers its options by it, in groups of 4); an option `show_if` rules out
  stays at its knob with `off` saying when it would matter (a turn there only says so). A setting that may be empty (`null`) with a range gets one notch below the range: empty (the page
  shows the same notch on its slider, named by the placeholder).
- `hub.py`: `Choices` keeps per track the algorithm chosen and, per algorithm, the options set for it, and the active
  track (one at a time), in `<setup folder>/choices.json`. The page reads them from `/api/ui/state` (`tracks[].selection`,
  `active_track`) and writes them with `POST /api/ui/track/{t}/selection` and `/active`; Apply from the page keeps
  its options there too. `Hub` opens the enabled controllers' ports when they appear (every 2 s), runs what they send
  one after the other on its own thread (mix turns, mute / solo / active, option turns, actions: generate, undo,
  clear, algorithm_next/prev, save_default, play, active_next/prev, bank_next/prev) and shows its `View` on them
  after each change and every half second. `OSTINATO_NO_CONTROLLERS=1` (set by the tests) keeps it off the ports.
- `base.py`: a driver is a `Setup` (`controllers/<name>.json`, in the Settings tab under Controllers) with `input` /
  `output` port patterns (parts of the names, `|` between alternatives), `receive(bytes)`, `show(view)` (send only
  what changed), `start` / `stop`. `learn_table`: the settings table (action → `"cc 1/20"` / `"note 10/36"`) that
  Learn fills (`POST /api/ui/controllers/learn {controller, action}`: the next control touched; `/api/ui/controllers`:
  state, bindings, the last messages).
- `launch_control_3.py`: Novation Launch Control 3 (programmer's guide v1.1) on its DAW port: DAW mode on start
  (`9F 0C 7F`), off on stop; both encoder rows asked to be relative (CC 77-92, 64 = still); absolute ones (CC 13-28,
  what a Launch Control 3 sent all the same) count as a step from the last value, and the encoders are sent the mix's
  value (`BF cc value`: they pick it up), so a knob never jumps. Mixer mode (CC 30 = 1): row 1 (CC 13-20) level, row 2
  pan of the bank's tracks, buttons 37-44 mute / solo / active (Function: cycles them; Shift + button: active).
  Control mode (CC 30 = 2): encoders 1-16 the active track's knobs 1-16 (an empty one dark, one out of use dim), Page up/down its algorithm
  (`algorithm_prev` / `algorithm_next`), buttons = `control_buttons`. The stationary display is triggered
  (`04 35 7F`) after its text changes, else the old text stays. Screen: the stationary display (title +
  8 names), each encoder's temporary display (title, name, value), the overlay for an action's result; LEDs by
  palette index. The side buttons' CCs are not in the guide; `side_buttons` has what a Launch Control 3 sent (ch 1):
  Function CC 66 (`buttons_cycle`), Page up/down CC 106/107 (`bank_prev` / `bank_next`), Track < > CC 103/102
  (`active_prev` / `active_next`); others are learned.
- The sequencer (`steps.py`; `Hub.steps_*`): the active track's active clip as one element per grid step (a note, a
  continuation, a pause), shared by the controllers and the page (`state.steps`; `POST /api/ui/steps/mode {on, track,
  page, page_delta}`, `/press {i, shift}`, `/turn {i, what: pitch / velocity, delta}`). Only a clip of single,
  non-overlapping notes on steps. The pitch knobs choose in the key's scale from an octave below to an octave above a
  root kept while the mode is on (the one nearest the clip's notes); a knob's turns on one note are one undo step.
  Launch Control 3: the action `sequencer` (default Shift + button 2 in Control mode, or a learned side button) puts it
  in Control mode with the buttons as the page's 8 steps (lights by level, `level_colour`; +2 its dim colour for a
  continuation), Page up/down the page; while it is on, the hub lights the step playing every `TICK_S`
  (`tick_steps`, nothing else sent). Another mode reported (CC 30) leaves it.
  A drum track is shown a lane at a time (`steps.lane`: one sound's hits, a hit sounding on into the next one cut
  there; `steps.merge` puts the edited lane back, a hit joining another sound's event at the same start and length).
  The sounds (`steps.SOUNDS`, a TR-909's order, then the clip's others) are chosen by the first upper knob
  (`Hub.steps_sound`, kept per track; `POST /api/ui/steps/sound {delta | pitch}`); the second sets all the sound's
  hits' level together (`steps.turn_lane`: the step shrinks so none passes 127 or 1; the loudest is shown,
  `sound_level`; `/turn {what: volume}`; one knob's turns one undo step); the other upper knobs do nothing.
  A level turned sets the note's level to normal, so what the knob shows is what plays.
- Sequences: the actions `sequence 1`..`sequence 8` start the project's first eight (its order) with
  `Session.load_state`, as the page's Sequence list and its buttons 1-8 do. Launch Control 3 control mode: buttons 4-8
  sequences 1-5, Shift + 4-6 sequences 6-8 (`shift_buttons`: Shift + 1 save as default, Shift + 3 clear, Shift + 7/8
  the previous / next track); green: it plays, yellow: it starts at the switch.
- `mapped.py`: any controller by its `mapping` (`pan N`, `level N`, `mute N`, `solo N`, `active N`, `algorithm`, `param N`,
  `shift`, the actions); knobs absolute or relative (`relative` 64-centred, `twos`, `sign`); `feedback` sends the
  bound buttons' lights. `mpc_one` is a preset of it (USB or "Akai Network - MIDI" ports).

## Drum layouts and maps (`drumkit.py`, `drummaps.py`)

A drum hit holds a voice, named by its General MIDI note (36 the kick). A drum track has two choices on that, kept in
the project (`TrackState.drum_layout`, `drum_map`; None: the drums settings', `DrumSetup`, `settings_dir/drums.json`):
- its **layout**: which voices it shows, in which order (the first at the bottom), each with a short name for a
  controller's screen. `defaults/drumlayouts.json` (909 kit, 808 kit, Latin) and the user's `drumlayouts.json` in the
  setup folder (adds, or replaces by name); `General MIDI (all)` is made in code. `Session.drum_rows(track)`: the
  layout's rows, then the pattern's other voices, each with the map's key and pad label. They are the page's rows
  (`layout` and `voices` in the track's data, in and out of the sequencer) and the
  sequencer's sounds in the same order (the knob goes up and down them; a row's label clicked chooses it).
- its **map**: which key each voice is sent as. The presets are `defaults/drummaps.json` (General MIDI, MPC classic and
  chromatic C1 bank A, Live Impulse with its 8 slots, which start empty; each a name, `cols`, keys in pad order with
  note, label, voice) and the user's `drummaps.json` in the setup folder (or, of before, in `virtual_gm\`). "My map"
  is the drums settings' `drum_keys` (note → voice, `drum_preset` the preset loaded: its labels and pads), edited with
  the page's `drum-keys` widget (a piano or the preset's pads; a click plays the note: `audition`) or
  `ostinato_drum_map`. The session applies the map on every write to the device and every read from it
  (`_to_dev`, `_from_dev`: `drumkit.to_device` / `from_device`), whatever the device. A voice on no key goes on its own
  note if no voice is there (so it comes back as itself), else it is not sent. A map changed: the drum tracks are sent
  again (`Session.set_drums`, `resend_drums`; `POST /api/ui/track/{n}/drums {layout, map}`; `ostinato_drum_kit`).

The drum configuration (layouts, maps with their tables voice → key and back, the drums settings) is loaded from its
files into memory (`drumkit.reload`, `drummaps.reload`): at the first use, when Ostinato changes it
(`DrumSetup.save` / `reset`), and when the settings page asks for the drums setup (`describe`: a file changed by hand
is in use from then on). A write to a drum track reads no file.

## Small changes and big ones: what the page is told

A change is either small and atomic, carried by the event that tells the page (and the controllers) about it, or a
change of the project the page reads its state for again.
- **Retouch** (`Session.retouch`, `model.retouched`): only the notes' pitch, velocity or level change; the events
  (where, how long, their marks, offsets), the grid and the number of notes stay. None of a write's checks and
  adaptations (`fit`, lengths, the groove's tracks) apply: the clip is set, sent to the device with the groove it
  plays (`_rendered`), saved half a second after the last change (`_save_soon`; `save_pending` when the device closes
  or another project is opened), and logged as `notes`. A `gesture` key makes one knob's turns one undo step. The
  sequencer's knobs are retouches (`Hub.steps_turn`; a drum sound's level: `steps.set_lane`, which keeps the events,
  unlike `merge`).
- **Sequencer state** (`Hub._steps_changed`): the sound, the page, a knob's value. Logged as `steps`; the controllers
  are shown only the sequencer (`_show_steps`: each controller sends what changed). The mode on or off, or another
  track: `choices`, everything shown again.
- **Mix** (level, pan, mute, solo): as before, the event carries the values.
- **Anything else** (a write, a step button, an algorithm, the project, tracks, the groove): the event says `other`,
  the page reads `/api/ui/state` and the tracks' notes.

The event stream (`events.py`, `/api/ui/events`) gathers what came within `GATHER_S` into one event: `mix` (the
tracks' values), `notes` ({track: {starts, notes, clip, undo}}: the retouched tracks' notes, in time order), `steps`
(`Hub.steps_state`), or `other`. The page puts `notes` into the track's data and the clip shown (`store.applyNotes`,
`retouched`; where the events are not those of the patch, it loads the track), `steps` into its state; it reads
nothing again. The sequencer's level knobs show where they are turned to at once (`StepKnob` `value`); a knob's ticks
while its change is on its way are sent together when it is back, a controller's likewise (`steps_turn_later`).

## The virtual device (`backends/virtual_gm/`)

A device inside the computer: what makes Ostinato work standalone, without hardware. It plays Ostinato's sequence as
it is: any number of tracks (as many, and of the kinds, as the sequence has: `set_track_kinds`, the player's `tracks`
command), every pattern up to 1024 steps.

- **Channels and ports** (`player.routes`): the melodic tracks take the channels other than the drum channel (10, or
  `drum_channel` with an external sound) in order, the drum tracks the drum channel; 15 melodic tracks and one drum
  track to a port. More tracks go to the next of `more_outputs` (the settings: output ports after the first), and past
  the last port they share channels from the first port on. The extra ports are opened with the first, while
  playing. An older `channels` setting (one per track of the four of before) becomes `drum_channel` (track 4's).

- **A process of its own** (`player.py`, started as `ostinato virtual-player`) holds the patterns, the clock and the
  MIDI output. In the device server's process, drawing staffs made notes up to 46 ms late. The backend talks to it in
  JSON lines over stdin / stdout (`link.py`) and keeps a mirror from the replies. The end of stdin ends it (also when
  the device server was killed): notes off, project saved. If it dies, `ostinato_connect` (Restart on the page) starts
  it again with the patterns of its file, at most a second old.
- **Playing**: each track loops over its own length, counted from the start; a changed pattern is heard at once, in its
  place; note-offs are kept apart from the pattern, so no note hangs. Levels, accents, slides (legato), ratchets and
  nudges are played. Level 0 dB is MIDI volume 100.
- **The output**: `auto` takes only a synth it knows by name (Microsoft GS Wavetable, FluidSynth, TiMidity), never
  another instrument that is plugged in. The Microsoft synth can be opened once, so it is held only while playing, and
  given back 3 s after the stop. An output that fails while playing is reported, and the clock goes on.
- **External sound** (setting `sound`): notes only, no program changes. The channels are as above (the drum channel
  is the setting `drum_channel`); the drum tracks arrive with their map's keys (the session's, below), so the
  player's own `drum_map` stays empty. Its settings' `drum_keys` of before (and an older `drum_map`) are taken over once
  by the drums settings, as My map (`DrumSetup.migrate_from_device`). CC 7/10 are sent only with `mix_cc` (off by default: a level made for General MIDI made a DAW's kit quiet). `auto` never picks an output for an external sound. The sound
  capability refuses, since sounds are chosen on the instrument.
- **External clock** (setting `clock`, `clock_input`): the player opens the input (`open_input`, clock messages only)
  and follows it. Start begins at beat 0, Continue at the last song position, and the first clock after either is
  that beat. Between clocks the beat runs on at the measured tempo (an average of the clock intervals), but never past
  the next clock. So a late clock holds the notes back, and an early one plays them at once. `latency_ms` moves the
  playhead that far ahead. Stop, or no clock for 1 s, stops it. Play from ostinato is refused, since the transport is
  the clock's, and so is setting the tempo; the measured tempo is reported as the device's tempo (`clock` events).
- **Settings** go to the player as one `config` request, at the start and whenever the page saves them (each change)
  (`setup_changed`, which `ui_server` calls on a backend that has it).
- **Starting and closing** (`device_server.DeviceManager`): `_load` starts the backend, gives it a session that
  takes over the log (and its numbering) and the loaded state, exchanges the MCP tools, then ends the old session and
  backend; `_idle` (closed) leaves the tools of a session that was never started.
- **Without a device** the tools are the virtual device's, each answering that none is connected: a client that does
  not read a changed tool list again (Claude Code) has them when the virtual device is used later.


### Switching sequences while it plays
`load_state` while the virtual device plays and is linked writes the next sequence inside `held(at, bar)`: the player's
`hold` keeps the audible part of what follows (patterns, programs, tracks, tempo) in a list, its data changes at once
(the mirror stays right); `release` sets the switch's beat from the player's own count (`Sequencer.boundary`:
"pattern" the end of the longest pattern from the origin, "bar" of the first track's meter, "beat", "now"; the
setting `sequence_switch`). The clock thread plays the old sequence up to that beat, runs the list, sets the origin
there (the patterns start from it) and re-anchors a new tempo: what sounds ends at its own time, nothing is skipped.
Level and pan sent meanwhile are heard at once and again after the switch; mutes are a track's setting (at once; they
are a track's own: a scene does not change them). Stopping before the switch does it at once. Events `cued` {at, in_s} and
`switched` reach the session (`Session.cued()`, the state's `project.cued`).

Starting a clip or a scene from the grid (`launch: true` on the page's `open_sequence` / `track_sequence` play), a
controller's scene buttons or the tools also starts the playback while nothing plays (`Session.launch_playback`; the
setting `launch_starts_playback`, `OSTINATO_LAUNCH_STARTS`): the switch is done at once, then Play (from the first
beat). Following an external clock, it says to start the playback there. The page marks a track's chosen clip ▶ only
while playing; stopped, it is outlined (it plays at Play); the header says "all tracks stopped" when it plays with
every track stopped.

A track's own sequence (`play_sequence`, a track's stop) switches only that track: `held(at, bar, tracks)` sends
`hold {tracks}` (the device's numbers), and "pattern" is then the end of that track's own pattern, counted from its
own origin (several tracks: the latest of them). The sequencer keeps an origin per track (`Sequencer.origins`,
`set_origin(beat, tracks)`): the switched track loops from the switch's beat, the others go on from theirs. A second
track held before the switch joins it; a scene held meanwhile makes it a switch of all. `position` gives `origins`
(per device track) and `switch_tracks`; `Session.playhead()` turns them into Ostinato's track numbers, and the page
(`playhead.js`, each roll's `data-track`) lights the notes sounding from each track's own origin.
## Development

```
uv run pytest                       # unit tests, the virtual device (silent), the server, the shim
```

| Path (`src/ostinato/`) | |
| --- | --- |
| `model.py` | The generic model |
| `music/` | `scales.py`, `views.py` (text), `notation.py` (staffs), `notes_io.py` (JSON / MIDI in, fit), `meter.py` (time signatures), `drums.py` (GM voices), `harmony.py` (the chord at each step, names), `markov.py` (constrained Markov chains) |
| `generative/` | `base.py`, `variation.py` (shared by the swappers), `melodic_swapper.py`, `rhythmic_swapper.py`, `rhythm_reshaper.py`, `transpose.py`, `drum_beat.py`, `chord_progression.py`, `chord_melody.py`, `art.py` (art_mutate / spice / dice), `engine.py` (runs), `defaults/` |
| `session.py`, `tools.py` | The session (undo, change log, engine, mix, sounds, playback, saved states); the generic tools by capability |
| `states.py` | Saved-state files: format, Sequence <-> JSON, list / read / write / delete |
| `setup.py`, `config.py` | JSON setups (defaults + yours, checked); the setup folder |
| `backends/base.py`, `backends/__init__.py` | The backend interface and capabilities; the known backends |
| `backends/virtual_gm/` | `player.py` (the device's process: memory, sequencer, MIDI output), `link.py` (the pipe to it), `backend.py` (capabilities, settings, states), `gm.py` (names) |
| `device_server.py`, `shim.py`, `midi.py`, `owner.py` | `ostinato-device`, `ostinato-mcp`, MIDI ports, the single-instance lock |
| `ui_server.py`, `ui/` | The browser UI: the access gate, the `/api/ui/*` routes; the page, as ES modules without a build step: `store.js` (the page's state as signals, polling, actions), `api.js`, the Preact components `header.js`, `mainmenu.js`, `grid.js` (the Session tab), `clip.js` (its parts: pattern, notes, algorithms, sound, mix...), `roll.js` (the piano roll), `playhead.js` (the notes sounding, lit in the rolls while the virtual device plays: the state's `playhead`, from the player's `position`, counted on by the page's clock between polls), `states.js` / `settings.js` / `activity.js` (build their DOM with `dom.js`), `form.js` (forms from a setup's defaults: the Settings tab, an algorithm's options), `app.js` (the start); `vendor/` holds Preact, htm and signals unmodified (versions and licenses in its README) |
| `launcher.py`, `tray.py`, `icon.py`, `claude_config.py` | The Windows bundle: one CLI for everything, the tray app, the drawn icon, Claude Desktop's config (below) |

### The Windows installer

```
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1    # -SkipInstaller: only the bundle
```

It builds in an environment of its own (`build\venv`, `uv sync --group build`), draws `build\ostinato.ico`, runs
PyInstaller (`installer\ostinato.spec`) into `dist\Ostinato\`, checks that the bundle starts, and, with
[Inno Setup 6](https://jrsoftware.org/isinfo.php) installed (`winget install JRSoftware.InnoSetup`), compiles
`installer\ostinato.iss` into `dist\Ostinato-Setup-<version>.exe`.

- **The bundle** (about 150 MB; one folder, two programs sharing Python and the libraries): `Ostinato.exe`, the tray
  app (windowed), and `ostinato-cli.exe` (console) for everything else: `ostinato-cli` runs the device server,
  `ostinato-cli mcp` is what Claude starts, `ostinato-cli ui|status|stop` as `ostinato-device`, and
  `ostinato-cli claude-config add|remove|show`. (Not `ostinato.exe`: Windows file names ignore case.) music21's
  sheet-music corpus is left out (unused, 90 MB); verovio's renamed C++ runtime (`verovio.libs`) is kept explicitly.
- **The tray app** (`tray.py`, also `ostinato-tray` in a Python install) starts the device server hidden (or uses
  one that runs), with its output in `<setup folder>\logs\device.log`; its icon's dot is green when the device is
  connected (also the virtual one), amber while it waits; the menu opens the page, starts or closes the virtual device, opens the setup folder
  or the log, and quits (stopping the device server). A second start only opens the page (a named mutex);
  `--no-open` starts without opening the page (the sign-in shortcut).
- **The installer** installs per user, without administrator rights, to `%LOCALAPPDATA%\Programs\Ostinato`: Start
  menu entry, optional sign-in start and desktop shortcut, the GPL as the license page. "Connect Ostinato to Claude
  Desktop" runs `claude-config add`: it adds `{"command": "...\\ostinato-cli.exe", "args": ["mcp"]}` as
  `mcpServers.ostinato`, keeps everything else, saves the previous file as `.bak`, refuses a file that is not valid
  JSON, and also handles the Microsoft Store build's config folder. An update first stops the running device
  server, the tray and the MCP shims that Claude runs from the install folder (Claude's Ostinato tools then stay
  disconnected until Claude Desktop is restarted). Uninstalling stops them too, removes the Claude entry only if it
  points at the installed program, and asks before deleting the setup folder (saved states, settings).
- **Not signed**: SmartScreen warns on first run ("More info", "Run anyway") until a code-signing certificate is
  used (`signtool` on both `.exe` files and the installer).

### Releases (`.github/workflows/release.yml`)

1. `uv run --no-project tools/bump_version.py patch` (or `minor`, `major`, a version; `--dry-run` only says what it
   would do; without an argument it shows the version). It sets the version in `pyproject.toml`, `src/ostinato/__init__.py`
   and `uv.lock`. Commit and push them.
2. On GitHub, create a release with the tag `v<version>` and publish it.
3. The workflow (on `windows-latest`, about 10 minutes) checks that the tag matches the version, runs the tests,
   builds with `tools\build_windows.ps1` (installing Inno Setup if the runner lacks it) and attaches
   `Ostinato-Setup-<version>.exe` and its `.sha256` to the release. A mismatched tag or a failing test stops it
   before anything is attached.

"Run workflow" on the Actions tab builds the same installer without a release and keeps it for 14 days as a
downloadable artifact: a way to try a build first. The build installs with `uv sync --frozen`: commit `uv.lock`
with any change to the dependencies.

| Tests (`tests/`) | |
| --- | --- |
| `test_music.py` | Scales and spelling, notes in, fitting to a device's limits, text views, staffs |
| `test_meter.py` | Time signatures and pattern lengths: the rule, staffs, views, writing, session, tools |
| `test_generative.py`, `test_art.py`, `test_progression.py`, `test_melody.py` | The algorithms; the session on the virtual device (undo, clear, sounds, mix) |
| `test_markov.py` | The constrained Markov chain against brute force, the harmony of a pattern, the other tracks a run reads |
| `test_virtual.py`, `test_switch.py` | The virtual device (sequencer, player, backend); starting and closing it while the server runs |
| `test_states.py` | Saved states: save, load, compare, apply whole / in part, undo |
| `test_daemon.py`, `test_owner.py`, `test_ui.py` | The device server and shim, the single-instance lock, the page's routes |
| `test_claude_config.py` | The installer's Claude Desktop config helper: adds / removes only its own entry |

## License

Copyright (C) 2026 androbi. GPL-3.0-only: the full text is in [LICENSE](LICENSE); `pyproject.toml` declares it
(`license = "GPL-3.0-only"`).

Why GPL: earlier versions had an FM-1 backend that ported the protocol section of SLOOP's `web/editor.html`
(Copyright (C) 2026 Leo Kuroshita (@kurogedelic), Hügelton Instruments, GPL-3.0-only,
[isod89/sloop-fm1](https://github.com/isod89/sloop-fm1)); that code is kept in git (tag `fm1-last`), and Ostinato
stays under the same license.

The dependencies are compatible: mcp, mido, python-rtmidi, anyio, pydantic (MIT); music21, starlette, uvicorn
(BSD-3-Clause); verovio (LGPL-3.0). M-VAVE and FM-1 are trademarks of their owners; Ostinato is not
affiliated with them.
