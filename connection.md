# Connecting a device

Ostinato's project (tracks, clips, scenes) is played by a **device**. There are two:

| device | setting `device` | what it is |
| --- | --- | --- |
| the virtual device | `virtual` | a sequencer inside this computer (a process of its own, `virtual-player`): General MIDI sounds, or the notes sent to an instrument of yours |
| Ableton Live | `ableton live` | Live plays the project with its own tracks and instruments, through Ostinato's Remote Script inside Live |

The rule for both: **Ostinato connects to a device only when you ask it to**, and it never writes into
Ableton Live's set before you have confirmed it. Nothing is connected, retried or written by itself.

## 1. When the device server starts

- **No device is connected.** The device you used last (the setting `device`) is not started; it only decides which
  button the page highlights.
- **The project is empty**: "Untitled 1" (the next free "Untitled n"), one melodic track with the plainest sound
  (a piano), one scene, no key. It is not in the projects folder yet: it is written there, as a project of its own,
  the first time you change it (an edit, a tempo, a track...). Left untouched, it leaves nothing behind.
- The project you used last is not opened; the main menu offers it ("Reopen ...") once a device is connected.

The page shows *No device is connected yet* with one button per device: **Use the virtual device** and
**Connect Ableton Live…**. The tray says *No device yet: choose one on the page*; `ostinato-device status` says
*no device yet*. Claude's `ostinato_status` says no device is connected and to ask you which one to use.

Choosing a device (a button, or `ostinato_connect(device=...)`) keeps it in the settings for next time, but the next
start is again without a device.

## 2. The virtual device

Choosing it starts its process and connects to it at once (one attempt). The session then **links** it: the project
is written to it, and every change after that.

- It cannot start (e.g. its program is missing): the attempt fails and says why; the device stays closed.
- Its process ends: the device is *not running*. Ostinato does not start it again by itself: **Start** (or
  **Restart**) on the page, the tray's *Start the device*, or `ostinato_connect`.
- **Close** in the header (or `ostinato_disconnect`) closes it; the project stays as it is.

There is nothing to confirm: the virtual device holds nothing of its own; it plays what it is given.

## 3. Ableton Live

### 3.1 Connecting: one attempt, each time you ask

`Connect Ableton Live…` (or `ostinato_connect(device="ableton live")`) installs the Remote Script into Live's User
Library (when it is new or changed) and makes **one** attempt to reach it, on `127.0.0.1:<port>` (Settings, Ableton
Live: port; 9888).

