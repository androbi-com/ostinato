"""MIDI ports, device-neutral (mido + python-rtmidi): their names, and closing a port whose device was unplugged.
(A transport to a hardware device, and finding it on the ports, were here once: see DeviceFM-1.md.)"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("ostinato.midi")

# ------------------------------------------------------------------ real MIDI ports

def _mido():
    import mido

    mido.set_backend("mido.backends.rtmidi", load=True)
    return mido


_IDX_SUFFIX = re.compile(r"\s+\d+$")


def base_name(name: str) -> str:
    """Windows rtmidi appends the port index ("My Synth 1"): strip it to pair inputs with outputs."""
    return _IDX_SUFFIX.sub("", name or "")


def list_ports() -> dict:
    mido = _mido()
    return {"inputs": mido.get_input_names(), "outputs": mido.get_output_names()}


def _never_free(port) -> None:
    """A port that could not be closed (its device was unplugged): it must not be closed again, and freeing it would.
    RtMidi (5.0, WinMM) has closed the handle by then, but its closePort returned with its lock held: a second close
    waits for that lock for ever, inside a call that holds Python's global lock: the whole program stands still.
    The extra reference keeps the object (a few KB) to the end, also while Python shuts down."""
    import ctypes

    port.closed = True  # (mido's own close() and __del__ do nothing then)
    ctypes.pythonapi.Py_IncRef(ctypes.py_object(port))
