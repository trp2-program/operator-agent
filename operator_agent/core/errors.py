"""Failures the engine treats differently from a mistake."""


class Outage(Exception):
    """A service can't answer right now. The work waits, and nothing is decided from the gap."""
