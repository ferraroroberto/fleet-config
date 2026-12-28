"""The live process table, the tree a kill would reach, and which processes no agent may stop.

A parent id on Windows is only a number the child remembers. Once the parent has
exited the number is reused, so a walk that follows it adopts a stranger. Each
step here therefore compares a child with its *direct* parent: a child older
than the process now holding its parent id is not its child. Comparing with the
root alone is not enough (psutil's `children(recursive=True)` does that): under a
root that has run for hours, a stranger is younger than the root and still older
than the middle process that took over its parent's id.
"""

from __future__ import annotations

import ntpath
import re
import sys
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Set


class Proc(NamedTuple):
    pid: int
    ppid: int
    name: str
    created: Optional[int]  # FILETIME ticks; None when Windows refused the read
    exe: str = ""
    cmdline: str = ""


Table = Dict[int, Proc]
# Far above any real process count; it only ends a walk that never would.
SNAPSHOT_MAX = 20000

_ARGV0_RE = re.compile(r'\s*(?:"([^"]*)"|(\S+))')
_SESSION_HOST_RE = re.compile(r"launcher\.py[\"']?\s+session-host\b.*?--port[ =](\d+)", re.IGNORECASE)


def descendants(table: Table, root: int) -> Set[int]:
    """`root` and every process it really started, directly or not.

    An unreadable start time keeps the child in: the caller refuses on what the
    set holds, so a doubtful member must not be dropped.
    """
    by_parent: Dict[int, List[Proc]] = {}
    for proc in table.values():
        by_parent.setdefault(proc.ppid, []).append(proc)
    found: Set[int] = set()
    stack = [table[root]] if root in table else []
    while stack:
        parent = stack.pop()
        if parent.pid in found:
            continue
        found.add(parent.pid)
        stack.extend(child for child in by_parent.get(parent.pid, [])
                     if None in (child.created, parent.created) or child.created >= parent.created)
    return found


def children_by_id(table: Table, parent: int) -> Set[int]:
    """Every process that names `parent` as its parent id, strangers included."""
    return {proc.pid for proc in table.values() if proc.ppid == parent}


def _key(path: str) -> str:
    return path.replace("/", "\\").rstrip("\\").lower()


def _program(proc: Proc) -> str:
    """The program path as it was started.

    The command line comes first: a worktree's `.venv` is a junction to the
    primary's, and the image path Windows reports is the resolved one, which
    would make every worktree server look like the live app. The base
    interpreter a venv launcher starts also keeps the venv path only there.
    """
    match = _ARGV0_RE.match(proc.cmdline)
    argv0 = (match.group(1) or match.group(2) or "") if match else ""
    return argv0 if ntpath.isabs(argv0) and ntpath.splitdrive(argv0)[0] else proc.exe


def is_protected(proc: Proc, venv_roots: Iterable[str], session_host_ports: Sequence[int]) -> bool:
    """True for a program under one of `venv_roots`, or a session host on a protected port."""
    program = _key(_program(proc))
    if any(program.startswith(_key(root) + "\\") for root in venv_roots):
        return True
    if not proc.name.startswith("python"):
        return False
    match = _SESSION_HOST_RE.search(proc.cmdline)
    return bool(match) and int(match.group(1)) in session_host_ports


def snapshot() -> Dict[int, "tuple[int, str]"]:
    """`pid -> (parent id, lower-case image name)` from one Windows toolhelp read; raises `OSError` when refused."""
    import ctypes
    from ctypes import wintypes

    class ENTRY(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        raise OSError(f"process snapshot failed (error {ctypes.get_last_error()})")
    found: Dict[int, "tuple[int, str]"] = {}
    try:
        entry = ENTRY()
        entry.dwSize = ctypes.sizeof(ENTRY)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok and len(found) < SNAPSHOT_MAX:
            found[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return found


def read_table() -> Table:
    """Every running process, read without a subprocess; raises `OSError` when Windows gives no snapshot."""
    if sys.platform != "win32":
        return {}
    import ctypes

    found = snapshot()
    if not found:
        raise OSError("process snapshot was empty")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    return {pid: Proc(pid, ppid, name, *_details(k32, pid)) for pid, (ppid, name) in found.items()}


def command_line(pid: int) -> str:
    """The command line of one live process, or `""` when it cannot be read. No subprocess."""
    if sys.platform != "win32":
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as raw:
                return raw.read().replace(b"\0", b" ").decode("utf-8", errors="replace").strip()
        except OSError:
            return ""
    import ctypes

    return _details(ctypes.WinDLL("kernel32", use_last_error=True), pid)[2]


def _details(k32: object, pid: int) -> "tuple[Optional[int], str, str]":
    """`(start time, image path, command line)` of `pid`; None and `""` for what Windows will not tell."""
    import ctypes
    from ctypes import wintypes

    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None, "", ""
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.c_void_p] * 4
        got = k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
        created = (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) if got else None
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        exe = path.value if k32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) else ""
        return created, exe, _command_line(handle)
    finally:
        k32.CloseHandle(handle)


def _command_line(handle: int) -> str:
    """The command line behind `handle` (`ProcessCommandLineInformation`), or `""`."""
    import ctypes
    from ctypes import wintypes

    class UNICODE_STRING(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p]
    # A UNICODE_STRING length is a USHORT, so header plus 64 KiB always fits.
    buffer = ctypes.create_string_buffer(ctypes.sizeof(UNICODE_STRING) + 65536)
    if query(handle, 60, buffer, len(buffer), None) != 0:
        return ""
    text = UNICODE_STRING.from_buffer(buffer)
    return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer and text.Length else ""
