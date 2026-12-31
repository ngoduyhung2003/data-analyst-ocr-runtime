"""AI Agent Bridge core (AB1.1) - offline-tested, standard library only.

Nothing in this package opens a network connection or spawns agentapi unless the
live gates in ``config.live_gate`` are all satisfied (not the case in AB1.1).
"""

__version__ = "1.1.0"
PROTOCOL_VERSION = "1.0"
