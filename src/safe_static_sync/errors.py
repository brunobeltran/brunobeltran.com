"""
The base class of every exception this package raises on purpose.
"""

__all__ = ["SafeStaticSyncError"]


class SafeStaticSyncError(Exception):
    """
    A failure the user can act on, whose message says what went wrong.

    The command line prints that message alone, with no traceback, so it has to make
    sense on its own. Any other exception that escapes a command is reported as a bug.
    """
