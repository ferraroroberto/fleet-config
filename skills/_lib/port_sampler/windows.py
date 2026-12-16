"""What an unelevated process can read from Windows about sockets and who owns them."""
from __future__ import annotations

import ctypes
import re
import socket
import struct
import subprocess
from pathlib import PureWindowsPath
from typing import Dict, Iterable, List, NamedTuple, Optional, Set

from no_window import NO_WINDOW

NETSTAT_TIMEOUT_S = 30
SCRIPT_SUFFIXES = (".py", ".pyw", ".js", ".mjs", ".cjs", ".ps1")


class Row(NamedTuple):
    state: int
    laddr: bytes
    lport: int
    raddr: bytes
    rport: int
    pid: int


_DWORD = ctypes.c_ulong
# The *_OWNER_PID row layouts, addresses kept as the raw network-order bytes.
TCP4_ROW = struct.Struct("<I4sI4sII")          # state, laddr, lport, raddr, rport, pid
TCP6_ROW = struct.Struct("<16sII16sIIII")      # laddr, scope, lport, raddr, scope, rport, state, pid
UDP4_ROW = struct.Struct("<4sII")              # laddr, lport, pid
UDP6_ROW = struct.Struct("<16sIII")            # laddr, scope, lport, pid


def _table(function: str, family: int, table_class: int, row: struct.Struct) -> Iterable[tuple]:
    """Rows of one `GetExtended{Tcp,Udp}Table` call; raises when Windows cannot answer."""
    call = getattr(ctypes.WinDLL("iphlpapi"), function)
    size = _DWORD(0)
    call(None, ctypes.byref(size), False, family, table_class, 0)
    for _ in range(5):  # the table can grow between the size call and the read
        buf = ctypes.create_string_buffer(size.value + 8192)
        size = _DWORD(len(buf))
        code = call(buf, ctypes.byref(size), False, family, table_class, 0)
        if code == 0:
            count = _DWORD.from_buffer(buf).value
            return row.iter_unpack(memoryview(buf)[4:4 + count * row.size])
    raise OSError(f"{function} failed with {code}")


def tcp_rows() -> List[Row]:
    """Every TCP connection and listener, IPv4 and IPv6, with its owning PID."""
    ntohs = socket.ntohs
    rows = [Row(state, laddr, ntohs(lport & 0xFFFF), raddr, ntohs(rport & 0xFFFF), pid)
            for state, laddr, lport, raddr, rport, pid in _table("GetExtendedTcpTable", socket.AF_INET, 5, TCP4_ROW)]
    rows += [Row(state, laddr, ntohs(lport & 0xFFFF), raddr, ntohs(rport & 0xFFFF), pid)
             for laddr, _, lport, raddr, _, rport, state, pid in _table("GetExtendedTcpTable", socket.AF_INET6, 5, TCP6_ROW)]
    return rows


def udp_pids() -> List[int]:
    """The owning PID of every UDP endpoint."""
    return ([row[-1] for row in _table("GetExtendedUdpTable", socket.AF_INET, 1, UDP4_ROW)]
            + [row[-1] for row in _table("GetExtendedUdpTable", socket.AF_INET6, 1, UDP6_ROW)])


def parse_bound(output: str, listening: Set[int]) -> List[int]:
    """PIDs of bound-but-unconnected sockets in `netstat -anoq` output. Read by shape, not by the
    state word, which netstat localises: no foreign port, and not a listener's port."""
    pids = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[0] == "TCP" and parts[2].rsplit(":", 1)[-1] == "0" and parts[4].isdigit():
            local = parts[1].rsplit(":", 1)[-1]
            if local.isdigit() and int(local) not in listening:
                pids.append(int(parts[4]))
    return pids


def bound_pids(listening: Set[int]) -> List[int]:
    """`netstat -anoq` is the only unelevated view of bound sockets, which also hold ephemeral ports."""
    pids: List[int] = []
    for protocol in ("tcp", "tcpv6"):
        res = subprocess.run(["netstat", "-anoq", "-p", protocol], capture_output=True, text=True, encoding="oem",
                             errors="replace", timeout=NETSTAT_TIMEOUT_S, creationflags=NO_WINDOW)
        if res.returncode != 0:
            raise OSError(f"netstat exit {res.returncode}")
        pids += parse_bound(res.stdout, listening)
    return pids


# ---- process names ------------------------------------------------------------

class _ProcessEntry(ctypes.Structure):
    _fields_ = [("size", _DWORD), ("usage", _DWORD), ("pid", _DWORD), ("heap", ctypes.c_size_t), ("module", _DWORD),
                ("threads", _DWORD), ("parent", _DWORD), ("priority", ctypes.c_long), ("flags", _DWORD),
                ("exe", ctypes.c_wchar * 260)]


class _UnicodeString(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("maximum", ctypes.c_ushort), ("buffer", ctypes.c_void_p)]


def _kernel32():
    k = ctypes.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.OpenProcess.restype = ctypes.c_void_p
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(k, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    return k


def image_names() -> Dict[int, str]:
    """PID to executable name for every process, readable without elevation."""
    k = _kernel32()
    snapshot = k.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    entry = _ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    names: Dict[int, str] = {}
    try:
        more = k.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            names[entry.pid] = entry.exe
            more = k.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k.CloseHandle(snapshot)
    return names


def command_line(pid: int) -> Optional[str]:
    """Another process's command line; None for one this user may not query."""
    k, ntdll = _kernel32(), ctypes.WinDLL("ntdll")
    ntdll.NtQueryInformationProcess.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, _DWORD, ctypes.c_void_p]
    handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf = ctypes.create_string_buffer(70_000)
        if ntdll.NtQueryInformationProcess(handle, 60, buf, len(buf), None) != 0:  # ProcessCommandLineInformation
            return None
        text = _UnicodeString.from_buffer(buf)
        return ctypes.wstring_at(text.buffer, text.length // 2) if text.buffer else None
    finally:
        k.CloseHandle(handle)


def process_label(image: str, cmdline: Optional[str]) -> str:
    """`pythonw.exe [app-launcher] launcher.py`: enough to tell the fleet's trays apart. Only the
    venv's repo folder and the script or module name are kept, never another argument or a path."""
    if not cmdline:
        return image
    parts = [image]
    repo = re.search(r'[\\/]([^\\/"]+)[\\/]\.venv[\\/]', cmdline)
    if repo:
        parts.append(f"[{repo.group(1)}]")
    tokens = [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', cmdline)][1:]
    for index, token in enumerate(tokens):
        if token == "-m" and index + 1 < len(tokens):
            parts.append(f"-m {tokens[index + 1]}")
            break
        if token.lower().endswith(SCRIPT_SUFFIXES):
            parts.append(PureWindowsPath(token).name)
            break
    return " ".join(parts)
