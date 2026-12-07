"""ostinato: an Ableton-inspired session player for experimenting with generative algorithms, with Claude and in
the browser (today on a virtual device: General MIDI sounds, or the notes sent to an instrument of the user's).

ostinato-device (device_server.py) is the one process that talks to the device: it detects which backend the device needs
(ostinato.backends) and runs it with a session (ostinato.session); the generic levels (ostinato.model, ostinato.music, ostinato.generative,
ostinato.tools) work through the backend's capabilities. ostinato-mcp (shim.py) is what Claude starts: a device-independent
stdio shim that forwards to the device server.
"""
__version__ = "0.4.0"
