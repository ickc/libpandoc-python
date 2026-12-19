"""What several test files share: a call's time against a bound."""

import platform
import sys

# Intel macOS's CI runners are too slow and uneven to time (Kolen,
# 2026-12-19): there only what the call returned is checked
_UNTIMED = sys.platform == "darwin" and platform.machine() == "x86_64"


def quick(took: float, bound: float) -> bool:
    """``took < bound`` (seconds), except on Intel macOS."""
    return took < bound or _UNTIMED
