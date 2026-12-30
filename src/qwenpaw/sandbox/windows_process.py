# -*- coding: utf-8 -*-
"""Native Windows process handle wrapper shared by sandbox backends.

``WindowsSandboxProcess`` owns a child process handle and an optional
kill-on-close Job Object, exposing a ``subprocess.Popen``-like surface
(``poll`` / ``wait`` / ``terminate`` / ``kill``) for long-running sandboxed
processes started via ``spawn_process``.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import subprocess
from typing import Any, Optional

logger = logging.getLogger(__name__)


_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x00000102
_INFINITE = 0xFFFFFFFF


_dll_kernel32: Optional[Any] = None


def _get_kernel32():
    global _dll_kernel32
    if _dll_kernel32 is None:
        _dll_kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
        _dll_kernel32.WaitForSingleObject.argtypes = [
            ctypes.wintypes.HANDLE,
            ctypes.wintypes.DWORD,
        ]
        _dll_kernel32.WaitForSingleObject.restype = ctypes.wintypes.DWORD
        _dll_kernel32.TerminateJobObject.argtypes = [
            ctypes.wintypes.HANDLE,
            ctypes.c_uint,
        ]
        _dll_kernel32.TerminateJobObject.restype = ctypes.wintypes.BOOL
        _dll_kernel32.TerminateProcess.argtypes = [
            ctypes.wintypes.HANDLE,
            ctypes.c_uint,
        ]
        _dll_kernel32.TerminateProcess.restype = ctypes.wintypes.BOOL
        _dll_kernel32.GetExitCodeProcess.argtypes = [
            ctypes.wintypes.HANDLE,
            ctypes.POINTER(ctypes.wintypes.DWORD),
        ]
        _dll_kernel32.GetExitCodeProcess.restype = ctypes.wintypes.BOOL
        _dll_kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        _dll_kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
    return _dll_kernel32


class WindowsSandboxProcess:
    """Long-running native process with optional Windows Job ownership."""

    def __init__(
        self,
        pid: int,
        process_handle: ctypes.wintypes.HANDLE,
        job_handle: ctypes.wintypes.HANDLE | None,
    ) -> None:
        self.pid = pid
        self._process_handle = process_handle
        self._job_handle = job_handle
        self.returncode: int | None = None

    def poll(self) -> int | None:
        """Return the process exit code without blocking."""
        if self.returncode is not None:
            return self.returncode
        kernel32 = _get_kernel32()
        result = kernel32.WaitForSingleObject(self._process_handle, 0)
        if result == _WAIT_TIMEOUT:
            return None
        if result != _WAIT_OBJECT_0:
            raise OSError(
                f"WaitForSingleObject failed: error={ctypes.get_last_error()}",
            )
        return self._finish()

    def terminate(self) -> None:
        """Terminate the owned process or its complete Job Object tree."""
        if self.poll() is not None:
            return
        kernel32 = _get_kernel32()
        terminated = (
            kernel32.TerminateJobObject(self._job_handle, 1)
            if self._job_handle
            else kernel32.TerminateProcess(self._process_handle, 1)
        )
        if not terminated:
            raise OSError(
                f"Process termination failed: error={ctypes.get_last_error()}",
            )

    def kill(self) -> None:
        """Force termination using the native process ownership."""
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        """Wait for the root process and close retained Win32 handles."""
        if self.returncode is not None:
            return self.returncode
        timeout_ms = (
            _INFINITE
            if timeout is None
            else max(0, min(int(timeout * 1000), _INFINITE - 1))
        )
        kernel32 = _get_kernel32()
        result = kernel32.WaitForSingleObject(
            self._process_handle,
            timeout_ms,
        )
        if result == _WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired(
                cmd=f"Sandbox process {self.pid}",
                timeout=timeout or 0,
            )
        if result != _WAIT_OBJECT_0:
            raise OSError(
                f"WaitForSingleObject failed: error={ctypes.get_last_error()}",
            )
        return self._finish()

    def _finish(self) -> int:
        kernel32 = _get_kernel32()
        exit_code = ctypes.wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(
            self._process_handle,
            ctypes.byref(exit_code),
        ):
            raise OSError(
                f"GetExitCodeProcess failed: error={ctypes.get_last_error()}",
            )
        self.returncode = int(exit_code.value)
        if self._job_handle:
            kernel32.CloseHandle(self._job_handle)
        kernel32.CloseHandle(self._process_handle)
        self._job_handle = None
        self._process_handle = None
        return self.returncode
