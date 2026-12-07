# The M-VAVE FM-1 (SLOOP firmware): what was removed, and how to bring it back

Up to commit `58f3e3f` ("Session view: the grid becomes the main page"), Ostinato
supported the **M-VAVE FM-1 running the SLOOP firmware** as a real device, next to
the virtual device. The branch `remove-fm1` takes it out. With it went the generic
machinery that only the FM-1 used.

That code is kept in two places:

| ref | what it is |
|---|---|
| tag `fm1-last` | `58f3e3f`, the last commit with the FM-1 in it. Use this one: a tag doesn't move. |
| branch `fm1` (local and `origin/fm1`) | the same commit, as a branch to work on |

Everything named below can be read with `git show fm1-last:<path>`. The whole removal
can be seen with `git diff fm1-last <the removal commit> -- <path>`.

The rest of this file covers:

* what Ostinato is now;
* what was removed: first the FM-1 itself, then the generic parts only it used;
* how to add the FM-1 again.

---

## 1. Ostinato as it is now

* There is **one backend**, `virtual_gm` (`src/ostinato/backends/virtual_gm/`).
  * It is the virtual device: a sequencer inside this computer.
  * It plays General MIDI sounds, or sends the notes to an external MIDI port.
* `backends/__init__.py` `BACKENDS` lists only `VirtualGmBackend`.
* `DeviceManager` (`device_server.py`) starts the virtual device at once. It has no
  scanning and no probing.
  * `ostinato_disconnect` closes the device. The project's patterns are kept.
  * `ostinato_connect` starts it again.
* The link is **one way**: Ostinato → device.
  * The session writes its sequences, tempo, mixer and sounds to the device.
  * It never reads anything back.
* Each track has a kind, and Ostinato's track *n* plays on the device's track *n*.
  * The session passes the kinds with `set_track_kinds`.
  * `Session._on_device_tracks()` lists the project tracks the device has, with a
    matching number and kind.
  * Writes, limits, the mixer and `instrument()` are limited to those tracks.
* The backend interface (`backends/base.py`) keeps:
  * `connection`, `tracks`, `writer`, `instruments`, `tempo`, `tempo_control`;
  * `changes` (play state and the like only), `mixer`, `sounds`, `transport`.

---

## 2. The FM-1 backend itself

### 2.1 The package `src/ostinato/backends/fm1_sloop/` (deleted whole)

| file | what it did |
|---|---|
| `README.md` | Notes on the FM-1 and the SLOOP editor protocol. **Read this first.** |
| `protocol.py` | The Felucca editor protocol: SysEx framing and the messages (read/write pattern, parameters, globals, the state dump). `FM1_PORT_RE` and `FM1_PORT_PREFER` say which MIDI port names to probe. |
| `link.py` | The request/response layer on top of a `Transport`: timeouts, retries, the queue, and change notifications from the device. |
| `device.py` | A cached model of the device (tracks, engines, patterns, globals), filled from the link. |
| `state.py`, `states.py` | Reading and writing the whole device state. `states.py` implemented `StateStore`, exact copies included (see 3.4). |
| `render.py` | Ostinato `Sequence` ↔ FM-1 pattern (steps, notes, lengths, velocities), and `WriteLimits` for each track. |
| `keys.py` | The FM-1's per-track root/scale parameters ↔ Ostinato `Key` (`KeyInfo`, see 3.2). |
| `controls.py`, `defaults/knob.json` | The encoders and buttons as `ControlInputs` for generative mode (see 3.6). |
| `sim.py` | An FM-1 simulator speaking the same protocol, behind `--simulate` / `OSTINATO_SIMULATE`. Tests and work without hardware used it. |
| `data/editor_mock.json` | Data captured from the firmware's web editor, for the simulator. It was made by `tools/dump_editor_mock.mjs`. |
| `backend.py` | `SloopBackend` (`name = "fm1_sloop"`). It wires the parts into the capabilities: `_Connection`, `_Tracks`, `_Reader`, `_Writer`, `_Keys`, `_Instruments`, `_Sounds`, `_Transport`, `_Tempo` (also `tempo_control`), `_Changes`, `_Parameters`, `_Mixer`, plus `states` and `controls`. It also has `probe(transport)` and `port_pattern` / `port_prefer`. |

### 2.2 Deleted tests and tools

* `tests/test_backend_sloop.py`: the backend, against the simulator.
* `tests/test_protocol.py`: the protocol encoding.
* `tests/test_sync.py`: reading back from the device, and take/send.
* `tests/test_switch.py`: this was **rewritten**, not deleted.
  * The old file tested switching between hardware and the virtual device.
  * The new one tests close and start again.
* `tools/hw_check.py`: a smoke test against a real FM-1.
* `tools/dump_editor_mock.mjs`: made `editor_mock.json`.

### 2.3 Settings removed (`defaults/settings.json`, `settings.py`)

