"""Let other programs go first while we work in the background."""

import os
import sys

_BELOW_NORMAL_PRIORITY_CLASS = 0x4000


def lower_priority() -> bool:
    """Lower the CPU priority of this process. Return False if not possible."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            return bool(kernel32.SetPriorityClass(
                kernel32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY_CLASS))
        os.nice(10)
        return True
    except OSError:
        return False