- **Live is not running** (or the control surface "Ostinato" is not chosen in Live's Settings, Link, Tempo & MIDI):
  the attempt fails, the page says why and offers **Try Ableton Live again**. Ostinato does not try again by itself:
  starting Live afterwards connects nothing until you press the button (or call `ostinato_connect` again).
- **Live is used by another Ostinato** (or another program on that port): the script turns the second client away;
  the attempt says so.
- **The connection is lost** (Live quit, crashed, or Live opened another set, which starts the Remote Script anew):
  Ostinato does not connect again by itself. The page shows *Ableton Live is not ready* and **Try Ableton Live
  again**. While it is lost, changes are kept in Ostinato's project only.
- Saving Live's settings (e.g. another port) connects again only if Live is connected now.

A new Remote Script is read by Live only when Live starts: after an update, start Live again (Ostinato says
*Live runs an older Ostinato Remote Script*).

### 3.2 Connected, not linked: Ostinato waits for you

Once Live answers, Ostinato **reads** it (its MIDI tracks, the clips in the first row, tempo, the set's mark) but
**writes nothing**: no clips, no added tracks, no instruments, no mix or tempo, no playback. The link is in the state
`confirm`, and the page shows a dialog with what Live's set has. Depending on the set:

| the set | the dialog says | the buttons |
| --- | --- | --- |
| written from this project before (its mark) | *This Live set was written from the project X before* | **Connect** |
| marked as another of Ostinato's projects | *This Live set belongs to another of Ostinato's projects: Y* | **Open "Y"** (if Ostinato has it), **Write "X" into Live** |
| clips of its own in the first row, no mark | *This Live set has clips of its own in the first row* + which clips would be replaced (track, clip name, notes) | **Write "X" into Live** |
| nothing in the first row | *This Live set has nothing in the first row Ostinato uses* | **Connect** |

Every dialog also has **Use the virtual device** (Live is left alone) and **Not now** (Live stays connected, not
written to; the header's *not linked: confirm…* opens the dialog again).

Before connecting, open in Live the set you saved for the project, or start an empty one (File, New Live Set).

### 3.3 Confirming: Ostinato's project is written into the set

**Connect** / **Write "X" into Live** (or `ostinato_connect(confirm=True)`):

1. The project is kept in its folder, if it was the empty one not kept yet (the set now belongs to it).
2. The set is **marked** as the project's: `{"project", "created_at", "written_at"}` in the set itself
   (`Song.set_data("ostinato", ...)`), kept with the set when you save it in Live. An older Remote Script (before
   1.5.0) cannot mark it; the confirmation works all the same.
3. Live is **linked**: Ostinato's track n is written into the first clip slot of Live's n-th MIDI track (missing MIDI
   tracks are added, if the setting `create_tracks` is on), the sounds chosen in Ostinato are loaded, mix, tempo
   and the project's key are set (the key as Live 12's scale, Scale Mode on; "chromatic": Scale Mode off). From now
   on changes go both ways: Ostinato's to Live, and edits made in Live to those clips, mute, solo, level, pan, tempo
   and the scale back into the project. A scale Ostinato does not have (Hungarian Minor...), and Scale Mode turned
   off in Live, leave the project's key as it is; a clip's own key stays Ostinato's (Live has one scale for the set).
   Live 11 has no scales: the key stays Ostinato's. Live's other clips are left alone.
   An instrument that sounds an octave away from its notes (a bass plug-in that plays as bass is written) is moved
   by the setting `transpose` (Settings, Ableton Live: a part of its name, and the semitones, e.g. MODO BASS +12):
   Ostinato's notes go to it moved, and edits made in Live come back moved back; Ostinato keeps them as they sound.

### 3.4 When Ostinato asks again

The confirmation holds for one connection and one project. Ostinato waits for you again (state `confirm`, nothing
written) when:

- Live connects again (after a lost connection: each time you press **Try again**);
- another project is opened, or a new one made (`ostinato_open_project`, `ostinato_new_project`, the main menu): the
  set belongs to the project left. The dialog then offers to open that project again.

**Save as** keeps the link: the copy is the same work, and the set is marked as the copy's.

## 4. The link, in Ostinato's session

`Session.link` (also in the page's state as `link`):

| state | meaning |
| --- | --- |
| `on` | linked: the project is written to the device as it changes |
| `confirm` | the device is connected and holds work of its own (Ableton Live): nothing is written until the user confirms (`Session.consent()`: what it has; `confirm_link()`) |
| `waits` | not ready (not connected), or the project does not fit the device; `link_why` says why |
| `off` | the device cannot be written to |

A backend that holds work of its own offers on its `connection`: `consent(project) -> dict | None` (what it has;
`None` once confirmed or not connected), `give_consent(project)` and `withdraw_consent()`. Without these (the virtual
device) a ready device is linked at once.

## 5. For Claude (MCP tools)

- `ostinato_status`: the device and its state; while Live waits, *NOT LINKED YET* with what the set has and what
  confirming replaces.
- `ostinato_connect(device=...)`: one attempt to connect that device (kept in the settings). For Live it stops
  before writing and says what the set has.
- `ostinato_connect(confirm=True)`: only after the user agreed: writes the project into Live's set.
- `ostinato_disconnect`: closes the device; the project stays.

## 6. Where it is in the code

| what | where |
| --- | --- |
| the device server's start (no device, empty project), connect, confirm, disconnect | `src/ostinato/device_server.py` (`DeviceManager`) |
| the empty project, kept once changed | `Session(empty=True)`, `Project.unsaved` / `Project.save` (`src/ostinato/project.py`) |
| the link states, consent | `src/ostinato/session.py` (`attach`, `consent`, `confirm_link`, `_open`) |
| Live: one attempt, no retry | `src/ostinato/backends/ableton_live/link.py` (`LiveLink.connect`) |
| Live: what the set has, the mark | `src/ostinato/backends/ableton_live/backend.py` (`_Live.consent`, `give_consent`) and the Remote Script (`_cmd_mark`, `_marker`) |
| the page: device choice, Try again, the dialog | `src/ostinato/ui/clip.js` (`DeviceNotice`), `src/ostinato/ui/header.js` (`LinkDialog`) |
| tests | `tests/test_switch.py` (start), `tests/test_live.py` (Live: confirm, retry, a lost connection) |