| setting | env / CLI | what it did |
|---|---|---|
| `midi_port` | `OSTINATO_MIDI_PORT`, `--midi-port` | Probe only the MIDI ports whose name contains this text. |
| `start_virtual` | `OSTINATO_VIRTUAL`, `--virtual` | Start with the virtual device even when hardware is plugged in. |
| `auto_virtual` | `OSTINATO_AUTO_VIRTUAL`, `--no-auto-virtual` | Fall back to the virtual device when no hardware is found. |
| `sloop_select_for_desc` | `SLOOP_SELECT_FOR_DESC` | Allow briefly selecting another track to read its engine's parameter names. |
| — | `--simulate[=sloop]`, `OSTINATO_SIMULATE` | Use the simulator. |

---

## 3. Generic machinery that only the FM-1 used (also removed)

Each part below was written generically, but the FM-1 was its only user.
When the FM-1 comes back, most of it comes back with it.

### 3.1 Finding hardware (device_server.py, midi.py)

* **`midi.py`** lost three things:
  * the `Transport` protocol (send/receive SysEx and MIDI on a port pair);
  * `MidoTransport`, its implementation on mido/python-rtmidi;
  * `candidate_pairs(hint, pattern, prefer)`, which pairs in/out ports by base name and orders them.
* **`DeviceManager`** in `fm1-last`:
  * `SCAN_INTERVAL_S = 3.0` and a `_scan_loop` thread.
  * `_candidates`, `_hardware_ports` and `scan(port_hint)`.
    * `scan` tried each backend that has a `port_pattern`.
    * On each matching port pair it called `cls.probe(transport)`, which returns the firmware info.
    * On success it loaded the backend with `_load(cls, port_hint, factory, detected)`.
  * `_auto_virtual`, `_load_simulated` and `_hardware_backend`.
  * The `released` and `hardware` state flags.
  * `connect(port)` found hardware. `use_virtual()` switched to the virtual device.
    `disconnect()` released the hardware for the firmware's own editor.
  * `status_text()` reported "No device detected yet …".
  * `__init__(mcp, port_hint, simulate, virtual, auto_virtual)`, and
    `run(port, simulate, midi_port, virtual, auto_virtual)`.
* MCP tools:
  * `ostinato_use_virtual_device` was removed.
  * `ostinato_connect(port)` used to find hardware; now it only starts the virtual device.
  * The server's `INSTRUCTIONS` text described probing and switching.
* UI and tray:
  * The header had the device switcher (Switch / Release / Reconnect, and the port list).
  * The route was `/api/ui/connect`.
  * `tray.py` had the same entries.

### 3.2 Keys taken from the device (`KeyInfo`)

* `base.py`: the `KeyInfo` protocol had:
  * `params`, the parameter labels that change a key;
  * `key(track)`, `set_key(track, key)`, `describe(track)` and `offered_scales()`.
  * The backend attribute was `keys`.
* `session.py`:
  * `_push_keys(tracks)` wrote Ostinato's key to the device.
  * `take_device_keys(tracks)` took the device's key back.
  * A device `"parameter"` event on one of `keys.params` called `take_device_keys`.
* `tools.py`:
  * `ostinato_scales` listed `keys.offered_scales()`. It now lists `SC.SCALES`.
  * The status gave `keys.describe()`.

### 3.3 Reading back from the device (`SequenceReader`, two-way link)

* `base.py`: `SequenceReader.read(track, refresh)`. The backend attribute was `reader`.
* `session.py` in `fm1-last`:
  * `_on_device` and `_take_device_event`.
    * They reacted to `DeviceEvent` kinds `"sequence"` and `"parameter"` while `link == "on"`.
    * They took a pattern edited on the device into the project.
    * A global `"parameter"` event took the tempo.
  * `_take_all`, `_take_track(track)`, `_from_device(track, dev)` and `_take_old_files`.
    * They turned a device pattern into the project's sequence, keeping Ostinato's extras.
    * On the first start (`_fresh`), they took what was on the device.
  * `_device_same()`: compared device and project.
  * `send_to_device(source)` and `take_from_device(source)`: the two directions, by hand.
  * `transfer_report()`: what differs, track by track, for the Transfer tab.
* `tools.py`: `ostinato_transfer` (take / send / report).
* `tools.py`: `ostinato_refresh` (re-read the device).
* UI:
  * `ui/transfer.js`, the Transfer tab (deleted).
  * Its routes in `ui_server.py` (take, send, report).
  * Its tab in `index.html`, `app.js` and `store.js`.

### 3.4 Exact copies (`StateStore`)

* `base.py`: `StateStore` had:
  * `parts`, `capture()`, `compatible(data)` and `apply(data, tracks, parts)`;
  * `exact_supported()`, `capture_exact()` and `apply_exact(blob)`.
* `states.py`: `build(..., exact=…)` stored the device's own state dump next to the scene.
* `session.py`:
  * `save_state(name, note, overwrite, exact)`. It is now `save_state(name=None, note=None, overwrite=True)`.
  * `restore_exact(name, source)`.
* `tools.py`: the `exact` parameter of `ostinato_save_scene`.
* `ui_server.py`, `clip.js` and `grid.js`: the "exact copy" fields and badges.
* The scene duplicate route passed `exact`.

### 3.5 Device parameters (`ParameterInfo`)

* `base.py`: `ParameterInfo.parameters(track, only_changed)`. The backend attribute was `parameters`.
* `tools.py`: the `ostinato_parameters` tool.

### 3.6 Generative mode (`ControlInputs`, gestures)

In generative mode a track is "armed" with an algorithm. The FM-1's encoders and
buttons then changed that algorithm's settings while it played.

* `model.py`: `ControlEvent` (the source name, the value or press, and the time).
* `base.py`:
  * `ControlHandle` (`close()`, `warnings`).
  * `ControlInputs`, with `sources()` and `open(name, track, fn, …)`.
  * The backend attribute was `controls`.
* `generative/engine.py`:
  * `GestureSetup`;
  * `Armed`, the state of one armed track;
  * `GenerativeEngine.arm(track, algorithm, source, override, …)`, `disarm(track, restore)` and `disarm_all()`;
  * the threads that mapped gestures to settings and re-generated.
* What was kept: `OtherTracks`, `preview`, `run_once`, `_context`, `_mark` and `_origin`.
  These are used by `ostinato_generate`.
* `generative/defaults/gesture.json`: which gesture moves which setting.
* `tools.py`: `ostinato_generative_mode` (arm / disarm / status).
* UI and server:
  * `ui_server.py` had the `armed`/`controls` state and the arm/disarm routes.
  * The Arm controls were in `clip.js`, `header.js` and `style.css`.
* `ALGORITHMS.md`: the gestures section was removed.

### 3.7 Track mapping (`devicemap.py`, `Project.device_tracks`)

* `devicemap.py`:
  * `MappedBackend` wrapped a backend.
  * It mapped the project's tracks onto the device's fixed track list. The FM-1 has a
    fixed set of melodic and drum tracks.
* `project.py`: `Project.device_tracks` stored that mapping.
* Now the virtual device takes the project's track kinds (`set_track_kinds`), and the
  numbers are the same on both sides.

---

## 4. Adding the FM-1 back

A suggested order:

1. **Start from the backend.**
   * Restore the package with `git checkout fm1-last -- src/ostinato/backends/fm1_sloop`.
   * Restore its tests: `tests/test_backend_sloop.py` and `tests/test_protocol.py`.
   * Restore the tools.
   * Read `fm1_sloop/README.md`.
2. **Bring back the interfaces it needs** in `backends/base.py`.
   * Copy them from `git show fm1-last:src/ostinato/backends/base.py`.
   * Needed: `SequenceReader`, `KeyInfo`, `ParameterInfo`, `StateStore`, and later
     `ControlInputs`/`ControlHandle`.
   * Add their attributes on `Backend`: `reader`, `keys`, `parameters`, `states`, `controls`.
   * Add the class attributes `port_pattern`, `port_prefer`, `probe()` and `virtual`.
   * Add the `start(port_hint, transport_factory)` signature.
   * Optional capabilities are `None` by default, so `virtual_gm` needs no change.
3. **Bring back the MIDI transport**: `Transport`, `MidoTransport` and `candidate_pairs` in `midi.py`.
4. **Bring back finding hardware** in `DeviceManager`, from `fm1-last`'s `device_server.py`.
   * Restore scanning, probing, `_load` with a port hint, and `use_virtual`.
   * Restore the CLI options and settings from 2.3.
   * Restore the `ostinato_use_virtual_device` tool, the header's device switcher, and the tray entries.
   * Add `SloopBackend` to `BACKENDS` in `backends/__init__.py`.
5. **Track mapping.**
   * Either restore `devicemap.py` and `Project.device_tracks`,
   * or, simpler with today's code, have the FM-1 backend report its fixed track list.
     `_on_device_tracks()` then sends only the project tracks whose number and kind
     match the FM-1. That is already how writes are gated.
6. **The reverse direction (3.3)**, if wanted.
   * This is the largest piece of session code.
   * Restore `_on_device` / `_take_device_event`, `_take_track`, `_from_device`,
     `send_to_device` / `take_from_device`, `transfer_report`, `ostinato_transfer`, and the Transfer tab.
   * Today the session never expects the device to change on its own. Keep that as the
     default, and enable taking only for backends with a `reader`.
7. **Then, as needed:**
   * keys (3.2);
   * exact copies (3.4): `save_state(..., exact)`, `restore_exact`, `states.build(exact=…)`;
   * `ostinato_parameters` (3.5);
   * generative mode (3.6).
8. **Docs.** `README.md`, `README_TECHNICAL.md` and `ALGORITHMS.md` describe only the
   virtual device now. The `fm1-last` versions have the FM-1 text to take back.

`git diff fm1-last <removal commit> -- <file>`, read in reverse, is the precise recipe
for each file. Most of the session code applies again with small conflicts. The parts
that changed most since then are:

* the track handling: kinds, and `_on_device_tracks` replacing the mapping;
* `DeviceManager`, which was rewritten.
