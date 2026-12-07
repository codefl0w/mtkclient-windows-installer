from __future__ import annotations

import base64
import codecs
import ctypes
import json
import locale
import os
import platform
import re
import shlex
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import winreg
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt6 import QtCore, QtGui, QtWidgets


# ----------------------------- Constants -----------------------------
VERSION = "V2.0.0"
BUILD_ID = "07122026"
LOGFILE = Path(os.getenv("TEMP") or tempfile.gettempdir()) / f"mtkclient_installer_{VERSION}.log"
MANIFEST_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "mtkclient-installer"
MANIFEST_FILE = MANIFEST_DIR / "manifest.json"

MTKCLIENT_REPO_URL = "https://github.com/bkerler/mtkclient.git"
MTKCLIENT_API_BASE = "https://api.github.com/repos/bkerler/mtkclient"
USBDK_RELEASES_API = "https://api.github.com/repos/daynix/UsbDk/releases/latest"
WINFSP_RELEASES_API = "https://api.github.com/repos/winfsp/winfsp/releases/latest"
WINGET_RELEASES_API = "https://api.github.com/repos/microsoft/winget-cli/releases/latest"
VS_BUILDTOOLS_DIRECT_URL = "https://aka.ms/vs/17/release/vs_BuildTools.exe"
VCLIBS_URL_TEMPLATE = "https://aka.ms/Microsoft.VCLibs.{arch}.14.00.Desktop.appx"
UIXAML_URL = "https://github.com/microsoft/microsoft-ui-xaml/releases/download/v2.8.6/Microsoft.UI.Xaml.2.8.x64.appx"
WINGET_DEPS_ZIP_URL = "https://github.com/microsoft/winget-cli/releases/latest/download/DesktopAppInstaller_Dependencies.zip"
WINGET_BUNDLE_URLS = [
    "https://github.com/microsoft/winget-cli/releases/latest/download/Microsoft.DesktopAppInstaller_8wekyb3d8bbwe.msixbundle",
    "https://aka.ms/getwinget",
]

TIMEOUT_WINGET = 60 * 30
TIMEOUT_VS = 60 * 60
TIMEOUT_DOWNLOAD = 60 * 20
SOCKET_READ_TIMEOUT = 20
PIP_TIMEOUT = 60 * 30
GITHUB_API_TIMEOUT = 15
SINGLE_INSTANCE_MUTEX_NAME = "Global\\MTKClientWindowsInstallerMutex"
PS_UTF8_PREFIX = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "$OutputEncoding = [Console]::OutputEncoding; "
    "$ProgressPreference = 'SilentlyContinue'; "
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
PCT_RE = re.compile(r"(\d{1,3})%")
CURL_PROGRESS_RE = re.compile(
    r"^\s*(\d{1,3})\s+(\S+)\s+(\d{1,3})\s+(\S+)\s+\d{1,3}\s+\S+\s+(\S+)\s+\S+\s+([\d:-]+)\s+([\d:-]+)\s+([\d:-]+)\s+(\S+)\s*$"
)
CURL_HEADER_RE = re.compile(r"^\s*%\s*Total\s+%\s*Received|^\s*Dload\s+Upload\s+Total", re.IGNORECASE)
WINGET_SIZE_PROGRESS_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(B|KB|KiB|Ko|MB|MiB|Mo|GB|GiB|Go)\s*/\s*(\d+(?:[.,]\d+)?)\s*(B|KB|KiB|Ko|MB|MiB|Mo|GB|GiB|Go)\b",
    re.IGNORECASE,
)
GIT_PROGRESS_RE = re.compile(
    r"(Counting objects|Compressing objects|Receiving objects|Resolving deltas|Updating files):\s+(\d{1,3})%\s*\(([^)]+)\)(?:,\s*([^|\r\n]+)(?:\|\s*([^\r\n]+))?)?",
    re.IGNORECASE,
)
PIP_DOWNLOAD_PROGRESS_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*(kB|KB|MB|GB|B)\b(?:\s+(\d+(?:\.\d+)?\s*(?:kB|KB|MB|GB|B)/s))?(?:.*?\beta\s+([\d:]+))?",
    re.IGNORECASE,
)
PIP_DOWNLOADING_FILE_RE = re.compile(r"^\s*Downloading\s+(\S+)", re.IGNORECASE)
PIP_BUILDING_WHEEL_RE = re.compile(r"^\s*Building wheel for\s+([^\s(]+)", re.IGNORECASE)
PIP_INSTALLING_RE = re.compile(r"^\s*Installing collected packages:", re.IGNORECASE)
SPINNER_ONLY_RE = re.compile(r"^[\s\-\\|/\u2588\u2591\u2592\u2593\u2580-\u259F\u2501]+$")

SIZE_UNIT_MULT: Dict[str, float] = {
    "b": 1.0,
    "kb": 1024.0,
    "kib": 1024.0,
    "ko": 1024.0,
    "mb": 1024.0 ** 2,
    "mib": 1024.0 ** 2,
    "mo": 1024.0 ** 2,
    "gb": 1024.0 ** 3,
    "gib": 1024.0 ** 3,
    "go": 1024.0 ** 3,
}

# Winget unsigned 32-bit HRESULT codes
WINGET_HR_ALREADY_INSTALLED = 0x8A15002B  # 2316632107 - No applicable update / already installed
WINGET_HR_NOOP_OR_PRESENT = 0x8A150006    # 2316632070 - Installer already present / no-op
WINGET_HR_SOURCE_MISSING = 0x8A15000F     # 2316632079 - Data required by the source is missing
WINGET_HR_SOURCE_OPEN_FAIL = 0x8A150005   # 2316632069 - Failed when opening source(s)
WINGET_HR_SOURCE_CERT = 0x8A15005E        # 2316632158 - Server certificate did not match expected values
WINGET_HR_SOURCE_AGREEMENT = 0x8A150021   # 2316632097 - Source agreements not accepted
WINGET_HR_NOT_FOUND = 0x8A150014          # 2316632084 - No package found matching input criteria
WINGET_HR_HASH_MISMATCH = 0x8A150010      # 2316632080 - Installer hash does not match
WINGET_HR_UNINSTALL_NOT_FOUND = 0x8A150019  # 2316632089 - No installed package found

WINGET_EXIT_DESCRIPTIONS: Dict[int, str] = {
    0: "Success",
    1602: "Installation cancelled by user",
    1603: "Fatal error during MSI installation",
    1618: "Another installation is already in progress",
    1638: "Another version of this product is already installed",
    1641: "Success (reboot initiated)",
    3010: "Success (reboot required)",
    WINGET_HR_ALREADY_INSTALLED: "Package already installed or no applicable update",
    WINGET_HR_NOOP_OR_PRESENT: "Installer reported no changes needed / already present",
    WINGET_HR_SOURCE_MISSING: "Data required by the winget source is missing",
    WINGET_HR_SOURCE_OPEN_FAIL: "Failed when opening winget source(s)",
    WINGET_HR_SOURCE_CERT: "Winget source server certificate mismatch",
    WINGET_HR_SOURCE_AGREEMENT: "Winget source agreement not accepted",
    WINGET_HR_NOT_FOUND: "Package not found in winget source",
    WINGET_HR_HASH_MISMATCH: "Downloaded installer hash mismatch",
    WINGET_HR_UNINSTALL_NOT_FOUND: "Installed package not found in winget",
}

WINGET_SOURCE_ERROR_CODES = {
    WINGET_HR_SOURCE_MISSING,
    WINGET_HR_SOURCE_OPEN_FAIL,
    WINGET_HR_SOURCE_CERT,
    WINGET_HR_SOURCE_AGREEMENT,
}

WINGET_SOURCE_ERROR_PHRASES = (
    "0x8a15000f",
    "0x8a150005",
    "0x8a15005e",
    "data required by the source is missing",
    "failed when opening source",
    "server certificate did not match",
    "source data is missing",
)

WINGET_ALREADY_INSTALLED_CODES = {
    WINGET_HR_ALREADY_INSTALLED,
    WINGET_HR_NOOP_OR_PRESENT,
}

WINGET_ALREADY_INSTALLED_PHRASES = (
    "found an existing package already installed",
    "no available upgrade found",
    "no newer package versions are available",
    "no applicable upgrade found",
)

NON_RETRYABLE_HTTP_CODES = {400, 401, 403, 404, 410}

INSTALL_STEP_LABELS = [
    "Ensure winget",
    "Install Git & Python",
    "Refresh Environment PATH",
    "Install WinFsp and UsbDk",
    "Install Visual Studio Build Tools",
    "Clone / Update mtkclient Repo",
    "Install Python Requirements",
    "Verify Installation",
]

_LOG_LOCK = threading.Lock()


# ----------------------------- Data Models -----------------------------
@dataclass
class CommandResult:
    exitcode: int
    stdout: str
    stderr: str
    duration: float = 0.0
    timed_out: bool = False
    cancelled: bool = False


@dataclass
class PythonInfo:
    path: str
    version: Tuple[int, int, int]
    version_str: str
    source: str
    is_windows_apps: bool = False
    is_64bit: bool = True
    has_pip: bool = True


@dataclass
class VersionChoice:
    kind: str  # "latest", "tag", "commit", "custom"
    ref: str
    label: str
    detail: str = ""


@dataclass
class UninstallItem:
    key: str
    title: str
    description: str
    detected: bool
    installed_by_us: bool
    status_text: str
    default_checked: bool
    warning: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


# ----------------------------- Logging & Code Helpers -----------------------------
def normalize_exit_code(code: int) -> int:
    if code < 0:
        return code & 0xFFFFFFFF
    return code


def format_exit_code(code: int) -> str:
    norm = normalize_exit_code(code)
    desc = WINGET_EXIT_DESCRIPTIONS.get(norm)
    if norm > 0xFFFF:
        hex_str = f"0x{norm:08X}"
        return f"{code} ({hex_str} - {desc})" if desc else f"{code} ({hex_str})"
    return f"{code} ({desc})" if desc else str(code)


def timestamped(text: str) -> str:
    return f"[{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]}Z] {text}"


def init_logfile(truncate: bool = True) -> None:
    try:
        LOGFILE.parent.mkdir(parents=True, exist_ok=True)
        mode = "w" if truncate else "a"
        with _LOG_LOCK:
            with open(LOGFILE, mode, encoding="utf-8") as f:
                f.write(f"=== MTKClient Installer {VERSION} (Build {BUILD_ID}) Log ===\n")
                f.write(timestamped(f"Log file: {LOGFILE}\n"))
    except Exception:
        pass


def log_to_file(text: str, channel: str = "") -> None:
    if not text:
        return
    try:
        prefix = f"[{channel}] " if channel else ""
        with _LOG_LOCK:
            with open(LOGFILE, "a", encoding="utf-8") as f:
                for line in text.splitlines(keepends=True):
                    if not line.endswith("\n"):
                        line += "\n"
                    f.write(timestamped(prefix + line))
    except Exception:
        pass


def _ps_single_quote_escape(s: str) -> str:
    return s.replace("'", "''")


def _ps_encode_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _ps_run_cmd(script: str, utf8_quiet: bool = True) -> List[str]:
    body = (PS_UTF8_PREFIX + script) if utf8_quiet else script
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", _ps_encode_command(body)]


def validate_git_ref(ref: str) -> Tuple[bool, str]:
    """Validate user-supplied custom git ref (commit SHA, tag, or branch) against option injection and invalid chars."""
    r = (ref or "").strip()
    if not r:
        return False, "Ref cannot be empty."
    if len(r) > 128:
        return False, "Ref is too long (max 128 characters)."
    if r.startswith("-") or r.startswith("/") or r.endswith("/") or r.endswith("."):
        return False, "Ref cannot start with '-' or '/' or end with '/' or '.'."
    if any(bad in r for bad in ("..", "@{", "\\", "~", "^", ":", "?", "*", "[", " ", "\t", "\r", "\n")):
        return False, "Ref contains invalid git reference characters or whitespace."
    if not re.match(r"^[A-Za-z0-9._/\-+]+$", r):
        return False, "Ref contains unsupported characters."
    return True, r


def is_ssl_related_error(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLError):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, ssl.SSLError):
        return True
    msg = f"{exc} {reason or ''}".lower()
    return any(tok in msg for tok in ("ssl", "tls", "certificate", "handshake", "eof occurred", "wrong_version_number"))


def _format_eta(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _format_speed(bps: float) -> str:
    if bps <= 0:
        return "0 B/s"
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps:.0f} B/s"


def _format_size(num_bytes: float) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.2f} GB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{int(max(0, num_bytes))} B"


def parse_git_progress_line(line: str) -> Optional[Tuple[int, str]]:
    m = GIT_PROGRESS_RE.search(line)
    if not m:
        return None
    phase = m.group(1)
    pct = max(0, min(100, int(m.group(2))))
    counts = m.group(3).strip()
    size_part = (m.group(4) or "").strip()
    speed_part = (m.group(5) or "").strip()
    details = [counts]
    if size_part:
        details.append(size_part)
    if speed_part:
        details.append(speed_part)
    return pct, f"Git {phase}: {pct}% ({' | '.join(details)})"


def parse_pip_progress_line(line: str, active_pkg: str = "") -> Optional[Tuple[int, str]]:
    m = PIP_DOWNLOAD_PROGRESS_RE.search(line)
    if not m:
        return None
    try:
        cur = float(m.group(1))
        tot = float(m.group(2))
        unit = m.group(3)
        if tot <= 0:
            return None
        pct = max(0, min(100, int(cur * 100 / tot)))
        speed = (m.group(4) or "").strip()
        eta = (m.group(5) or "").strip()
        pkg_prefix = f"pip {active_pkg}" if active_pkg else "pip"
        parts = [f"{m.group(1)}/{m.group(2)} {unit}"]
        if speed:
            parts.append(speed)
        if eta and not eta.startswith("--"):
            parts.append(f"ETA {eta}")
        return pct, f"{pkg_prefix}: {pct}% ({' | '.join(parts)})"
    except Exception:
        return None


def parse_winget_size_progress_line(line: str) -> Optional[Tuple[float, float, str, str]]:
    m = WINGET_SIZE_PROGRESS_RE.search(line)
    if not m:
        return None
    try:
        cur_val = float(m.group(1).replace(",", "."))
        cur_unit = m.group(2)
        tot_val = float(m.group(3).replace(",", "."))
        tot_unit = m.group(4)
        cur_b = cur_val * SIZE_UNIT_MULT[cur_unit.lower()]
        tot_b = tot_val * SIZE_UNIT_MULT[tot_unit.lower()]
        if tot_b <= 0:
            return None
        return cur_b, tot_b, f"{m.group(1)} {cur_unit}", f"{m.group(3)} {tot_unit}"
    except Exception:
        return None


def _dir_size_bytes(root: Path) -> int:
    total = 0
    if not root.exists():
        return 0
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


class VSBuildToolsProgressMonitor:
    """
    Background monitor for silent Visual Studio Build Tools installations (`--quiet`).
    Tracks real-time downloaded/installed bytes in VS cache & target directories plus
    `%TEMP%\\dd_bootstrapper_*.log`, `dd_installer_*.log`, and `dd_setup_*.log` sub-logs.
    """

    ESTIMATED_TOTAL_BYTES = 3.2 * (1024 ** 3)  # ~3.2 GB typical VCTools + Windows SDK footprint
    SUBLOG_RE = re.compile(r"^dd_setup_\d+_(\d+)_(.+)\.log$", re.IGNORECASE)
    PKG_ID_RE = re.compile(r"PackageId:([^;\r\n]+)", re.IGNORECASE)
    PKG_ACTION_RE = re.compile(r"PackageAction:([^;\r\n]+)", re.IGNORECASE)
    TOTAL_BYTES_RE = re.compile(
        r"(?:Total\s*(?:download|install)?\s*size|DownloadSize)\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(B|KB|MB|GB)\b",
        re.IGNORECASE,
    )
    STEP_COUNT_RE = re.compile(r"(?:Installing|Downloading|Applying)\s+(?:package\s+)?(\d+)\s+of\s+(\d+)", re.IGNORECASE)

    def __init__(
        self,
        on_progress: Callable[[int, str], None],
        on_debug: Optional[Callable[[str], None]] = None,
        temp_dir: Optional[Path] = None,
        watch_dirs: Optional[List[Path]] = None,
        poll_interval: float = 1.0,
    ):
        self._on_progress = on_progress
        self._on_debug = on_debug
        self._temp_dir = temp_dir or Path(os.getenv("TEMP") or tempfile.gettempdir())
        if watch_dirs is not None:
            self._watch_dirs = list(watch_dirs)
        else:
            prog_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
            pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            self._watch_dirs = [
                prog_data / "Microsoft" / "VisualStudio" / "Packages",
                pf86 / "Microsoft Visual Studio",
                pf / "Microsoft Visual Studio",
            ]
        self._poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._start_wall = time.time()
        self._baseline_bytes = 0
        self._log_offsets: Dict[Path, int] = {}
        self._samples: List[Tuple[float, int]] = []  # (mono_ts, delta_bytes)
        self._phase = "Starting Visual Studio Installer"
        self._active_pkg = ""
        self._sublog_count = 0
        self._exact_done = 0
        self._exact_total = 0
        self._known_total_bytes = 0.0
        self._last_debug_ts = 0.0

    @staticmethod
    def _shorten_pkg_name(raw: str) -> str:
        name = raw.strip().split(",")[0]
        for prefix in ("Microsoft.VisualStudio.", "Microsoft.VisualCpp.", "Microsoft.Windows.", "Microsoft."):
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        return name[:34] + "..." if len(name) > 37 else name

    def start(self) -> None:
        self._start_wall = time.time()
        self._baseline_bytes = sum(_dir_size_bytes(d) for d in self._watch_dirs)
        self._samples = [(time.monotonic(), 0)]
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None

    def _scan_logs(self) -> None:
        if not self._temp_dir.is_dir():
            return
        try:
            entries = list(os.scandir(self._temp_dir))
        except OSError:
            return

        sublog_numbers = set()
        newest_sublog: Tuple[int, str] = (0, "")

        for entry in entries:
            name = entry.name
            low = name.lower()
            if not (low.startswith(("dd_setup_", "dd_installer_", "dd_bootstrapper_")) and low.endswith(".log")):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_mtime < self._start_wall - 5.0:
                continue

            sub_m = self.SUBLOG_RE.match(name)
            if sub_m:
                num = int(sub_m.group(1))
                sublog_numbers.add(num)
                if num >= newest_sublog[0]:
                    newest_sublog = (num, sub_m.group(2))
                continue

            # Tail main bootstrapper / installer / setup logs incrementally
            p = Path(entry.path)
            prev_off = self._log_offsets.get(p, 0)
            if st.st_size <= prev_off:
                continue
            try:
                with open(p, "rb") as f:
                    f.seek(prev_off)
                    chunk = f.read(min(256 * 1024, st.st_size - prev_off))
                    # Advance offset only to last newline when multi-line chunk read so lines aren't split mid-flush
                    last_nl = chunk.rfind(b"\n")
                    if last_nl != -1:
                        chunk = chunk[: last_nl + 1]
                    self._log_offsets[p] = prev_off + len(chunk)
            except OSError:
                continue

            text = chunk.decode("utf-8", errors="replace")
            for line in text.splitlines():
                m_tot = self.TOTAL_BYTES_RE.search(line)
                if m_tot:
                    val = float(m_tot.group(1).replace(",", ".")) * SIZE_UNIT_MULT[m_tot.group(2).lower()]
                    if val > self._known_total_bytes:
                        self._known_total_bytes = val

                m_cnt = self.STEP_COUNT_RE.search(line)
                if m_cnt:
                    d_i, t_i = int(m_cnt.group(1)), int(m_cnt.group(2))
                    if t_i > 0 and d_i <= t_i:
                        self._exact_done, self._exact_total = d_i, t_i

                m_pkg = self.PKG_ID_RE.search(line)
                if m_pkg:
                    self._active_pkg = self._shorten_pkg_name(m_pkg.group(1))
                m_act = self.PKG_ACTION_RE.search(line)
                if m_act:
                    act = m_act.group(1).strip().lower()
                    if "download" in act:
                        self._phase = "Downloading"
                    elif "verify" in act:
                        self._phase = "Verifying"
                    elif "install" in act:
                        self._phase = "Installing"
                else:
                    ll = line.lower()
                    if "finalizing" in ll:
                        self._phase = "Finalizing"
                    elif "download of '" in ll or "downloading" in ll:
                        if self._phase == "Starting Visual Studio Installer":
                            self._phase = "Downloading"
                    elif "applying" in ll or "msiinstallproduct" in ll:
                        self._phase = "Installing"

        if sublog_numbers:
            self._sublog_count = max(self._sublog_count, len(sublog_numbers))
            if newest_sublog[1]:
                self._active_pkg = self._shorten_pkg_name(newest_sublog[1])
                if self._phase in ("Starting Visual Studio Installer", "Downloading"):
                    self._phase = "Installing"

    def poll_once(self, now_mono: Optional[float] = None) -> Tuple[int, str]:
        now = now_mono if now_mono is not None else time.monotonic()
        self._scan_logs()
        cur_bytes = sum(_dir_size_bytes(d) for d in self._watch_dirs)
        delta_bytes = max(0, cur_bytes - self._baseline_bytes)

        self._samples.append((now, delta_bytes))
        cutoff = now - 12.0
        while len(self._samples) > 2 and self._samples[0][0] < cutoff:
            self._samples.pop(0)

        speed_bps = 0.0
        if len(self._samples) >= 2:
            dt = self._samples[-1][0] - self._samples[0][0]
            db = self._samples[-1][1] - self._samples[0][1]
            if dt >= 0.5 and db > 0:
                speed_bps = db / dt

        if delta_bytes > 0 and self._phase == "Starting Visual Studio Installer":
            self._phase = "Downloading"

        pct = -1
        eta_str = ""
        is_estimated = False

        if self._exact_total > 0:
            pct = max(1, min(99, int(self._exact_done * 100 / self._exact_total)))
        elif self._known_total_bytes > 0 and delta_bytes > 0:
            pct = max(1, min(98, int(delta_bytes * 100 / self._known_total_bytes)))
            if speed_bps > 0 and delta_bytes < self._known_total_bytes:
                eta_str = _format_eta((self._known_total_bytes - delta_bytes) / speed_bps)
        elif delta_bytes > 0 or self._sublog_count > 0:
            is_estimated = True
            est_pct = int(delta_bytes * 100 / self.ESTIMATED_TOTAL_BYTES)
            pct = max(1, min(95, est_pct))
            if speed_bps > 0 and delta_bytes < self.ESTIMATED_TOTAL_BYTES:
                eta_str = "~" + _format_eta((self.ESTIMATED_TOTAL_BYTES - delta_bytes) / speed_bps)

        details: List[str] = []
        if delta_bytes > 0:
            details.append(_format_size(delta_bytes))
        if speed_bps > 0:
            details.append(_format_speed(speed_bps))
        if self._exact_total > 0:
            details.append(f"{self._exact_done}/{self._exact_total} pkgs")
        elif self._sublog_count > 0:
            details.append(f"{self._sublog_count} pkgs")
        if eta_str:
            details.append(f"ETA {eta_str}")
        if self._active_pkg:
            details.append(self._active_pkg)

        if pct >= 0:
            pct_text = f"~{pct}%" if is_estimated else f"{pct}%"
            label = f"VS Build Tools ({self._phase}): {pct_text}"
        else:
            label = f"VS Build Tools: {self._phase}..."

        if details:
            label += f" ({' | '.join(details)})"
        return pct, label

    def _loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            try:
                pct, label = self.poll_once()
                self._on_progress(pct, label)
                now = time.monotonic()
                if self._on_debug and (now - self._last_debug_ts) >= 15.0:
                    self._last_debug_ts = now
                    self._on_debug(f"[VS-MONITOR] {label}\n")
            except Exception:
                continue


def parse_curl_progress_line(line: str) -> Optional[Tuple[int, str]]:
    """
    Parse a curl progress meter row such as:
      95 207.2M  95 198.3M   0      0 619.4k      0   05:42   05:27   00:15 913.0k
    Returns (percentage_or_-1, progress_bar_label) or None if not a curl progress row.
    """
    m = CURL_PROGRESS_RE.match(line)
    if not m:
        return None
    pct = int(m.group(1))
    total = m.group(2)
    recv = m.group(4)
    avg_speed = m.group(5)
    eta = m.group(8)
    curr_speed = m.group(9)

    speed = curr_speed if (curr_speed and curr_speed != "0") else avg_speed
    spd_part = f" | {speed}/s" if (speed and speed != "0") else ""
    eta_part = f" | ETA {eta}" if (eta and not eta.startswith("--")) else ""

    if total == "0":
        if recv == "0":
            return -1, "Connecting..."
        return -1, f"Downloading: {recv}{spd_part}"

    pct = max(0, min(100, pct))
    return pct, f"Downloading: {pct}% ({recv} / {total}{spd_part}{eta_part})"


def _get_windows_arch() -> str:
    arch = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()).lower()
    if "arm64" in arch or "aarch64" in arch:
        return "arm64"
    if arch in ("x86", "i386", "i686"):
        return "x86"
    return "x64"


def extract_winget_dependencies(zip_path: Path, extract_dir: Path, arch: Optional[str] = None) -> List[Path]:
    """
    Extract architecture-matched .appx/.msix framework dependencies from
    Microsoft's official DesktopAppInstaller_Dependencies.zip.
    """
    target_arch = (arch or _get_windows_arch()).lower()
    rmtree_force(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    extracted: List[Path] = []
    valid_exts = (".appx", ".msix", ".appxbundle", ".msixbundle")

    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [info for info in zf.infolist() if not info.is_dir()]
        # Prefer exact architecture subfolder (e.g. x64/*.appx)
        arch_members = [
            info
            for info in members
            if info.filename.lower().endswith(valid_exts)
            and target_arch in [part.lower() for part in Path(info.filename).parts[:-1]]
        ]
        if not arch_members:
            # Fallback for flattened zip layouts
            other_arches = {"x64", "x86", "arm64", "arm"} - {target_arch}
            for info in members:
                low = info.filename.lower()
                if not low.endswith(valid_exts):
                    continue
                if target_arch in low or ("neutral" in low and not any(oa in low for oa in other_arches)):
                    arch_members.append(info)

        for info in arch_members:
            fname = Path(info.filename).name
            if not fname:
                continue
            out_path = extract_dir / fname
            with zf.open(info, "r") as src, open(out_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if out_path not in extracted:
                extracted.append(out_path)

    # Sort so VCLibs installs before WindowsAppRuntime / UI.Xaml
    def _dep_sort_key(p: Path) -> Tuple[int, str]:
        low = p.name.lower()
        if "vclibs" in low:
            return (0, low)
        if "windowsappruntime" in low:
            return (1, low)
        return (2, low)

    extracted.sort(key=_dep_sort_key)
    return extracted


def resource_path(relative: str) -> str:
    if hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, relative)
    return os.path.join(os.path.abspath("."), relative)


def get_install_dir() -> Path:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return Path(pf) / "mtkclient"


def get_user_runtime_dir(appname: str = "mtkclient", create: bool = True) -> Path:
    base = os.getenv("LOCALAPPDATA") or os.getenv("APPDATA") or str(Path.home())
    runtime = Path(base) / appname
    if create:
        runtime.mkdir(parents=True, exist_ok=True)
    return runtime


def get_desktop_dir() -> Path:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            desktop_raw, _ = winreg.QueryValueEx(key, "Desktop")
            return Path(os.path.expandvars(desktop_raw))
    except Exception:
        return Path.home() / "Desktop"


def _rmtree_onerror(func, path, exc_info):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass


def rmtree_force(path: Path) -> Tuple[bool, str]:
    if not path.exists():
        return True, "Already absent"
    try:
        shutil.rmtree(path, onerror=_rmtree_onerror)
        return True, f"Removed {path}"
    except Exception as e:
        return False, f"Failed to remove {path}: {e}"


# ----------------------------- Elevation & Registry -----------------------------
def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    exe = sys.executable
    if getattr(sys, "frozen", False):
        args = sys.argv[1:]
    else:
        args = sys.argv
    params = " ".join(f'"{arg}"' for arg in args)
    cwd = os.getcwd()
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, cwd, 1)
        if ret and ret > 32:
            sys.exit(0)
        return False
    except Exception:
        return False


def acquire_single_instance_mutex() -> Tuple[bool, Optional[int]]:
    """Prevent two elevated installer instances from mutating the system simultaneously."""
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX_NAME)
        last_err = kernel32.GetLastError()
        if handle and last_err == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False, None
        return True, handle
    except Exception:
        return True, None


def enable_long_paths() -> Tuple[bool, str]:
    try:
        key_path = r"SYSTEM\CurrentControlSet\Control\FileSystem"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "LongPathsEnabled", 0, winreg.REG_DWORD, 1)
        log_to_file("LongPathsEnabled set to 1 in Registry.\n", "SYS")
        return True, "Windows Long Paths enabled."
    except Exception as e:
        log_to_file(f"Failed to enable Long Paths: {e}\n", "SYS")
        return False, f"Failed to enable Long Paths: {e}"


def broadcast_environment_change() -> Tuple[bool, str]:
    try:
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF,
            0x001A,
            0,
            "Environment",
            0x0002,
            5000,
            ctypes.byref(result),
        )
        return True, "Environment change broadcasted"
    except Exception as e:
        return False, str(e)


def _norm_path_entry(entry: str) -> str:
    try:
        cleaned = (entry or "").strip().strip('"')
        if not cleaned:
            return ""
        return os.path.normcase(os.path.normpath(os.path.expandvars(cleaned)))
    except Exception:
        return ""


def get_registry_paths() -> Tuple[str, str]:
    sys_path = ""
    user_path = ""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ) as key:
            raw, _ = winreg.QueryValueEx(key, "PATH")
            sys_path = os.path.expandvars(raw)
    except Exception:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            raw, _ = winreg.QueryValueEx(key, "PATH")
            user_path = os.path.expandvars(raw)
    except Exception:
        pass
    return sys_path, user_path


def refresh_environment_path(extra_paths: Optional[List[str]] = None) -> Tuple[bool, str]:
    """
    Reload Machine and User PATH from the Windows Registry while preserving
    valid runtime PATH entries (such as WindowsApps for winget) and extra_paths.
    """
    try:
        sys_path, user_path = get_registry_paths()
        current_path = os.environ.get("PATH", "")

        candidates: List[str] = []
        for source in (sys_path, user_path):
            candidates.extend(p.strip() for p in source.split(";") if p.strip())

        if extra_paths:
            candidates.extend(p.strip() for p in extra_paths if p and p.strip())

        # Always keep %LOCALAPPDATA%\Microsoft\WindowsApps if it exists so winget is never lost
        winapps = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps"
        if winapps.is_dir():
            candidates.append(str(winapps))

        # Preserve any existing process PATH entries that exist on disk
        for entry in current_path.split(";"):
            clean = entry.strip()
            if clean and os.path.isdir(os.path.expandvars(clean)):
                candidates.append(clean)

        merged: List[str] = []
        seen = set()
        for entry in candidates:
            expanded = os.path.expandvars(entry)
            key = _norm_path_entry(expanded)
            if key and key not in seen:
                seen.add(key)
                merged.append(expanded)

        os.environ["PATH"] = ";".join(merged)
        msg = f"PATH refreshed ({len(merged)} unique entries)"
        log_to_file(msg + "\n", "PATH")
        return True, msg
    except Exception as e:
        log_to_file(f"Failed to refresh PATH: {e}\n", "PATH")
        return False, f"Failed to refresh PATH: {e}"


def prepend_process_path(directory: str) -> None:
    if not directory:
        return
    expanded = os.path.expandvars(directory)
    target_norm = _norm_path_entry(expanded)
    parts = [p for p in os.environ.get("PATH", "").split(";") if p.strip()]
    if any(_norm_path_entry(p) == target_norm for p in parts):
        return
    os.environ["PATH"] = f"{expanded};{os.environ.get('PATH', '')}" if parts else expanded


def append_process_path(directory: str) -> None:
    if not directory:
        return
    expanded = os.path.expandvars(directory)
    target_norm = _norm_path_entry(expanded)
    parts = [p for p in os.environ.get("PATH", "").split(";") if p.strip()]
    if any(_norm_path_entry(p) == target_norm for p in parts):
        return
    os.environ["PATH"] = f"{os.environ.get('PATH', '')};{expanded}" if parts else expanded


# ----------------------------- Tool & Dependency Discovery -----------------------------
def _quick_run(cmd: List[str], timeout: float = 8.0) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        return None


def find_winget_executable() -> Optional[str]:
    direct = shutil.which("winget")
    if direct and Path(direct).exists():
        return direct

    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        wa_exe = Path(local_app) / "Microsoft" / "WindowsApps" / "winget.exe"
        if wa_exe.exists():
            append_process_path(str(wa_exe.parent))
            return str(wa_exe)

    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    wa_root = pf / "WindowsApps"
    try:
        if wa_root.exists():
            matches = sorted(
                wa_root.glob("Microsoft.DesktopAppInstaller_*_8wekyb3d8bbwe/winget.exe"),
                reverse=True,
            )
            for candidate in matches:
                if candidate.exists():
                    append_process_path(str(candidate.parent))
                    return str(candidate)
    except PermissionError:
        pass
    except Exception:
        pass

    # Fallback via Get-AppxPackage InstallLocation (works even when WindowsApps dir listing is restricted)
    ps = "(Get-AppxPackage Microsoft.DesktopAppInstaller | Select-Object -First 1 -ExpandProperty InstallLocation)"
    res = _quick_run(_ps_run_cmd(ps), timeout=10)
    if res and res.returncode == 0 and res.stdout.strip():
        exe = Path(res.stdout.strip()) / "winget.exe"
        try:
            if exe.exists():
                append_process_path(str(exe.parent))
                return str(exe)
        except OSError:
            pass

    return None


def find_git_executable() -> Optional[str]:
    direct = shutil.which("git")
    if direct and Path(direct).exists():
        return direct

    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "cmd" / "git.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "git.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Git" / "cmd" / "git.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Git" / "cmd" / "git.exe",
    ]
    for cand in candidates:
        if cand.exists():
            append_process_path(str(cand.parent))
            return str(cand)
    return None


def _probe_python_candidate(exe_path: str, source: str, is_frozen: bool) -> Optional[PythonInfo]:
    p = Path(exe_path)
    if not p.is_file():
        return None
    if is_frozen:
        try:
            if os.path.samefile(str(p), sys.executable):
                return None
        except Exception:
            pass

    norm_lower = str(p).lower()
    # Skip temporary PyInstaller/installer extraction directories inside %TEMP%
    temp_root = os.path.normcase(os.path.normpath(os.getenv("TEMP") or tempfile.gettempdir()))
    if norm_lower.startswith(temp_root + os.sep) and "_mei" in norm_lower:
        return None

    is_winapps = "microsoft\\windowsapps" in norm_lower

    # Probe version, 64-bit architecture, and pip presence in one fast call
    probe_code = (
        "import sys, importlib.util; "
        "v = sys.version_info; "
        "print(f'Python {v[0]}.{v[1]}.{v[2]}|{1 if sys.maxsize > 2**32 else 0}|{1 if importlib.util.find_spec(\"pip\") else 0}')"
    )
    res = _quick_run([str(p), "-c", probe_code], timeout=5)
    if not res or res.returncode != 0:
        return None

    combined = (res.stdout + " " + res.stderr).strip()
    if "microsoft store" in combined.lower():
        return None

    m = re.search(r"Python\s+(\d+)\.(\d+)(?:\.(\d+))?(?:\|([01])\|([01]))?", combined)
    if not m:
        return None

    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if major != 3 or minor < 8:
        return None

    is_64bit = (m.group(4) == "1") if m.group(4) is not None else ("program files (x86)" not in norm_lower and "32" not in p.parent.name.lower())
    has_pip = (m.group(5) == "1") if m.group(5) is not None else True

    return PythonInfo(
        path=str(p),
        version=(major, minor, patch),
        version_str=f"Python {major}.{minor}.{patch}",
        source=source,
        is_windows_apps=is_winapps,
        is_64bit=is_64bit,
        has_pip=has_pip,
    )


def _discover_python_registry_candidates() -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    hives = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Python\PythonCore", "HKLM"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Python\PythonCore", "HKCU"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Python\PythonCore", "HKLM-WOW64"),
    ]
    for hive, subkey_path, label in hives:
        try:
            with winreg.OpenKey(hive, subkey_path) as root_key:
                idx = 0
                while True:
                    try:
                        ver_tag = winreg.EnumKey(root_key, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root_key, f"{ver_tag}\\InstallPath") as ip_key:
                            exe_path = ""
                            try:
                                exe_path, _ = winreg.QueryValueEx(ip_key, "ExecutablePath")
                            except FileNotFoundError:
                                pass
                            if not exe_path:
                                try:
                                    inst_dir, _ = winreg.QueryValueEx(ip_key, "")
                                    if inst_dir:
                                        exe_path = str(Path(inst_dir) / "python.exe")
                                except FileNotFoundError:
                                    pass
                            if exe_path:
                                found.append((exe_path, f"registry:{label}:{ver_tag}"))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _discover_python_fs_candidates() -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    sys_drive = Path(os.environ.get("SystemDrive", "C:") + "\\")

    # Direct Python3* directories (standard machine-wide install: C:\Program Files\Python313\python.exe)
    direct_parents = [
        (pf, "fs:ProgramFiles"),
        (pf86, "fs:ProgramFiles(x86)"),
        (sys_drive, "fs:SystemDrive"),
        (local_app / "Programs" / "Python", "fs:LocalAppData"),
        (pf / "Python", "fs:ProgramFiles\\Python"),
        (sys_drive / "Python", "fs:C:\\Python"),
    ]
    for parent, label in direct_parents:
        try:
            if not parent.exists():
                continue
            for entry in parent.iterdir():
                if entry.is_dir() and re.match(r"^python3\d*", entry.name, re.IGNORECASE):
                    exe = entry / "python.exe"
                    if exe.is_file():
                        found.append((str(exe), label))
        except Exception:
            continue
    return found


def find_all_pythons(log_cb: Optional[Callable[[str], None]] = None) -> List[PythonInfo]:
    """
    Enumerate every working Python 3 (>=3.8, no upper version cap) installation on the PC.
    Skips frozen self and Windows Store stub aliases; prefers real installs over WindowsApps.
    """
    is_frozen = getattr(sys, "frozen", False)
    raw_candidates: List[Tuple[str, str]] = []

    # 1. PEP 514 Registry
    raw_candidates.extend(_discover_python_registry_candidates())

    # 2. py launcher (-0p)
    py_launcher = shutil.which("py") or (
        str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "py.exe")
        if (Path(os.environ.get("WINDIR", r"C:\Windows")) / "py.exe").exists()
        else None
    )
    if py_launcher:
        res = _quick_run([py_launcher, "-0p"], timeout=5)
        if res and res.returncode == 0:
            for line in res.stdout.splitlines():
                m = re.search(r"([A-Za-z]:\\[^\r\n]*python\.exe)", line, re.IGNORECASE)
                if m:
                    raw_candidates.append((m.group(1).strip(), "py-launcher"))

    # 3. Filesystem standard locations
    raw_candidates.extend(_discover_python_fs_candidates())

    # 4. Every python.exe along PATH (not just the first shutil.which hit)
    for entry in os.environ.get("PATH", "").split(";"):
        clean = entry.strip().strip('"')
        if not clean:
            continue
        cand = Path(os.path.expandvars(clean)) / "python.exe"
        if cand.exists():
            raw_candidates.append((str(cand), "PATH"))

    seen = set()
    valid: List[PythonInfo] = []
    for path_str, src in raw_candidates:
        try:
            norm = os.path.normcase(os.path.normpath(path_str))
        except Exception:
            continue
        if norm in seen:
            continue
        seen.add(norm)
        info = _probe_python_candidate(path_str, src, is_frozen)
        if info:
            valid.append(info)
            if log_cb:
                log_cb(
                    f"[PY] Valid: {info.version_str} at {info.path} "
                    f"(source={info.source}, 64bit={info.is_64bit}, pip={info.has_pip}, winapps={info.is_windows_apps})\n"
                )
        else:
            if log_cb:
                log_cb(f"[PY] Ignored candidate: {path_str} (source={src})\n")

    # Sort: prefer real non-WindowsApps installs, 64-bit, with pip, then highest numeric (major, minor, patch)
    prefer_64 = _get_windows_arch() != "x86"
    valid.sort(
        key=lambda info: (
            not info.is_windows_apps,
            info.is_64bit if prefer_64 else True,
            info.has_pip,
            info.version,
        ),
        reverse=True,
    )
    return valid


def find_python_info(log_cb: Optional[Callable[[str], None]] = None) -> Optional[PythonInfo]:
    pythons = find_all_pythons(log_cb=log_cb)
    return pythons[0] if pythons else None


def find_python_executable(log_cb: Optional[Callable[[str], None]] = None) -> str:
    info = find_python_info(log_cb=log_cb)
    if info:
        return info.path
    return sys.executable if not getattr(sys, "frozen", False) else ""


def find_vs_cpp_build_tools(log_cb: Optional[Callable[[str], None]] = None) -> Tuple[bool, str]:
    """
    Verify Visual Studio C++ Build Tools (MSVC x86/x64 compiler workload) is actually installed.
    Avoids false positives from empty BuildTools directories or VS installations without VCTools.
    """
    pf_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))

    vswhere = pf_x86 / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if vswhere.is_file():
        res = _quick_run(
            [
                str(vswhere),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            timeout=15,
        )
        if res and res.returncode == 0 and res.stdout.strip():
            inst_path = Path(res.stdout.strip().splitlines()[0].strip())
            vcvars = inst_path / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            msvc_dir = inst_path / "VC" / "Tools" / "MSVC"
            if vcvars.is_file() or (msvc_dir.is_dir() and any(msvc_dir.iterdir())):
                if log_cb:
                    log_cb(f"[VS] vswhere detected C++ Build Tools at {inst_path}\n")
                return True, str(inst_path)
            if log_cb:
                log_cb(f"[VS] vswhere returned {inst_path} but VC compiler files missing\n")

    # Fallback scan for vcvars64.bat across VS versions and editions
    for base in (pf_x86, pf):
        vs_root = base / "Microsoft Visual Studio"
        if not vs_root.is_dir():
            continue
        for year in ("2026", "2025", "2022", "2019", "18"):
            for edition in ("BuildTools", "Community", "Professional", "Enterprise"):
                vcvars = vs_root / year / edition / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
                if vcvars.is_file():
                    inst_path = vs_root / year / edition
                    if log_cb:
                        log_cb(f"[VS] Found vcvars64.bat at {vcvars}\n")
                    return True, str(inst_path)

    return False, ""


def is_usbdk_installed() -> Optional[Path]:
    for env_var, default in (("ProgramFiles", r"C:\Program Files"), ("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        exe = Path(os.environ.get(env_var, default)) / "UsbDk" / "UsbDkController.exe"
        if exe.is_file():
            return exe.parent
    return None


def is_winfsp_installed() -> Optional[Path]:
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    for candidate in (pf86 / "WinFsp", pf / "WinFsp", pf / "WinFsp (x86)"):
        if candidate.is_dir() and any(candidate.iterdir()):
            return candidate
    return None


def find_uninstall_entries(name_substring: str) -> List[Dict[str, str]]:
    """Query Windows Uninstall registry keys for fallback native uninstall commands."""
    matches: List[Dict[str, str]] = []
    needle = name_substring.lower()
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                idx = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(root, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root, child_name) as item:
                            display_name = ""
                            try:
                                display_name, _ = winreg.QueryValueEx(item, "DisplayName")
                            except FileNotFoundError:
                                continue
                            if needle not in str(display_name).lower():
                                continue
                            entry = {"key": child_name, "DisplayName": str(display_name)}
                            for field_name in ("DisplayVersion", "UninstallString", "QuietUninstallString", "InstallLocation"):
                                try:
                                    val, _ = winreg.QueryValueEx(item, field_name)
                                    entry[field_name] = str(val)
                                except FileNotFoundError:
                                    pass
                            matches.append(entry)
                    except OSError:
                        continue
        except OSError:
            continue
    return matches


def collect_environment_diagnostics() -> str:
    lines: List[str] = ["=== Startup Environment Diagnostics ==="]
    lines.append(f"Installer Version : {VERSION} (Build {BUILD_ID})")
    lines.append(f"Execution Mode    : {'Frozen EXE' if getattr(sys, 'frozen', False) else 'Python Script'}")
    lines.append(f"Executable        : {sys.executable}")
    lines.append(f"Working Directory : {os.getcwd()}")
    lines.append(f"OS / Platform     : {platform.platform()} | Machine: {platform.machine()} | Arch: {os.environ.get('PROCESSOR_ARCHITECTURE', '?')}")
    try:
        win_ver = sys.getwindowsversion()
        lines.append(f"Windows Version   : {win_ver.major}.{win_ver.minor}.{win_ver.build}")
    except Exception:
        pass
    try:
        lines.append(f"Locale            : {locale.getlocale()} / preferred={locale.getpreferredencoding(False)}")
    except Exception:
        pass
    lines.append(f"User / Admin      : {os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')} | Admin={is_admin()}")

    sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
    try:
        total, used, free = shutil.disk_usage(sys_drive)
        lines.append(
            f"Disk ({sys_drive})      : {free / (1024**3):.2f} GB free / {total / (1024**3):.2f} GB total"
        )
    except Exception as e:
        lines.append(f"Disk ({sys_drive})      : unavailable ({e})")

    proxies = {k: os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY") if os.environ.get(k)}
    lines.append(f"Proxy Env Vars    : {proxies if proxies else 'None'}")

    sys_path, user_path = get_registry_paths()
    lines.append(f"Machine PATH      : {sys_path}")
    lines.append(f"User PATH         : {user_path}")
    lines.append(f"Process PATH      : {os.environ.get('PATH', '')}")

    winget_exe = find_winget_executable()
    if winget_exe:
        wv = _quick_run([winget_exe, "--version"], timeout=8)
        wver = wv.stdout.strip() if (wv and wv.returncode == 0) else "unknown"
        lines.append(f"Winget            : {winget_exe} ({wver})")
        ws = _quick_run([winget_exe, "source", "list"], timeout=10)
        if ws and ws.stdout.strip():
            compact = " | ".join(l.strip() for l in ws.stdout.splitlines() if l.strip())
            lines.append(f"Winget Sources    : {compact[:400]}")
    else:
        lines.append("Winget            : NOT FOUND")

    git_exe = find_git_executable()
    if git_exe:
        gv = _quick_run([git_exe, "--version"], timeout=5)
        lines.append(f"Git               : {git_exe} ({gv.stdout.strip() if gv else 'unknown'})")
    else:
        lines.append("Git               : NOT FOUND")

    pythons = find_all_pythons()
    if pythons:
        lines.append(f"Pythons Found ({len(pythons)}):")
        for idx, pi in enumerate(pythons, start=1):
            lines.append(f"  {idx}. {pi.version_str} -> {pi.path} [{pi.source}, winapps={pi.is_windows_apps}]")
    else:
        lines.append("Pythons Found     : NONE")

    vs_ok, vs_path = find_vs_cpp_build_tools()
    lines.append(f"VS C++ BuildTools : {'Found at ' + vs_path if vs_ok else 'NOT FOUND'}")
    lines.append(f"UsbDk             : {is_usbdk_installed() or 'NOT FOUND'}")
    lines.append(f"WinFsp            : {is_winfsp_installed() or 'NOT FOUND'}")

    inst_dir = get_install_dir()
    if (inst_dir / ".git").exists() and git_exe:
        rev = _quick_run([git_exe, "-C", str(inst_dir), "rev-parse", "--short", "HEAD"], timeout=5)
        lines.append(f"MTKClient Repo    : Present at {inst_dir} (HEAD={rev.stdout.strip() if rev else '?'})")
    else:
        lines.append(f"MTKClient Repo    : {'Directory exists (no .git)' if inst_dir.exists() else 'Not installed'}")

    lines.append(f"Install Manifest  : {'Present at ' + str(MANIFEST_FILE) if MANIFEST_FILE.exists() else 'None'}")
    lines.append("=======================================\n")
    return "\n".join(lines)


# ----------------------------- Install Manifest -----------------------------
class InstallManifest:
    """
    Persists what this installer actually installed (versus what already existed on the PC)
    so the granular uninstaller only pre-selects components we installed.
    """

    DEFAULT_COMPONENTS = (
        "git",
        "python",
        "usbdk",
        "winfsp",
        "vs_build_tools",
        "winget",
        "vclibs",
        "uixaml",
    )

    def __init__(self, path: Path = MANIFEST_FILE):
        self.path = path
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = self._default_data()
        self.loaded_from_disk = False
        self.load()

    @classmethod
    def _default_data(cls) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        return {
            "schema_version": 1,
            "installer_version": VERSION,
            "created_at": now,
            "updated_at": now,
            "install_dir": str(get_install_dir()),
            "runtime_dir": str(get_user_runtime_dir(create=False)),
            "mtkclient_ref": "",
            "mtkclient_commit": "",
            "added_to_path": False,
            "desktop_shortcut_path": "",
            "git_safe_directory_added": False,
            "pip_packages_installed": [],
            "components": {
                key: {
                    "installed_by_us": False,
                    "winget_id": "",
                    "method": "",
                    "version": "",
                    "path": "",
                }
                for key in cls.DEFAULT_COMPONENTS
            },
        }

    def load(self) -> bool:
        with self._lock:
            if not self.path.is_file():
                self.loaded_from_disk = False
                return False
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    merged = self._default_data()
                    for k, v in raw.items():
                        if k == "components" and isinstance(v, dict):
                            for ck, cv in v.items():
                                if isinstance(cv, dict):
                                    merged["components"].setdefault(ck, {}).update(cv)
                        else:
                            merged[k] = v
                    self.data = merged
                    self.loaded_from_disk = True
                    return True
            except Exception as e:
                log_to_file(f"Failed to read manifest {self.path} (resetting to defaults): {e}\n", "MANIFEST")
                self.data = self._default_data()
                self.loaded_from_disk = False
            return False

    def save(self) -> bool:
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.data["installer_version"] = VERSION
                self.data["updated_at"] = datetime.now(timezone.utc).isoformat()
                tmp = self.path.with_suffix(".json.tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, indent=2)
                os.replace(tmp, self.path)
                self.loaded_from_disk = True
                return True
            except Exception as e:
                log_to_file(f"Failed to save manifest {self.path}: {e}\n", "MANIFEST")
                return False

    def delete(self) -> None:
        with self._lock:
            try:
                if self.path.exists():
                    self.path.unlink()
                if self.path.parent.exists() and not any(self.path.parent.iterdir()):
                    self.path.parent.rmdir()
                self.loaded_from_disk = False
            except Exception as e:
                log_to_file(f"Failed to delete manifest: {e}\n", "MANIFEST")

    def mark_component(
        self,
        key: str,
        installed_by_us: bool,
        winget_id: str = "",
        method: str = "",
        version: str = "",
        path: str = "",
        preserve_installed_flag: bool = True,
    ) -> None:
        with self._lock:
            comp = self.data["components"].setdefault(
                key,
                {"installed_by_us": False, "winget_id": "", "method": "", "version": "", "path": ""},
            )
            # On re-runs / updates, preserve installed_by_us=True so uninstall still remembers we installed it
            if preserve_installed_flag and comp.get("installed_by_us"):
                comp["installed_by_us"] = True
            else:
                comp["installed_by_us"] = installed_by_us
            if winget_id:
                comp["winget_id"] = winget_id
            if method:
                comp["method"] = method
            if version:
                comp["version"] = version
            if path:
                comp["path"] = path
            self.save()

    def clear_component(self, key: str) -> None:
        with self._lock:
            if key in self.data["components"]:
                self.data["components"][key]["installed_by_us"] = False
                self.save()

    def was_installed_by_us(self, key: str) -> bool:
        return bool(self.data.get("components", {}).get(key, {}).get("installed_by_us", False))

    def get_component(self, key: str) -> Dict[str, Any]:
        return self.data.get("components", {}).get(key, {})

    def any_installed_by_us(self) -> bool:
        if any(c.get("installed_by_us") for c in self.data.get("components", {}).values()):
            return True
        return bool(
            self.data.get("added_to_path")
            or self.data.get("desktop_shortcut_path")
            or self.data.get("pip_packages_installed")
        )


# ----------------------------- GitHub Version Fetcher -----------------------------
def _http_get_json(url: str, timeout: float = GITHUB_API_TIMEOUT) -> Tuple[Optional[Any], str]:
    headers = {
        "User-Agent": f"mtkclient-windows-installer/{VERSION}",
        "Accept": "application/vnd.github+json",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw), ""
    except urllib.error.HTTPError as e:
        if e.code == 403 and (e.headers and e.headers.get("X-RateLimit-Remaining") == "0"):
            return None, "GitHub API rate limit exceeded (60 req/hr)"
        return None, f"HTTP {e.code} ({e.reason})"
    except (ssl.SSLError, urllib.error.URLError) as e:
        # Fallback to Windows curl.exe (uses Schannel cert store) when OpenSSL CA fails
        curl_exe = shutil.which("curl.exe") or shutil.which("curl")
        if curl_exe and is_ssl_related_error(e):
            res = _quick_run(
                [
                    curl_exe,
                    "-fsSL",
                    "--max-time",
                    str(int(timeout)),
                    "-H",
                    f"User-Agent: mtkclient-windows-installer/{VERSION}",
                    "-H",
                    "Accept: application/vnd.github+json",
                    url,
                ],
                timeout=timeout + 5,
            )
            if res and res.returncode == 0 and res.stdout.strip():
                try:
                    return json.loads(res.stdout), ""
                except Exception as je:
                    return None, f"Invalid JSON via curl: {je}"
        return None, str(e)
    except Exception as e:
        return None, str(e)


def parse_github_versions(
    releases_data: Optional[List[Dict[str, Any]]],
    tags_data: Optional[List[Dict[str, Any]]],
    commits_data: Optional[List[Dict[str, Any]]],
) -> List[VersionChoice]:
    choices: List[VersionChoice] = [
        VersionChoice(
            kind="latest",
            ref="main",
            label="Latest (main branch)",
            detail="Automatically tracks the latest commit on bkerler/mtkclient",
        )
    ]

    seen_tags = set()
    if isinstance(releases_data, list):
        for rel in releases_data:
            tag = (rel.get("tag_name") or "").strip()
            if not tag or tag in seen_tags:
                continue
            seen_tags.add(tag)
            pub = (rel.get("published_at") or rel.get("created_at") or "")[:10]
            name = (rel.get("name") or tag).strip()
            date_part = f" ({pub})" if pub else ""
            choices.append(
                VersionChoice(
                    kind="tag",
                    ref=tag,
                    label=f"Release: {tag}{date_part}",
                    detail=name,
                )
            )

    if isinstance(tags_data, list):
        for t in tags_data:
            tag = (t.get("name") or "").strip()
            if not tag or tag in seen_tags:
                continue
            seen_tags.add(tag)
            sha = ((t.get("commit") or {}).get("sha") or "")[:7]
            choices.append(
                VersionChoice(
                    kind="tag",
                    ref=tag,
                    label=f"Tag: {tag}" + (f" ({sha})" if sha else ""),
                    detail=f"Git tag {tag}",
                )
            )

    if isinstance(commits_data, list):
        for item in commits_data:
            sha = (item.get("sha") or "").strip()
            if not sha:
                continue
            short_sha = sha[:7]
            commit_obj = item.get("commit") or {}
            msg_first = (commit_obj.get("message") or "").splitlines()[0].strip() if commit_obj.get("message") else ""
            if len(msg_first) > 56:
                msg_first = msg_first[:53] + "..."
            date_str = ((commit_obj.get("committer") or commit_obj.get("author") or {}).get("date") or "")[:10]
            date_part = f" ({date_str})" if date_str else ""
            choices.append(
                VersionChoice(
                    kind="commit",
                    ref=sha,
                    label=f"Commit: {short_sha}{date_part} - {msg_first}",
                    detail=sha,
                )
            )

    choices.append(
        VersionChoice(
            kind="custom",
            ref="",
            label="Custom commit / tag / branch...",
            detail="Enter any commit hash, tag, or branch name manually",
        )
    )
    return choices


class GitHubVersionFetcher(QtCore.QThread):
    versions_ready = QtCore.pyqtSignal(list, str)  # List[VersionChoice], status_msg

    def run(self):
        errors: List[str] = []
        releases, tags, commits = None, None, None
        if not self.isInterruptionRequested():
            releases, err1 = _http_get_json(f"{MTKCLIENT_API_BASE}/releases?per_page=15")
            if err1:
                errors.append(f"releases: {err1}")
        if not self.isInterruptionRequested():
            tags, err2 = _http_get_json(f"{MTKCLIENT_API_BASE}/tags?per_page=15")
            if err2:
                errors.append(f"tags: {err2}")
        if not self.isInterruptionRequested():
            commits, err3 = _http_get_json(f"{MTKCLIENT_API_BASE}/commits?per_page=30")
            if err3:
                errors.append(f"commits: {err3}")
        if self.isInterruptionRequested():
            return

        choices = parse_github_versions(releases, tags, commits)
        if errors and not releases and not tags and not commits:
            status = f"Offline / API unavailable ({errors[0]}). Using Latest or Custom ref."
            log_to_file(f"[GITHUB] Failed to fetch versions: {'; '.join(errors)}\n", "DEBUG")
        else:
            rel_count = sum(1 for c in choices if c.kind == "tag")
            cmt_count = sum(1 for c in choices if c.kind == "commit")
            status = f"Loaded {rel_count} releases/tags and {cmt_count} recent commits."
            log_to_file(f"[GITHUB] {status}\n", "DEBUG")
        self.versions_ready.emit(choices, status)


# ----------------------------- Base Worker (Process, Downloader, Winget) -----------------------------
class BaseWorker(QtCore.QThread):
    progress_changed = QtCore.pyqtSignal(int)
    current_progress_changed = QtCore.pyqtSignal(int)
    current_progress_format_changed = QtCore.pyqtSignal(str)
    set_indeterminate = QtCore.pyqtSignal(bool)
    status_changed = QtCore.pyqtSignal(str)
    log_summary = QtCore.pyqtSignal(str)
    log_debug = QtCore.pyqtSignal(str)
    reboot_required = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_requested = False
        self._needs_reboot = False
        self._current_proc: Optional[subprocess.Popen] = None
        self._active_resp: Optional[Any] = None
        self._reader_threads: List[threading.Thread] = []
        self._kill_lock = threading.Lock()

    def _emit_summary(self, text: str) -> None:
        log_to_file(text, "SUMMARY")
        self.log_summary.emit(text)

    def _emit_debug(self, text: str) -> None:
        log_to_file(text, "DEBUG")
        self.log_debug.emit(text)

    def request_stop(self) -> None:
        self._stop_requested = True
        # Abort any in-flight urllib response stream so blocking reads wake immediately
        resp = self._active_resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        # Run process-tree termination off the GUI thread so Cancel stays responsive
        threading.Thread(target=self.kill_current_process_tree, daemon=True).start()

    def _interruptible_sleep(self, seconds: float) -> bool:
        """Sleep up to `seconds`, waking early if stop is requested. Returns False if cancelled."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self._stop_requested:
                return False
            time.sleep(min(0.2, max(0.01, deadline - time.monotonic())))
        return not self._stop_requested

    def kill_current_process_tree(self) -> None:
        with self._kill_lock:
            try:
                proc = self._current_proc
                if proc is None:
                    return
                pid = proc.pid
                # IMPORTANT: Run taskkill /T /F BEFORE proc.kill() while parent PID still exists,
                # otherwise grandchildren (e.g. git-remote-https.exe) become orphaned and keep running!
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=CREATE_NO_WINDOW,
                        timeout=10,
                    )
                except Exception:
                    pass
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            except Exception:
                pass

    def _run_proc(
        self,
        cmd: List[str],
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> CommandResult:
        if self._stop_requested:
            return CommandResult(-1, "", "Cancelled by user", cancelled=True)

        cmd_display = " ".join(f'"{c}"' if (" " in c or ";" in c) else c for c in cmd)
        self._emit_debug(f"[CMD] Running: {cmd_display} (cwd={cwd or os.getcwd()}, timeout={timeout}s)\n")
        start_ts = time.monotonic()

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env if env is not None else os.environ.copy(),
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as e:
            self._emit_debug(f"[CMD] Failed to start process: {e}\n")
            return CommandResult(-1, "", str(e), duration=time.monotonic() - start_ts)

        self._current_proc = proc
        if self._stop_requested:
            self.kill_current_process_tree()
            self._current_proc = None
            return CommandResult(-1, "", "Cancelled by user", duration=time.monotonic() - start_ts, cancelled=True)
        stdout_lines: List[str] = []
        stderr_lines: List[str] = []
        last_pct = [-1]
        last_throttled_bucket = [-1]
        active_pip_pkg = [""]
        size_dl_state: Dict[str, float] = {"start_ts": 0.0, "start_bytes": 0.0, "last_total": 0.0}
        pct_lock = threading.Lock()
        stop_time = time.monotonic() + timeout if timeout else None
        timed_out = False
        cancelled = False

        def emit_line(raw_line: str, collector: List[str], prefix: str, from_cr: bool) -> None:
            stripped = raw_line.strip()
            if not stripped:
                return

            # 1. Check curl progress meter rows (percentage, size, speed, ETA)
            curl_prog = parse_curl_progress_line(stripped)
            if curl_prog is not None:
                c_pct, c_label = curl_prog
                self.current_progress_format_changed.emit(c_label)
                if c_pct >= 0:
                    with pct_lock:
                        last_pct[0] = c_pct
                        self.current_progress_changed.emit(c_pct)
                        bucket = 20 if c_pct == 100 else (c_pct // 5)
                        if bucket != last_throttled_bucket[0]:
                            last_throttled_bucket[0] = bucket
                            line_out = stripped + "\n"
                            collector.append(line_out)
                            self._emit_debug(prefix + line_out)
                return

            if CURL_HEADER_RE.match(stripped):
                return

            # 2. Check Git --progress lines (Receiving objects, Resolving deltas, Updating files)
            git_prog = parse_git_progress_line(stripped)
            if git_prog is not None:
                g_pct, g_label = git_prog
                with pct_lock:
                    last_pct[0] = g_pct
                    self.current_progress_changed.emit(g_pct)
                    self.current_progress_format_changed.emit(g_label)
                    bucket = 10 if g_pct == 100 else (g_pct // 10)
                    if from_cr and bucket == last_throttled_bucket[0]:
                        return
                    last_throttled_bucket[0] = bucket
                line_out = stripped + "\n"
                collector.append(line_out)
                self._emit_debug(prefix + line_out)
                return

            # 3. Track pip package & phase transitions + live pip wheel download progress
            m_pip_dl = PIP_DOWNLOADING_FILE_RE.match(stripped)
            if m_pip_dl:
                pkg_fname = m_pip_dl.group(1).split("/")[-1]
                short_pkg = pkg_fname.split("-")[0][:28]
                active_pip_pkg[0] = short_pkg
                self.current_progress_format_changed.emit(f"pip: Downloading {short_pkg}...")
            elif PIP_BUILDING_WHEEL_RE.match(stripped):
                pkg_name = PIP_BUILDING_WHEEL_RE.match(stripped).group(1)
                self.set_indeterminate.emit(True)
                self.current_progress_format_changed.emit(f"pip: Building wheel for {pkg_name}...")
            elif PIP_INSTALLING_RE.match(stripped):
                self.set_indeterminate.emit(True)
                self.current_progress_format_changed.emit("pip: Installing collected packages...")

            pip_prog = parse_pip_progress_line(stripped, active_pkg=active_pip_pkg[0])
            if pip_prog is not None:
                p_pct, p_label = pip_prog
                with pct_lock:
                    last_pct[0] = p_pct
                    self.current_progress_changed.emit(p_pct)
                    self.current_progress_format_changed.emit(p_label)
                    bucket = 10 if p_pct == 100 else (p_pct // 10)
                    if bucket == last_throttled_bucket[0]:
                        return
                    last_throttled_bucket[0] = bucket
                line_out = stripped + "\n"
                collector.append(line_out)
                self._emit_debug(prefix + line_out)
                return

            # 4. Winget 'XX.X MB / YY.Y MB' download progress with live speed + ETA
            wg_size = parse_winget_size_progress_line(stripped)
            if wg_size is not None:
                cur_b, tot_b, cur_disp, tot_disp = wg_size
                pct = max(0, min(100, int(cur_b * 100 / tot_b)))
                now = time.monotonic()
                with pct_lock:
                    if size_dl_state["last_total"] != tot_b or cur_b < size_dl_state["start_bytes"]:
                        size_dl_state["start_ts"] = now
                        size_dl_state["start_bytes"] = cur_b
                        size_dl_state["last_total"] = tot_b
                        last_throttled_bucket[0] = -1
                    elapsed = max(0.1, now - size_dl_state["start_ts"])
                    speed = (cur_b - size_dl_state["start_bytes"]) / elapsed
                    parts = [f"{cur_disp} / {tot_disp}"]
                    if speed > 0:
                        parts.append(_format_speed(speed))
                        if cur_b < tot_b:
                            parts.append(f"ETA {_format_eta((tot_b - cur_b) / speed)}")
                    self.current_progress_changed.emit(pct)
                    self.current_progress_format_changed.emit(f"Downloading: {pct}% ({' | '.join(parts)})")
                    last_pct[0] = pct
                    bucket = 10 if pct == 100 else (pct // 10)
                    if from_cr and bucket == last_throttled_bucket[0]:
                        return
                    last_throttled_bucket[0] = bucket
                line_out = stripped + "\n"
                collector.append(line_out)
                self._emit_debug(prefix + line_out)
                return

            # 5. Winget transition from download to silent installer phase
            low_s = stripped.lower()
            if "starting package install" in low_s:
                self.set_indeterminate.emit(True)
                self.current_progress_format_changed.emit("Installing package...")
            elif "successfully verified installer hash" in low_s:
                self.current_progress_format_changed.emit("Verified installer hash; starting install...")

            # 6. Generic percentage fallback
            m = PCT_RE.search(stripped)
            if m:
                try:
                    pct = int(m.group(1))
                    if 0 <= pct <= 100:
                        with pct_lock:
                            if pct != last_pct[0]:
                                last_pct[0] = pct
                                self.current_progress_changed.emit(pct)
                except Exception:
                    pass

            # Filter pure spinner / block-bar spam from flooding debug log
            if from_cr and SPINNER_ONLY_RE.match(stripped):
                return
            line_out = stripped + "\n"
            collector.append(line_out)
            self._emit_debug(prefix + line_out)

        def reader(pipe, collector: List[str], prefix: str) -> None:
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            buf = ""
            try:
                fd = pipe.fileno()
                while True:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    text = decoder.decode(chunk, final=False)
                    buf += text
                    while True:
                        idx_n = buf.find("\n")
                        idx_r = buf.find("\r")
                        if idx_n == -1 and idx_r == -1:
                            break
                        if idx_n != -1 and (idx_r == -1 or idx_n < idx_r):
                            line, buf = buf[:idx_n], buf[idx_n + 1 :]
                            emit_line(line, collector, prefix, from_cr=False)
                        else:
                            line = buf[:idx_r]
                            # Collapse \r\n as single newline
                            if idx_r + 1 < len(buf) and buf[idx_r + 1] == "\n":
                                buf = buf[idx_r + 2 :]
                                emit_line(line, collector, prefix, from_cr=False)
                            else:
                                buf = buf[idx_r + 1 :]
                                emit_line(line, collector, prefix, from_cr=True)
                tail = decoder.decode(b"", final=True)
                buf += tail
                if buf.strip():
                    emit_line(buf, collector, prefix, from_cr=False)
            except Exception:
                if buf.strip():
                    emit_line(buf, collector, prefix, from_cr=False)

        t_out = threading.Thread(target=reader, args=(proc.stdout, stdout_lines, ""), daemon=True)
        t_err = threading.Thread(target=reader, args=(proc.stderr, stderr_lines, "[ERR] "), daemon=True)
        t_out.start()
        t_err.start()
        self._reader_threads = [t_out, t_err]

        try:
            while proc.poll() is None:
                if self._stop_requested:
                    cancelled = True
                    self.kill_current_process_tree()
                    break
                if stop_time and time.monotonic() > stop_time:
                    timed_out = True
                    self._emit_debug(f"[CMD] Timeout reached ({timeout}s), terminating PID {proc.pid}\n")
                    self.kill_current_process_tree()
                    break
                time.sleep(0.1)
        except Exception:
            pass

        if self._stop_requested:
            cancelled = True
            self.kill_current_process_tree()

        try:
            rc = proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                rc = proc.wait(timeout=2)
            except Exception:
                rc = -1

        if cancelled or timed_out:
            # Close pipes first so reader threads unblock immediately even if a child held handles
            try:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
            except Exception:
                pass
            for t in self._reader_threads:
                if t.is_alive():
                    t.join(timeout=1.5)
        else:
            for t in self._reader_threads:
                if t.is_alive():
                    t.join(timeout=3)
            try:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
            except Exception:
                pass

        self._reader_threads = []
        self._current_proc = None
        elapsed = time.monotonic() - start_ts
        tag = " [CANCELLED]" if cancelled else (" [TIMEOUT]" if timed_out else "")
        self._emit_debug(f"[CMD] Finished in {elapsed:.2f}s | exit={format_exit_code(rc)}{tag}\n")
        return CommandResult(rc, "".join(stdout_lines), "".join(stderr_lines), elapsed, timed_out, cancelled)

    # ---------- Robust Downloader ----------
    @staticmethod
    def validate_downloaded_file(
        file_path: Path,
        file_type: str = "binary",
        min_size_bytes: int = 1,
    ) -> Tuple[bool, str]:
        if not file_path.is_file():
            return False, "File missing after download"
        size = file_path.stat().st_size
        if size < min_size_bytes:
            return False, f"File too small ({size / (1024 * 1024):.2f} MB; expected at least {min_size_bytes / (1024 * 1024):.2f} MB)"

        try:
            with open(file_path, "rb") as f:
                header = f.read(8)
        except Exception as e:
            return False, f"Cannot read downloaded file: {e}"

        if header.lstrip().lower().startswith((b"<!doc", b"<html")):
            return False, "Downloaded an HTML error page instead of a binary package"

        if file_type in ("appx", "msixbundle", "zip"):
            if header[:2] != b"PK":
                return False, f"Invalid {file_type} header (not a ZIP/package archive)"
            try:
                with zipfile.ZipFile(file_path, "r") as zf:
                    names = {n.lower() for n in zf.namelist()}
                    if not names:
                        return False, f"Empty {file_type} archive"
                    if file_type == "msixbundle" and not any("appxbundlemanifest.xml" in n or "appxmanifest.xml" in n for n in names):
                        return False, "Archive missing AppxBundleManifest.xml"
                    if file_type == "appx" and not any("appxmanifest.xml" in n for n in names):
                        return False, "Archive missing AppxManifest.xml"
            except zipfile.BadZipFile as e:
                return False, f"Corrupted {file_type} archive: {e}"
        elif file_type == "exe":
            if header[:2] != b"MZ":
                return False, "Invalid EXE header (missing MZ signature)"
        elif file_type == "msi":
            if header[:4] != b"\xD0\xCF\x11\xE0":
                return False, "Invalid MSI header (not an OLE installer package)"

        return True, f"Validated {file_type} ({size / (1024 * 1024):.2f} MB)"

    def _download_once_urllib(
        self,
        url: str,
        part_path: Path,
        deadline: float,
    ) -> Tuple[bool, str, bool]:
        """
        Single download attempt into `part_path` with Range resume support.
        Returns (ok, message, retryable).
        """
        existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
        headers = {"User-Agent": f"mtkclient-windows-installer/{VERSION}"}
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"
            self._emit_debug(f"[DL] Attempting resume from byte {existing_bytes}: {url}\n")
        else:
            self._emit_debug(f"[DL] Starting download: {url}\n")

        remaining = max(5.0, deadline - time.monotonic())
        sock_timeout = min(SOCKET_READ_TIMEOUT, remaining)
        req = urllib.request.Request(url, headers=headers)

        try:
            with urllib.request.urlopen(req, timeout=sock_timeout) as resp:
                self._active_resp = resp
                status = getattr(resp, "status", None) or resp.getcode()
                content_type = (resp.getheader("Content-Type") or "").lower()
                self._emit_debug(f"[DL] HTTP {status} | Content-Type={content_type or 'unknown'} | Content-Length={resp.getheader('Content-Length')}\n")

                if "text/html" in content_type:
                    return False, "Server returned HTML page instead of binary file", False

                if status == 206 and existing_bytes > 0:
                    mode = "ab"
                    downloaded = existing_bytes
                    length_hdr = resp.getheader("Content-Length")
                    total = existing_bytes + int(length_hdr) if length_hdr and length_hdr.isdigit() else None
                else:
                    # Server sent full response (200) or ignored Range; restart cleanly
                    mode = "wb"
                    downloaded = 0
                    length_hdr = resp.getheader("Content-Length")
                    total = int(length_hdr) if length_hdr and length_hdr.isdigit() else None

                if total and total > 0:
                    self.set_indeterminate.emit(False)
                    last_pct = int(downloaded * 100 / total)
                    self.current_progress_changed.emit(min(100, last_pct))
                else:
                    self.set_indeterminate.emit(True)
                    last_pct = -1

                chunk_size = 64 * 1024
                dl_start = time.monotonic()
                session_bytes = 0
                last_fmt_ts = 0.0
                with open(part_path, mode) as f:
                    while True:
                        if self._stop_requested:
                            return False, "Cancelled by user", False
                        now = time.monotonic()
                        if now > deadline:
                            return False, "Overall download timeout exceeded", True
                        data = resp.read(chunk_size)
                        if not data:
                            break
                        f.write(data)
                        downloaded += len(data)
                        session_bytes += len(data)
                        elapsed = max(0.1, now - dl_start)
                        speed = session_bytes / elapsed
                        if total and total > 0:
                            pct = min(100, int(downloaded * 100 / total))
                            if pct != last_pct or (now - last_fmt_ts) >= 0.4:
                                last_pct = pct
                                last_fmt_ts = now
                                eta_str = _format_eta((total - downloaded) / speed) if speed > 0 else "--:--"
                                self.current_progress_changed.emit(pct)
                                self.current_progress_format_changed.emit(
                                    f"Downloading: {pct}% ({downloaded / (1024 * 1024):.1f}M / {total / (1024 * 1024):.1f}M | {_format_speed(speed)} | ETA {eta_str})"
                                )
                        elif (now - last_fmt_ts) >= 0.4:
                            last_fmt_ts = now
                            self.current_progress_format_changed.emit(
                                f"Downloading: {downloaded / (1024 * 1024):.1f}M ({_format_speed(speed)})"
                            )

                self.set_indeterminate.emit(False)
                if total is not None and downloaded < total:
                    return False, f"Truncated download ({downloaded}/{total} bytes)", True
                if downloaded == 0:
                    return False, "Empty (0-byte) download", True

                self.current_progress_changed.emit(100)
                self._emit_debug(f"[DL] Transfer finished: {downloaded} bytes\n")
                return True, f"Downloaded {downloaded / (1024 * 1024):.2f} MB", False

        except urllib.error.HTTPError as e:
            if e.code == 416 and existing_bytes > 0:
                # Range not satisfiable (stale .part file); wipe and retry
                try:
                    part_path.unlink()
                except Exception:
                    pass
                return False, "HTTP 416 (stale partial file cleared)", True
            body = ""
            try:
                body = e.read(512).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            self._emit_debug(f"[DL] HTTPError {e.code}: {body[:200]}\n")
            retryable = e.code not in NON_RETRYABLE_HTTP_CODES
            return False, f"HTTP {e.code} ({e.reason})", retryable

        except (ssl.SSLError, urllib.error.URLError) as e:
            if self._stop_requested:
                return False, "Cancelled by user", False
            err_str = str(e)
            self._emit_debug(f"[DL] Network/SSL error: {err_str}\n")
            if is_ssl_related_error(e):
                ok_curl, msg_curl = self._download_via_curl_fallback(url, part_path, deadline)
                if ok_curl:
                    return True, msg_curl, False
                if self._stop_requested or "cancelled" in msg_curl.lower():
                    return False, "Cancelled by user", False
                return False, f"SSL error ({err_str}); curl fallback failed ({msg_curl})", True
            return False, err_str, True

        except Exception as e:
            if self._stop_requested:
                return False, "Cancelled by user", False
            self._emit_debug(f"[DL] Download error: {e}\n")
            return False, str(e), True
        finally:
            self._active_resp = None

    def _download_via_curl_fallback(self, url: str, part_path: Path, deadline: float) -> Tuple[bool, str]:
        if self._stop_requested:
            return False, "Cancelled by user"
        curl_exe = shutil.which("curl.exe") or shutil.which("curl")
        if not curl_exe:
            return False, "curl.exe not found"
        self._emit_summary("TLS certificate issue detected with Python SSL; retrying via Windows Schannel (curl.exe)...\n")
        remaining = max(15, int(deadline - time.monotonic()))
        self.set_indeterminate.emit(True)
        self.current_progress_format_changed.emit("Connecting (curl)...")

        def run_curl(use_resume: bool) -> CommandResult:
            cmd = [
                curl_exe,
                "-fSL",
                "--connect-timeout",
                "30",
                "--max-time",
                str(remaining),
                "-A",
                f"mtkclient-windows-installer/{VERSION}",
            ]
            if use_resume and part_path.is_file() and part_path.stat().st_size > 0:
                cmd.extend(["-C", "-"])
            cmd.extend(["-o", str(part_path), url])
            return self._run_proc(cmd, timeout=remaining + 10)

        res = run_curl(use_resume=True)
        # Curl exit 33 = HTTP range error (server rejected resume or stale .part); wipe .part and retry fresh once
        if res.exitcode == 33 and not self._stop_requested:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            res = run_curl(use_resume=False)

        self.set_indeterminate.emit(False)
        if self._stop_requested or res.cancelled:
            return False, "Cancelled by user"
        if res.exitcode == 0 and part_path.is_file() and part_path.stat().st_size > 0:
            self.current_progress_changed.emit(100)
            return True, f"Downloaded via Schannel fallback ({part_path.stat().st_size / (1024 * 1024):.2f} MB)"
        return False, f"curl exit {res.exitcode}"

    def _download_and_validate(
        self,
        url: str,
        dest: Path,
        file_type: str = "binary",
        min_size_bytes: int = 1,
        max_attempts: int = 3,
        base_delay: float = 2.0,
        timeout: float = TIMEOUT_DOWNLOAD,
    ) -> Tuple[bool, str]:
        part_path = dest.with_name(dest.name + ".part")
        deadline = time.monotonic() + timeout
        last_msg = "Download failed"

        try:
            for attempt in range(1, max_attempts + 1):
                if self._stop_requested:
                    break
                if attempt > 1:
                    self._emit_summary(f"Download attempt {attempt}/{max_attempts}...\n")

                ok, msg, retryable = self._download_once_urllib(url, part_path, deadline)
                if ok:
                    val_ok, val_msg = self.validate_downloaded_file(part_path, file_type=file_type, min_size_bytes=min_size_bytes)
                    if val_ok:
                        try:
                            os.replace(part_path, dest)
                        except Exception as e:
                            last_msg = f"Failed to finalize downloaded file: {e}"
                            self._emit_debug(f"[DL] {last_msg}\n")
                            continue
                        self._emit_summary(f"{val_msg}\n")
                        return True, val_msg
                    # Validation failed -> remove corrupted .part before next attempt
                    last_msg = val_msg
                    self._emit_summary(f"[WARNING] Validation failed: {val_msg}\n")
                    try:
                        if part_path.exists():
                            part_path.unlink()
                    except Exception:
                        pass
                    retryable = True
                else:
                    last_msg = msg
                    self._emit_debug(f"[DL] Attempt {attempt}/{max_attempts} failed: {msg} (retryable={retryable})\n")
                    if not retryable:
                        break

                if attempt < max_attempts and not self._stop_requested:
                    delay = base_delay * (2 ** (attempt - 1))
                    self._emit_summary(f"Download failed ({last_msg}). Retrying in {delay:.0f}s...\n")
                    if not self._interruptible_sleep(delay):
                        last_msg = "Cancelled by user"
                        break

            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            return False, last_msg
        finally:
            self.current_progress_format_changed.emit("Current: %p%")

    # ---------- Centralized Winget Runner ----------
    @staticmethod
    def is_winget_source_error(res: CommandResult) -> bool:
        norm = normalize_exit_code(res.exitcode)
        if norm in WINGET_SOURCE_ERROR_CODES:
            return True
        combined = (res.stdout + "\n" + res.stderr).lower()
        return any(p in combined for p in WINGET_SOURCE_ERROR_PHRASES)

    @staticmethod
    def is_winget_already_installed(res: CommandResult) -> bool:
        norm = normalize_exit_code(res.exitcode)
        if norm in WINGET_ALREADY_INSTALLED_CODES:
            return True
        combined = (res.stdout + "\n" + res.stderr).lower()
        return any(p in combined for p in WINGET_ALREADY_INSTALLED_PHRASES)

    @staticmethod
    def is_winget_success(res: CommandResult, allow_already_installed: bool = True) -> bool:
        if res.exitcode in (0, 3010, 1641):
            return True
        if allow_already_installed and BaseWorker.is_winget_already_installed(res):
            return True
        return False

    def _reset_winget_sources(self) -> bool:
        winget_exe = find_winget_executable()
        if not winget_exe:
            return False
        self._emit_summary("Winget source appears corrupted or outdated. Resetting and refreshing winget sources...\n")
        res_reset = self._run_proc(
            [winget_exe, "source", "reset", "--force", "--disable-interactivity"],
            timeout=120,
        )
        res_update = self._run_proc(
            [winget_exe, "source", "update", "--disable-interactivity"],
            timeout=180,
        )
        if res_reset.exitcode == 0 and res_update.exitcode == 0:
            self._emit_summary("Winget sources reset and updated successfully.\n")
            return True
        self._emit_debug(
            f"[WINGET] Source reset/update finished with codes reset={format_exit_code(res_reset.exitcode)}, "
            f"update={format_exit_code(res_update.exitcode)}\n"
        )
        return res_update.exitcode == 0

    def _run_winget(
        self,
        args: List[str],
        timeout: float = TIMEOUT_WINGET,
        allow_source_reset: bool = True,
    ) -> CommandResult:
        if self._stop_requested:
            return CommandResult(-1, "", "Cancelled by user", cancelled=True)
        winget_exe = find_winget_executable()
        if not winget_exe:
            return CommandResult(-1, "", "winget executable not found")

        cmd = [winget_exe] + list(args)
        subcmd = args[0].lower() if args else ""
        if subcmd in ("install", "uninstall", "upgrade", "source", "list", "search") and "--disable-interactivity" not in cmd:
            cmd.append("--disable-interactivity")

        res = self._run_proc(cmd, timeout=timeout)
        if res.exitcode == 0 or res.cancelled:
            return res

        if allow_source_reset and self.is_winget_source_error(res):
            self._emit_summary(
                f"Winget reported a source error ({format_exit_code(res.exitcode)}). Attempting automatic source reset...\n"
            )
            self._reset_winget_sources()
            if self._stop_requested:
                return res
            self._emit_summary("Retrying winget command after source reset...\n")
            res = self._run_proc(cmd, timeout=timeout)
        return res

    def _resolve_latest_github_asset_url(self, api_url: str, pattern: str) -> Tuple[Optional[str], str]:
        data, err = _http_get_json(api_url, timeout=GITHUB_API_TIMEOUT)
        if not isinstance(data, dict):
            return None, err or "Empty GitHub API response"
        rx = re.compile(pattern, re.IGNORECASE)
        for asset in data.get("assets") or []:
            name = asset.get("name") or ""
            dl = asset.get("browser_download_url") or ""
            if dl and rx.search(name):
                return dl, name
        return None, f"No release asset matching {pattern}"


# ----------------------------- Installer Worker -----------------------------
class InstallerWorker(BaseWorker):
    step_started = QtCore.pyqtSignal(str, int)
    step_failed = QtCore.pyqtSignal(str, int)
    step_succeeded = QtCore.pyqtSignal(str, int)
    finished_all = QtCore.pyqtSignal()

    def __init__(
        self,
        start_from_step: int = 0,
        version_choice: Optional[VersionChoice] = None,
        manifest: Optional[InstallManifest] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._start_from_step = start_from_step
        self.version_choice = version_choice or VersionChoice("latest", "main", "Latest (main branch)")
        self.manifest = manifest or InstallManifest()
        self.python_info: Optional[PythonInfo] = None
        self.steps: List[Tuple[str, Callable[[], Tuple[bool, str]]]] = [
            (INSTALL_STEP_LABELS[0], self.step_ensure_winget),
            (INSTALL_STEP_LABELS[1], self.step_install_git_python),
            (INSTALL_STEP_LABELS[2], self.step_refresh_path),
            (INSTALL_STEP_LABELS[3], self.step_install_winfsp_usbdk),
            (INSTALL_STEP_LABELS[4], self.step_install_build_tools),
            (INSTALL_STEP_LABELS[5], self.step_clone_repo),
            (INSTALL_STEP_LABELS[6], self.step_pip_install_requirements),
            (INSTALL_STEP_LABELS[7], self.step_verify),
        ]

    def run(self):
        total = len(self.steps)
        if self._start_from_step == 0:
            self._emit_debug(collect_environment_diagnostics())
            lp_ok, lp_msg = enable_long_paths()
            self._emit_debug(f"[SYS] {lp_msg}\n")
            self._emit_summary(
                f"Target MTKClient version: {self.version_choice.label}"
                + (f" ({self.version_choice.ref})" if self.version_choice.ref else "")
                + "\n"
            )

        for idx, (label, fn) in enumerate(self.steps, start=1):
            step_index = idx - 1
            if step_index < self._start_from_step:
                continue
            if self._stop_requested:
                self._emit_summary("Operation cancelled by user.\n")
                return

            self.step_started.emit(label, step_index)
            self.progress_changed.emit(int(step_index / total * 100))
            self.current_progress_changed.emit(-1)
            self.current_progress_format_changed.emit("Current: %p%")
            self.set_indeterminate.emit(True)
            self.status_changed.emit(f"[{idx}/{total}] {label}")
            self._emit_summary(f"\n=== Step {idx}/{total}: {label} ===\n")

            try:
                ok, msg = fn()
            except Exception as e:
                self._emit_debug(f"[EXCEPTION] Unhandled error in step '{label}': {e!r}\n")
                ok, msg = False, f"Unexpected error: {e}"

            self.set_indeterminate.emit(False)
            if self._stop_requested:
                self._emit_summary("Operation cancelled by user.\n")
                return

            if ok:
                self._emit_summary(f"[OK] {msg}\n")
                self.step_succeeded.emit(label, step_index)
                self.progress_changed.emit(int(idx / total * 100))
            else:
                self._emit_summary(f"[FAILED] {msg}\n")
                self._emit_summary(f"Full debug log saved at: {LOGFILE}\n")
                self.step_failed.emit(label, step_index)
                return

        if self._needs_reboot:
            self.reboot_required.emit()
        self.progress_changed.emit(100)
        self.finished_all.emit()

    # ---------- Step 1: Ensure winget ----------
    def _resolve_winget_release_assets(self) -> Tuple[List[str], str, Optional[str]]:
        """
        Query microsoft/winget-cli latest release for matched msixbundle,
        DesktopAppInstaller_Dependencies.zip, and offline License1.xml (for LTSC/Server/Sandbox).
        """
        bundle_urls = list(WINGET_BUNDLE_URLS)
        deps_zip_url = WINGET_DEPS_ZIP_URL
        license_url: Optional[str] = None

        data, err = _http_get_json(WINGET_RELEASES_API, timeout=GITHUB_API_TIMEOUT)
        if isinstance(data, dict):
            tag = data.get("tag_name") or "latest"
            self._emit_debug(f"[WINGET] Resolved winget-cli latest release: {tag}\n")
            for asset in data.get("assets") or []:
                name = (asset.get("name") or "").strip()
                dl = (asset.get("browser_download_url") or "").strip()
                low = name.lower()
                if not dl:
                    continue
                if low.endswith(".msixbundle") and "desktopappinstaller" in low:
                    if dl in bundle_urls:
                        bundle_urls.remove(dl)
                    bundle_urls.insert(0, dl)
                elif low == "desktopappinstaller_dependencies.zip":
                    deps_zip_url = dl
                elif low.endswith("_license1.xml") or low.endswith("license1.xml"):
                    license_url = dl
        else:
            self._emit_debug(f"[WINGET] GitHub release query fell back to direct URLs ({err})\n")

        return bundle_urls, deps_zip_url, license_url

    def step_ensure_winget(self) -> Tuple[bool, str]:
        winget_exe = find_winget_executable()
        if winget_exe:
            ver_res = self._run_proc([winget_exe, "--version"], timeout=10)
            if self._stop_requested or ver_res.cancelled:
                return False, "Cancelled by user"
            ver_str = ver_res.stdout.strip()
            if ver_res.exitcode == 0 and ver_str:
                self.manifest.mark_component("winget", installed_by_us=False, winget_id="Microsoft.DesktopAppInstaller", version=ver_str, path=winget_exe)
                self._emit_summary(f"Found existing winget ({ver_str}) at {winget_exe}\n")
                return True, f"winget ready ({ver_str})"
            self._emit_summary(
                f"[WARNING] winget.exe found at {winget_exe}, but failed to run (exit {format_exit_code(ver_res.exitcode)}). "
                "Attempting App Installer repair/reinstall...\n"
            )

        self._emit_summary("winget not found or non-functional. Bootstrapping App Installer and matched framework dependencies...\n")
        temp_dir = Path(os.getenv("TEMP") or tempfile.gettempdir())
        arch = _get_windows_arch()
        bundle_urls, deps_zip_url, license_url = self._resolve_winget_release_assets()

        deps_zip = temp_dir / "DesktopAppInstaller_Dependencies.zip"
        deps_dir = temp_dir / "mtk_winget_deps"
        msix = temp_dir / "Microsoft.DesktopAppInstaller.msixbundle"
        license_xml = temp_dir / "DesktopAppInstaller_License1.xml"
        dep_paths: List[Path] = []
        install_ok = False
        last_res: Optional[CommandResult] = None

        try:
            # Substep 1/2: Download & extract official DesktopAppInstaller_Dependencies.zip
            # (contains exact matched VCLibs + WindowsAppRuntime.1.x / UI.Xaml required by latest winget)
            self._emit_summary(f"Substep 1/2: Downloading official winget dependencies bundle ({arch})...\n")
            ok_deps, msg_deps = self._download_and_validate(
                deps_zip_url,
                deps_zip,
                file_type="zip",
                min_size_bytes=5 * 1024 * 1024,
                max_attempts=3,
                base_delay=2.0,
            )
            if ok_deps:
                try:
                    dep_paths = extract_winget_dependencies(deps_zip, deps_dir, arch=arch)
                    self._emit_summary(
                        f"Extracted {len(dep_paths)} dependency package(s): "
                        + ", ".join(p.name for p in dep_paths)
                        + "\n"
                    )
                except Exception as e:
                    self._emit_summary(f"[WARNING] Failed to extract winget dependencies zip: {e}\n")
                    dep_paths = []
            else:
                self._emit_summary(f"[WARNING] Dependencies bundle download failed ({msg_deps}); falling back to standalone VCLibs/UI.Xaml.\n")

            # Fallback if official Dependencies.zip was unavailable
            if not dep_paths and not self._stop_requested:
                deps_dir.mkdir(parents=True, exist_ok=True)
                vclibs_arch_url = VCLIBS_URL_TEMPLATE.format(arch=arch)
                fallback_deps = [
                    ("VCLibs", vclibs_arch_url, f"Microsoft.VCLibs.{arch}.14.00.Desktop.appx"),
                ]
                if arch == "x64":
                    fallback_deps.append(("UI.Xaml", UIXAML_URL, "Microsoft.UI.Xaml.2.8.x64.appx"))
                for label, url, fname in fallback_deps:
                    if self._stop_requested:
                        return False, "Cancelled by user"
                    dst = deps_dir / fname
                    ok_f, msg_f = self._download_and_validate(
                        url, dst, file_type="appx", min_size_bytes=1 * 1024 * 1024, max_attempts=2, base_delay=1.5
                    )
                    if ok_f:
                        dep_paths.append(dst)
                    else:
                        self._emit_summary(f"{label} fallback download skipped ({msg_f}).\n")

            # Pre-install extracted framework dependencies (also passed via -DependencyPath below)
            for dp in dep_paths:
                if self._stop_requested:
                    return False, "Cancelled by user"
                self._emit_summary(f"Installing framework dependency: {dp.name}...\n")
                self.set_indeterminate.emit(True)
                self.current_progress_format_changed.emit(f"Installing dependency: {dp.name}...")
                ps_dep = f"Add-AppxPackage -Path '{_ps_single_quote_escape(str(dp))}' -ErrorAction Continue"
                res_dep = self._run_proc(_ps_run_cmd(ps_dep), timeout=120)
                if res_dep.exitcode == 0:
                    low_name = dp.name.lower()
                    if "vclibs" in low_name:
                        self.manifest.mark_component("vclibs", installed_by_us=True, method="appx")
                    elif "ui.xaml" in low_name:
                        self.manifest.mark_component("uixaml", installed_by_us=True, method="appx")

            # Download optional offline License1.xml for LTSC / Server / Sandbox provisioned install
            has_license = False
            if license_url and not self._stop_requested:
                ok_lic, _ = self._download_and_validate(
                    license_url, license_xml, file_type="binary", min_size_bytes=100, max_attempts=2, base_delay=1.0
                )
                has_license = ok_lic and license_xml.is_file()

            # Substep 2/2: Download & install App Installer (winget)
            self._emit_summary("Substep 2/2: Downloading and installing App Installer (winget)...\n")
            dep_array_ps = ", ".join(f"'{_ps_single_quote_escape(str(p))}'" for p in dep_paths)
            dep_arg = f" -DependencyPath @({dep_array_ps})" if dep_array_ps else ""
            prov_dep_arg = f" -DependencyPackagePath @({dep_array_ps})" if dep_array_ps else ""

            for idx, url in enumerate(bundle_urls, start=1):
                if self._stop_requested:
                    return False, "Cancelled by user"
                self._emit_summary(f"Download source {idx}/{len(bundle_urls)}: {url}\n")
                ok_dl, msg_dl = self._download_and_validate(
                    url,
                    msix,
                    file_type="msixbundle",
                    min_size_bytes=5 * 1024 * 1024,
                    max_attempts=3,
                    base_delay=2.0,
                )
                if not ok_dl:
                    self._emit_summary(f"Source {idx} failed: {msg_dl}\n")
                    continue

                self._emit_summary("Installing validated App Installer package with framework dependencies...\n")
                self.set_indeterminate.emit(True)
                self.current_progress_format_changed.emit("Installing App Installer (winget)...")
                msix_q = _ps_single_quote_escape(str(msix))

                # Attempt 1: Standard Add-AppxPackage with -DependencyPath
                ps_install = f"Add-AppxPackage -Path '{msix_q}'{dep_arg} -ErrorAction Stop"
                last_res = self._run_proc(_ps_run_cmd(ps_install), timeout=TIMEOUT_WINGET)
                if self._stop_requested or last_res.cancelled:
                    return False, "Cancelled by user"
                if last_res.exitcode == 0:
                    install_ok = True
                    break

                err_txt = (last_res.stderr or "") + "\n" + (last_res.stdout or "")
                if "0x80073CF0" in err_txt or "0x80070570" in err_txt:
                    self._emit_summary("[WARNING] Package reported corrupted by Windows; trying next download source...\n")
                    continue

                # Attempt 2: Provisioned offline install (official Microsoft method for Windows LTSC, Server, & Sandbox)
                if not self._stop_requested:
                    self._emit_summary("Standard AppX install failed; trying provisioned installation (for LTSC / Server / Sandbox)...\n")
                    self.current_progress_format_changed.emit("Provisioning App Installer (LTSC/Sandbox)...")
                    lic_arg = (
                        f" -LicensePath '{_ps_single_quote_escape(str(license_xml))}'"
                        if has_license
                        else " -SkipLicense"
                    )
                    ps_prov = (
                        f"Add-AppxProvisionedPackage -Online -PackagePath '{msix_q}'{prov_dep_arg}{lic_arg} -ErrorAction Stop; "
                        "Add-AppxPackage -RegisterByFamilyName -MainPackage Microsoft.DesktopAppInstaller_8wekyb3d8bbwe -ErrorAction SilentlyContinue"
                    )
                    prov_res = self._run_proc(_ps_run_cmd(ps_prov), timeout=TIMEOUT_WINGET)
                    if self._stop_requested or prov_res.cancelled:
                        return False, "Cancelled by user"
                    if prov_res.exitcode == 0:
                        install_ok = True
                        break
                    last_res = prov_res

                # Attempt 3: Remove any conflicting App Installer package and retry once (only if not missing-framework)
                if not self._stop_requested and "0x80073CF3" not in err_txt:
                    self._emit_summary("Removing conflicting App Installer package and retrying...\n")
                    ps_rm = "Get-AppxPackage Microsoft.DesktopAppInstaller | Remove-AppxPackage -ErrorAction SilentlyContinue"
                    self._run_proc(_ps_run_cmd(ps_rm), timeout=45)
                    if not self._interruptible_sleep(2.0):
                        return False, "Cancelled by user"
                    last_res = self._run_proc(_ps_run_cmd(ps_install), timeout=TIMEOUT_WINGET)
                    if self._stop_requested or last_res.cancelled:
                        return False, "Cancelled by user"
                    if last_res.exitcode == 0:
                        install_ok = True
                        break

                # Do not waste minutes re-downloading 200+ MB from a mirror if the bundle itself was valid
                break
        finally:
            for p in (msix, deps_zip, license_xml):
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
            rmtree_force(deps_dir)

        if not install_ok:
            raw_err = ((last_res.stderr or "") + "\n" + (last_res.stdout or "")) if last_res else ""
            err_lower = raw_err.lower()
            if "sideload" in err_lower or "policy" in err_lower:
                return False, "App sideloading is blocked by Windows policy. Enable Developer Mode / sideloading in Windows Settings."
            if "0x80073cf3" in err_lower:
                fw = re.search(r'framework\s+"([^"]+)"', raw_err, re.IGNORECASE)
                fw_hint = f" (missing framework: {fw.group(1)})" if fw else ""
                return False, f"App Installer dependency error (0x80073CF3){fw_hint}. Check Debug log or install 'App Installer' from Microsoft Store."
            if "0x80073cf0" in err_lower or "0x80070570" in err_lower:
                return False, "Windows rejected downloaded App Installer packages as corrupted. Check disk health or install from https://aka.ms/getwinget."
            return False, "Failed to bootstrap winget. Install 'App Installer' manually from Microsoft Store or https://aka.ms/getwinget."

        self._emit_summary("Waiting for winget package registration...\n")
        for attempt in range(1, 5):
            if not self._interruptible_sleep(2.0):
                return False, "Cancelled by user"
            refresh_environment_path()
            winget_exe = find_winget_executable()
            if winget_exe:
                self.manifest.mark_component(
                    "winget",
                    installed_by_us=True,
                    winget_id="Microsoft.DesktopAppInstaller",
                    method="appx",
                    path=winget_exe,
                )
                return True, f"winget installed and located at {winget_exe}"
            self._emit_summary(f"Waiting for winget PATH registration ({attempt}/4)...\n")

        return False, "App Installer installed, but winget.exe is not accessible yet. Reboot Windows and retry."

    # ---------- Step 2: Install Git & Python ----------
    def _discover_winget_python_candidates(self) -> List[str]:
        """Query winget for the latest stable Python.Python.3.x package IDs, falling back to known IDs."""
        fallback = ["Python.Python.3.14", "Python.Python.3.13", "Python.Python.3.12"]
        res = self._run_winget(
            ["search", "--id", "Python.Python.3.", "--source", "winget", "--accept-source-agreements"],
            timeout=90,
            allow_source_reset=True,
        )
        if res.exitcode != 0:
            return fallback
        ids = set(re.findall(r"\bPython\.Python\.3\.(\d+)\b", res.stdout))
        if not ids:
            return fallback
        minors = sorted((int(m) for m in ids if int(m) >= 10), reverse=True)
        discovered = [f"Python.Python.3.{m}" for m in minors[:3]]
        for fb in fallback:
            if fb not in discovered:
                discovered.append(fb)
        return discovered

    def step_install_git_python(self) -> Tuple[bool, str]:
        git_exe = find_git_executable()
        git_ver = None
        if git_exe:
            gv = _quick_run([git_exe, "--version"], timeout=5)
            git_ver = gv.stdout.strip() if (gv and gv.returncode == 0) else None

        py_info = find_python_info(log_cb=self._emit_debug)

        if git_ver:
            self._emit_summary(f"Found existing Git: {git_ver} ({git_exe})\n")
            self.manifest.mark_component("git", installed_by_us=False, winget_id="Git.Git", version=git_ver, path=git_exe or "")
        if py_info:
            self.python_info = py_info
            self._emit_summary(f"Found existing Python: {py_info.version_str} ({py_info.path})\n")
            self.manifest.mark_component("python", installed_by_us=False, version=py_info.version_str, path=py_info.path)

        if git_ver and py_info:
            return True, f"Git ({git_ver}) and {py_info.version_str} already installed"

        if not find_winget_executable():
            return False, "winget is not available. Retry Step 1."

        self._emit_summary("Refreshing winget package sources...\n")
        src_res = self._run_winget(["source", "update"], timeout=120, allow_source_reset=True)
        if self._stop_requested or src_res.cancelled:
            return False, "Cancelled by user"
        if src_res.exitcode != 0:
            self._emit_debug(f"[WINGET] source update returned {format_exit_code(src_res.exitcode)}; continuing.\n")

        # Install Git if missing
        if not git_ver:
            if self._stop_requested:
                return False, "Cancelled by user"
            self._emit_summary("Installing Git via winget...\n")
            res_git = self._run_winget(
                [
                    "install",
                    "--id",
                    "Git.Git",
                    "--source",
                    "winget",
                    "-e",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                ],
                timeout=TIMEOUT_WINGET,
                allow_source_reset=True,
            )
            if self._stop_requested or res_git.cancelled:
                return False, "Cancelled by user"
            if not self.is_winget_success(res_git, allow_already_installed=True):
                return False, f"Git install failed: {format_exit_code(res_git.exitcode)}"
            if res_git.exitcode in (3010, 1641):
                self._needs_reboot = True
            self.manifest.mark_component(
                "git",
                installed_by_us=not self.is_winget_already_installed(res_git),
                winget_id="Git.Git",
                method="winget",
            )

        # Install Python if missing (no upper version cap)
        if not py_info:
            if self._stop_requested:
                return False, "Cancelled by user"
            candidates = self._discover_winget_python_candidates()
            self._emit_debug(f"[PY] Winget Python install candidates: {candidates}\n")
            installed_py_id = ""
            py_already = False
            last_py_res: Optional[CommandResult] = None

            for py_id in candidates:
                if self._stop_requested:
                    return False, "Cancelled by user"
                self._emit_summary(f"Installing {py_id} via winget...\n")
                cmd = [
                    "install",
                    "--id",
                    py_id,
                    "--source",
                    "winget",
                    "-e",
                    "--scope",
                    "machine",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                    "--override",
                    "/passive PrependPath=1 Include_test=0",
                ]
                last_py_res = self._run_winget(cmd, timeout=TIMEOUT_WINGET, allow_source_reset=True)
                if self._stop_requested or last_py_res.cancelled:
                    return False, "Cancelled by user"
                if self.is_winget_success(last_py_res, allow_already_installed=True):
                    if last_py_res.exitcode in (3010, 1641):
                        self._needs_reboot = True
                    installed_py_id = py_id
                    py_already = self.is_winget_already_installed(last_py_res)
                    break
                self._emit_summary(f"{py_id} install returned {format_exit_code(last_py_res.exitcode)}; trying next version...\n")

            if not installed_py_id:
                code_info = format_exit_code(last_py_res.exitcode) if last_py_res else "unknown"
                return False, f"Python installation failed ({code_info}). Check Debug tab for details."

            self.manifest.mark_component(
                "python",
                installed_by_us=not py_already,
                winget_id=installed_py_id,
                method="winget",
            )

        # Refresh PATH BEFORE re-verifying installed tools!
        self._emit_summary("Refreshing PATH and verifying Git & Python...\n")
        refresh_environment_path()

        new_git = find_git_executable()
        if new_git:
            gv = _quick_run([new_git, "--version"], timeout=5)
            ver = gv.stdout.strip() if gv else "installed"
            self._emit_summary(f"Verified Git: {ver} ({new_git})\n")
            self.manifest.mark_component("git", installed_by_us=False, winget_id="Git.Git", version=ver, path=new_git, preserve_installed_flag=True)
        else:
            self._emit_summary("[WARNING] Git installed but not found yet; will re-check in PATH refresh step.\n")

        new_py = find_python_info(log_cb=self._emit_debug)
        if not new_py:
            # Give Windows Installer a brief moment to finish registry/file commits
            self._interruptible_sleep(2.0)
            refresh_environment_path()
            new_py = find_python_info(log_cb=self._emit_debug)

        if not new_py:
            return False, (
                "Python installation completed, but no working python.exe was found on disk or in PATH. "
                "Please reboot Windows and click 'Retry Failed Step'."
            )

        self.python_info = new_py
        py_dir = str(Path(new_py.path).parent)
        scripts_dir = str(Path(new_py.path).parent / "Scripts")
        prepend_process_path(scripts_dir)
        prepend_process_path(py_dir)
        self.manifest.mark_component(
            "python",
            installed_by_us=False,
            version=new_py.version_str,
            path=new_py.path,
            preserve_installed_flag=True,
        )
        self._emit_summary(f"Verified Python: {new_py.version_str} at {new_py.path}\n")
        return True, f"Git and {new_py.version_str} ready"

    # ---------- Step 3: Refresh Environment PATH ----------
    def step_refresh_path(self) -> Tuple[bool, str]:
        self._emit_summary("Reloading Machine and User PATH while preserving runtime tool paths...\n")
        extra: List[str] = []
        if self.python_info:
            py_parent = Path(self.python_info.path).parent
            extra.extend([str(py_parent), str(py_parent / "Scripts")])

        ok, msg = refresh_environment_path(extra_paths=extra)
        if not ok:
            return False, msg

        winget_exe = find_winget_executable()
        git_exe = find_git_executable()
        py_info = find_python_info(log_cb=self._emit_debug)
        if py_info:
            self.python_info = py_info
            prepend_process_path(str(Path(py_info.path).parent / "Scripts"))
            prepend_process_path(str(Path(py_info.path).parent))

        self._emit_summary(
            f"Resolved tools -> winget: {winget_exe or 'NOT FOUND'} | "
            f"git: {git_exe or 'NOT FOUND'} | "
            f"python: {py_info.path if py_info else 'NOT FOUND'}\n"
        )
        return True, f"PATH refreshed (winget={'OK' if winget_exe else 'missing'}, git={'OK' if git_exe else 'missing'}, python={'OK' if py_info else 'missing'})"

    # ---------- Step 4: Install WinFsp & UsbDk ----------
    def _install_msi_fallback(self, name: str, api_url: str, asset_regex: str) -> Tuple[bool, str]:
        self._emit_summary(f"Attempting direct GitHub release MSI fallback for {name}...\n")
        dl_url, asset_name = self._resolve_latest_github_asset_url(api_url, asset_regex)
        if not dl_url:
            return False, f"Could not resolve {name} release URL ({asset_name})"

        temp_msi = Path(os.getenv("TEMP") or tempfile.gettempdir()) / asset_name
        ok_dl, msg_dl = self._download_and_validate(
            dl_url, temp_msi, file_type="msi", min_size_bytes=200 * 1024, max_attempts=3
        )
        if not ok_dl:
            return False, f"{name} MSI download failed: {msg_dl}"

        self._emit_summary(f"Installing {asset_name} silently via msiexec...\n")
        self.set_indeterminate.emit(True)
        self.current_progress_format_changed.emit(f"Installing {name} (msiexec)...")
        res = self._run_proc(["msiexec", "/i", str(temp_msi), "/qn", "/norestart"], timeout=300)
        self.current_progress_format_changed.emit("Current: %p%")
        try:
            temp_msi.unlink()
        except Exception:
            pass

        if res.exitcode in (0, 3010, 1641):
            if res.exitcode in (3010, 1641):
                self._needs_reboot = True
            return True, f"{name} installed via direct MSI"
        return False, f"msiexec failed for {name}: {format_exit_code(res.exitcode)}"

    def step_install_winfsp_usbdk(self) -> Tuple[bool, str]:
        winget_exe = find_winget_executable()
        if not winget_exe:
            refresh_environment_path()
            winget_exe = find_winget_executable()

        # UsbDk
        usbdk_dir = is_usbdk_installed()
        if usbdk_dir:
            self._emit_summary(f"UsbDk already installed at {usbdk_dir}.\n")
            self.manifest.mark_component("usbdk", installed_by_us=False, winget_id="daynix.UsbDk", path=str(usbdk_dir))
        else:
            usbdk_ok = False
            usbdk_method = ""
            if winget_exe:
                self._emit_summary("Installing UsbDk driver via winget...\n")
                res = self._run_winget(
                    [
                        "install",
                        "--id",
                        "daynix.UsbDk",
                        "--source",
                        "winget",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ],
                    timeout=TIMEOUT_WINGET,
                    allow_source_reset=True,
                )
                if self._stop_requested or res.cancelled:
                    return False, "Cancelled by user"
                if self.is_winget_success(res, allow_already_installed=True):
                    usbdk_ok = True
                    usbdk_method = "winget"
                    if not self.is_winget_already_installed(res):
                        self._needs_reboot = True
                else:
                    self._emit_summary(f"[WARNING] Winget UsbDk install failed ({format_exit_code(res.exitcode)}).\n")

            if self._stop_requested:
                return False, "Cancelled by user"
            if not usbdk_ok:
                usbdk_regex = r"UsbDk.*x86\.msi$" if _get_windows_arch() == "x86" else r"UsbDk.*x64\.msi$"
                fb_ok, fb_msg = self._install_msi_fallback("UsbDk", USBDK_RELEASES_API, usbdk_regex)
                if self._stop_requested:
                    return False, "Cancelled by user"
                if fb_ok:
                    usbdk_ok = True
                    usbdk_method = "msi"
                    self._needs_reboot = True
                    self._emit_summary(f"{fb_msg}\n")
                else:
                    return False, f"UsbDk installation failed ({fb_msg}). Winget available: {bool(winget_exe)}."

            self.manifest.mark_component(
                "usbdk",
                installed_by_us=True,
                winget_id="daynix.UsbDk",
                method=usbdk_method,
                path=str(is_usbdk_installed() or ""),
            )

        if self._stop_requested:
            return False, "Cancelled by user"

        # WinFsp
        winfsp_dir = is_winfsp_installed()
        if winfsp_dir:
            self._emit_summary(f"WinFsp already installed at {winfsp_dir}.\n")
            self.manifest.mark_component("winfsp", installed_by_us=False, winget_id="WinFsp.WinFsp", path=str(winfsp_dir))
        else:
            winfsp_ok = False
            winfsp_method = ""
            if winget_exe:
                self._emit_summary("Installing WinFsp via winget...\n")
                res = self._run_winget(
                    [
                        "install",
                        "--id",
                        "WinFsp.WinFsp",
                        "--source",
                        "winget",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ],
                    timeout=TIMEOUT_WINGET,
                    allow_source_reset=True,
                )
                if self._stop_requested or res.cancelled:
                    return False, "Cancelled by user"
                if self.is_winget_success(res, allow_already_installed=True):
                    winfsp_ok = True
                    winfsp_method = "winget"
                    if res.exitcode in (3010, 1641):
                        self._needs_reboot = True
                else:
                    self._emit_summary(f"[WARNING] Winget WinFsp install failed ({format_exit_code(res.exitcode)}).\n")

            if self._stop_requested:
                return False, "Cancelled by user"
            if not winfsp_ok:
                fb_ok, fb_msg = self._install_msi_fallback("WinFsp", WINFSP_RELEASES_API, r"winfsp-.*\.msi$")
                if self._stop_requested:
                    return False, "Cancelled by user"
                if fb_ok:
                    winfsp_ok = True
                    winfsp_method = "msi"
                    self._emit_summary(f"{fb_msg}\n")
                else:
                    return False, f"WinFsp installation failed ({fb_msg}). Winget available: {bool(winget_exe)}."

            self.manifest.mark_component(
                "winfsp",
                installed_by_us=True,
                winget_id="WinFsp.WinFsp",
                method=winfsp_method,
                path=str(is_winfsp_installed() or ""),
            )

        return True, "UsbDk and WinFsp ready"

    # ---------- Step 5: Install Visual Studio Build Tools ----------
    def step_install_build_tools(self) -> Tuple[bool, str]:
        vs_ok, vs_path = find_vs_cpp_build_tools(log_cb=self._emit_debug)
        if vs_ok:
            self._emit_summary(f"Visual Studio C++ Build Tools already installed at {vs_path}.\n")
            self.manifest.mark_component(
                "vs_build_tools",
                installed_by_us=False,
                winget_id="Microsoft.VisualStudio.2022.BuildTools",
                path=vs_path,
            )
            return True, "VS C++ Build Tools already installed"

        self.set_indeterminate.emit(True)
        self._emit_summary("Checking disk space for Visual Studio C++ Build Tools...\n")
        try:
            sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
            _, _, free = shutil.disk_usage(sys_drive)
            free_gb = free / (1024 ** 3)
            if free_gb < 4.0:
                return False, f"Insufficient disk space on {sys_drive}. Need at least 6 GB recommended (4 GB minimum), only {free_gb:.1f} GB free."
            if free_gb < 6.0:
                self._emit_summary(f"[WARNING] Low disk space ({free_gb:.1f} GB free). C++ Build Tools + Windows SDK typically need ~6 GB.\n")
        except Exception as e:
            self._emit_debug(f"[DISK] Could not check free space: {e}\n")

        vs_override = "--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
        installed = False
        method = ""
        last_err = ""

        def _on_vs_progress(pct: int, label: str) -> None:
            if pct >= 0:
                self.current_progress_changed.emit(pct)
            else:
                self.set_indeterminate.emit(True)
            self.current_progress_format_changed.emit(label)

        winget_exe = find_winget_executable()
        if winget_exe:
            self._emit_summary("Installing Visual Studio 2022 Build Tools (Desktop C++ workload + Windows SDK) via winget...\n")
            self._emit_summary("This is a large download (~2-5 GB) and may take 10-30 minutes. Live download/install telemetry is tracked below.\n")
            vs_monitor = VSBuildToolsProgressMonitor(on_progress=_on_vs_progress, on_debug=self._emit_debug)
            vs_monitor.start()
            try:
                res = self._run_winget(
                    [
                        "install",
                        "--id",
                        "Microsoft.VisualStudio.2022.BuildTools",
                        "--source",
                        "winget",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                        "--override",
                        vs_override,
                    ],
                    timeout=TIMEOUT_VS,
                    allow_source_reset=True,
                )
            finally:
                vs_monitor.stop()
                self.current_progress_format_changed.emit("Current: %p%")

            if self._stop_requested or res.cancelled:
                return False, "Cancelled by user"

            if self.is_winget_success(res, allow_already_installed=False):
                installed = True
                method = "winget"
                if res.exitcode in (3010, 1641):
                    self._needs_reboot = True
            elif self.is_winget_already_installed(res):
                vs_now, _ = find_vs_cpp_build_tools(log_cb=self._emit_debug)
                if vs_now:
                    installed = True
                    method = "winget"
                else:
                    last_err = "VS Build Tools package exists without C++ workload"
                    self._emit_summary(
                        "VS Build Tools is already installed without the Desktop C++ workload; "
                        "using Microsoft bootstrapper to add VCTools + Windows SDK...\n"
                    )
            else:
                last_err = f"winget exit {format_exit_code(res.exitcode)}"
                self._emit_summary(f"[WARNING] Winget VS Build Tools install failed ({last_err}). Trying Microsoft direct bootstrapper...\n")

        # Direct fallback to official Microsoft aka.ms bootstrapper
        if not installed and not self._stop_requested:
            temp_exe = Path(os.getenv("TEMP") or tempfile.gettempdir()) / "vs_BuildTools.exe"
            ok_dl, msg_dl = self._download_and_validate(
                VS_BUILDTOOLS_DIRECT_URL,
                temp_exe,
                file_type="exe",
                min_size_bytes=1 * 1024 * 1024,
                max_attempts=3,
            )
            if ok_dl:
                self._emit_summary("Running vs_BuildTools.exe directly (quiet C++ workload + Windows SDK)...\n")
                vs_monitor = VSBuildToolsProgressMonitor(on_progress=_on_vs_progress, on_debug=self._emit_debug)
                vs_monitor.start()
                try:
                    res_direct = self._run_proc(
                        [
                            str(temp_exe),
                            "--quiet",
                            "--wait",
                            "--norestart",
                            "--add",
                            "Microsoft.VisualStudio.Workload.VCTools",
                            "--includeRecommended",
                        ],
                        timeout=TIMEOUT_VS,
                    )
                finally:
                    vs_monitor.stop()
                    self.current_progress_format_changed.emit("Current: %p%")
                try:
                    temp_exe.unlink()
                except Exception:
                    pass
                if self._stop_requested or res_direct.cancelled:
                    return False, "Cancelled by user"
                if res_direct.exitcode in (0, 3010, 1641):
                    installed = True
                    method = "direct"
                    if res_direct.exitcode in (3010, 1641):
                        self._needs_reboot = True
                else:
                    last_err = f"vs_BuildTools.exe exit {format_exit_code(res_direct.exitcode)}"
            else:
                last_err = f"Direct download failed: {msg_dl}"

        # Re-verify C++ toolchain after install
        vs_ok_after, vs_path_after = find_vs_cpp_build_tools(log_cb=self._emit_debug)
        if vs_ok_after:
            self.manifest.mark_component(
                "vs_build_tools",
                installed_by_us=True,
                winget_id="Microsoft.VisualStudio.2022.BuildTools",
                method=method or "winget",
                path=vs_path_after,
            )
            return True, f"VS C++ Build Tools installed ({vs_path_after})"

        if installed:
            self._needs_reboot = True
            self.manifest.mark_component(
                "vs_build_tools",
                installed_by_us=True,
                winget_id="Microsoft.VisualStudio.2022.BuildTools",
                method=method or "winget",
            )
            return True, "VS Build Tools install finished (reboot required to finalize C++ tools)"

        return False, f"VS Build Tools installation failed ({last_err or 'unknown error'})"

    # ---------- Step 6: Clone / Update MTKClient Repo ----------
    def _run_git(self, git_exe: str, args: List[str], cwd: Optional[str] = None, timeout: float = 300) -> CommandResult:
        if self._stop_requested:
            return CommandResult(-1, "", "Cancelled by user", cancelled=True)
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        res = self._run_proc([git_exe] + args, cwd=cwd, env=env, timeout=timeout)
        if res.exitcode == 0 or res.cancelled or self._stop_requested:
            return res

        err_lower = (res.stderr + "\n" + res.stdout).lower()
        ssl_indicators = (
            "ssl certificate",
            "unable to get local issuer",
            "certificate verify failed",
            "schannel",
            "openssl",
            "gnutls",
            "sec_e_",
        )
        if any(s in err_lower for s in ssl_indicators):
            self._emit_summary("Git hit an SSL certificate error; retrying with Windows Schannel SSL backend...\n")
            res = self._run_proc([git_exe, "-c", "http.sslBackend=schannel"] + args, cwd=cwd, env=env, timeout=timeout)
        return res

    def _get_repo_head_info(self, git_exe: str, repo_dir: Path) -> Tuple[str, str, str]:
        """Returns (full_sha, short_sha, friendly_ref)."""
        r_full = _quick_run([git_exe, "-C", str(repo_dir), "rev-parse", "HEAD"], timeout=5)
        full_sha = r_full.stdout.strip() if (r_full and r_full.returncode == 0) else ""
        short_sha = full_sha[:7] if full_sha else "unknown"

        r_branch = _quick_run([git_exe, "-C", str(repo_dir), "symbolic-ref", "--short", "HEAD"], timeout=5)
        if r_branch and r_branch.returncode == 0 and r_branch.stdout.strip():
            return full_sha, short_sha, r_branch.stdout.strip()
        r_tag = _quick_run([git_exe, "-C", str(repo_dir), "describe", "--tags", "--exact-match", "HEAD"], timeout=5)
        if r_tag and r_tag.returncode == 0 and r_tag.stdout.strip():
            return full_sha, short_sha, f"tag {r_tag.stdout.strip()}"
        return full_sha, short_sha, "detached HEAD"

    def _detect_default_branch(self, git_exe: str, repo_dir: Path) -> str:
        res = _quick_run([git_exe, "-C", str(repo_dir), "symbolic-ref", "refs/remotes/origin/HEAD"], timeout=5)
        if res and res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().rsplit("/", 1)[-1]
        for candidate in ("main", "master"):
            chk = _quick_run([git_exe, "-C", str(repo_dir), "rev-parse", "--verify", f"origin/{candidate}"], timeout=5)
            if chk and chk.returncode == 0:
                return candidate
        return "main"

    def step_clone_repo(self) -> Tuple[bool, str]:
        git_exe = find_git_executable()
        if not git_exe:
            return False, "git not found in PATH"

        target = get_install_dir()
        choice = self.version_choice
        if choice.kind != "latest":
            ref_ok, ref_res = validate_git_ref(choice.ref)
            if not ref_ok:
                return False, f"Invalid MTKClient version ref '{choice.ref}': {ref_res}"
        self.set_indeterminate.emit(True)

        def verify_repo_ok(t: Path) -> bool:
            return (t / "mtk_gui.py").exists() or (t / "mtkclient" / "mtk_main.py").exists()

        is_valid_repo = False
        if (target / ".git").exists():
            check = self._run_git(git_exe, ["rev-parse", "--git-dir"], cwd=str(target), timeout=15)
            if check.exitcode == 0 and verify_repo_ok(target):
                is_valid_repo = True
            else:
                self._emit_summary("Incomplete or corrupted local MTKClient repo detected; performing clean re-clone...\n")
                rmtree_force(target)

        action_summary = ""
        if is_valid_repo:
            old_full, old_short, old_ref = self._get_repo_head_info(git_exe, target)
            self._emit_summary(
                f"MTKClient already exists at {target} (current: {old_short} / {old_ref}). Checking for updates...\n"
            )
            # Ensure origin URL and full branch refspec so any branch/tag/commit can be fetched
            self._run_git(git_exe, ["remote", "set-url", "origin", MTKCLIENT_REPO_URL], cwd=str(target), timeout=15)
            self._run_git(git_exe, ["config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"], cwd=str(target), timeout=15)
            if self._stop_requested:
                return False, "Cancelled by user"

            if choice.kind == "latest":
                res_fetch = self._run_git(git_exe, ["fetch", "--progress", "--tags", "origin"], cwd=str(target), timeout=300)
                if self._stop_requested or res_fetch.cancelled:
                    return False, "Cancelled by user"
                if res_fetch.exitcode != 0:
                    return False, f"Git fetch failed while checking for updates (exit {res_fetch.exitcode})"

                default_branch = self._detect_default_branch(git_exe, target)
                r_remote = _quick_run([git_exe, "-C", str(target), "rev-parse", f"origin/{default_branch}"], timeout=5)
                remote_full = r_remote.stdout.strip() if (r_remote and r_remote.returncode == 0) else ""
                remote_short = remote_full[:7] if remote_full else "latest"

                if remote_full and old_full == remote_full and old_ref == default_branch:
                    self._emit_summary(f"MTKClient is already up to date ({old_short} on {default_branch}).\n")
                    action_summary = f"MTKClient already up to date ({old_short})"
                else:
                    self._emit_summary(
                        f"Update available for MTKClient ({old_short} -> {remote_short} on {default_branch}). Updating...\n"
                    )
                    co = self._run_git(git_exe, ["checkout", "--force", "-B", default_branch, f"origin/{default_branch}"], cwd=str(target), timeout=120)
                    if self._stop_requested or co.cancelled:
                        return False, "Cancelled by user"
                    if co.exitcode != 0:
                        return False, f"Failed to update MTKClient to origin/{default_branch} (exit {co.exitcode})"
                    action_summary = f"MTKClient updated ({old_short} -> {remote_short})"
            else:
                target_ref = choice.ref.strip()
                if not target_ref:
                    return False, "No custom commit, tag, or branch specified."
                self._emit_summary(f"Fetching requested version '{target_ref}'...\n")
                # Fetch tags and attempt direct fetch of target ref/commit
                r_tags = self._run_git(git_exe, ["fetch", "--progress", "--tags", "origin"], cwd=str(target), timeout=300)
                if self._stop_requested or r_tags.cancelled:
                    return False, "Cancelled by user"
                res_spec = self._run_git(git_exe, ["fetch", "--progress", "origin", target_ref], cwd=str(target), timeout=300)
                if self._stop_requested or res_spec.cancelled:
                    return False, "Cancelled by user"

                # Verify if git knows this revision; also check origin/<ref> for remote branch names
                rev_chk = _quick_run([git_exe, "-C", str(target), "rev-parse", "--verify", f"{target_ref}^{{commit}}"], timeout=5)
                if not rev_chk or rev_chk.returncode != 0:
                    branch_chk = _quick_run([git_exe, "-C", str(target), "rev-parse", "--verify", f"origin/{target_ref}^{{commit}}"], timeout=5)
                    if branch_chk and branch_chk.returncode == 0:
                        rev_chk = branch_chk
                        target_ref = f"origin/{target_ref}"
                if not rev_chk or rev_chk.returncode != 0:
                    shallow_file = target / ".git" / "shallow"
                    if shallow_file.exists():
                        self._emit_summary("Expanding shallow clone history to locate requested commit...\n")
                        r_unsh = self._run_git(git_exe, ["fetch", "--progress", "--unshallow", "origin"], cwd=str(target), timeout=600)
                        if self._stop_requested or r_unsh.cancelled:
                            return False, "Cancelled by user"
                    rev_chk = _quick_run([git_exe, "-C", str(target), "rev-parse", "--verify", f"{target_ref}^{{commit}}"], timeout=5)
                    if (not rev_chk or rev_chk.returncode != 0) and res_spec.exitcode == 0:
                        rev_chk = _quick_run([git_exe, "-C", str(target), "rev-parse", "--verify", "FETCH_HEAD^{commit}"], timeout=5)
                        if rev_chk and rev_chk.returncode == 0:
                            target_ref = rev_chk.stdout.strip()

                resolved_sha = rev_chk.stdout.strip() if (rev_chk and rev_chk.returncode == 0) else ""
                if not resolved_sha:
                    return False, f"Requested version/commit '{choice.ref}' was not found in repository."

                if resolved_sha == old_full:
                    self._emit_summary(f"MTKClient is already at requested version ({choice.label} / {old_short}).\n")
                    action_summary = f"MTKClient already at {old_short}"
                else:
                    self._emit_summary(f"Switching MTKClient from {old_short} to {choice.label} ({resolved_sha[:7]})...\n")
                    co = self._run_git(git_exe, ["checkout", "--force", target_ref], cwd=str(target), timeout=120)
                    if self._stop_requested or co.cancelled:
                        return False, "Cancelled by user"
                    if co.exitcode != 0:
                        return False, f"Git checkout '{target_ref}' failed (exit {co.exitcode})"
                    action_summary = f"MTKClient switched to {choice.ref} ({resolved_sha[:7]})"
        else:
            # Fresh clone
            self._emit_summary(f"Cloning MTKClient ({choice.label}) into {target}...\n")
            self._emit_summary("This may take 1-5 minutes depending on connection speed.\n")

            clone_ok = False
            last_code = -1

            if choice.kind == "latest":
                attempts = [
                    ["clone", "--progress", "--depth", "1", MTKCLIENT_REPO_URL, str(target)],
                    ["clone", "--progress", MTKCLIENT_REPO_URL, str(target)],
                ]
                for idx, args in enumerate(attempts, start=1):
                    if self._stop_requested:
                        rmtree_force(target)
                        return False, "Cancelled by user"
                    rmtree_force(target)
                    target.mkdir(parents=True, exist_ok=True)
                    self._emit_summary(f"Git clone attempt {idx}/{len(attempts)}...\n")
                    res = self._run_git(git_exe, args, timeout=600)
                    if self._stop_requested or res.cancelled:
                        rmtree_force(target)
                        return False, "Cancelled by user"
                    last_code = res.exitcode
                    if res.exitcode == 0 and verify_repo_ok(target):
                        clone_ok = True
                        break
            else:
                target_ref = choice.ref.strip()
                if not target_ref:
                    return False, "No custom commit, tag, or branch specified."

                # Attempt 1: fast shallow fetch of specific tag/commit/branch
                rmtree_force(target)
                target.mkdir(parents=True, exist_ok=True)
                self._emit_summary(f"Fetching version '{target_ref}' (fast targeted fetch)...\n")
                r1 = self._run_git(git_exe, ["init"], cwd=str(target), timeout=30)
                r2 = self._run_git(git_exe, ["remote", "add", "origin", MTKCLIENT_REPO_URL], cwd=str(target), timeout=30)
                r3 = self._run_git(git_exe, ["fetch", "--progress", "--depth", "1", "origin", target_ref], cwd=str(target), timeout=600)
                if self._stop_requested or r3.cancelled:
                    rmtree_force(target)
                    return False, "Cancelled by user"
                if r1.exitcode == 0 and r2.exitcode == 0 and r3.exitcode == 0:
                    r4 = self._run_git(git_exe, ["checkout", "FETCH_HEAD"], cwd=str(target), timeout=120)
                    if self._stop_requested or r4.cancelled:
                        rmtree_force(target)
                        return False, "Cancelled by user"
                    last_code = r4.exitcode
                    if r4.exitcode == 0 and verify_repo_ok(target):
                        clone_ok = True

                # Attempt 2: full clone + checkout (handles arbitrary older commit SHAs that servers disallow shallow-fetching)
                if not clone_ok and not self._stop_requested:
                    self._emit_summary("Targeted shallow fetch unavailable for this ref; performing full clone and checkout...\n")
                    rmtree_force(target)
                    target.mkdir(parents=True, exist_ok=True)
                    rc_full = self._run_git(git_exe, ["clone", "--progress", MTKCLIENT_REPO_URL, str(target)], timeout=600)
                    if self._stop_requested or rc_full.cancelled:
                        rmtree_force(target)
                        return False, "Cancelled by user"
                    last_code = rc_full.exitcode
                    if rc_full.exitcode == 0:
                        rc_co = self._run_git(git_exe, ["checkout", "--force", target_ref], cwd=str(target), timeout=120)
                        if self._stop_requested or rc_co.cancelled:
                            rmtree_force(target)
                            return False, "Cancelled by user"
                        last_code = rc_co.exitcode
                        if rc_co.exitcode == 0 and verify_repo_ok(target):
                            clone_ok = True

            if self._stop_requested:
                rmtree_force(target)
                return False, "Cancelled by user"
            if not clone_ok:
                return False, f"Git clone/checkout failed (exit code {last_code}). Check Debug tab for details."
            _, new_short, _ = self._get_repo_head_info(git_exe, target)
            action_summary = f"Repository cloned ({choice.label} @ {new_short})"

        # Record checked-out commit in manifest
        final_full, final_short, final_ref = self._get_repo_head_info(git_exe, target)
        self.manifest.data["install_dir"] = str(target)
        self.manifest.data["mtkclient_ref"] = choice.ref or final_ref
        self.manifest.data["mtkclient_commit"] = final_full
        self.manifest.save()

        # Configure git safe.directory cleanly (replace-all avoids duplicate entries)
        if self._stop_requested:
            return False, "Cancelled by user"
        self._emit_summary("Configuring git safe.directory...\n")
        posix_target = str(target).replace("\\", "/")
        safe_res = self._run_git(git_exe, ["config", "--system", "--replace-all", "safe.directory", posix_target], timeout=15)
        if self._stop_requested or safe_res.cancelled:
            return False, "Cancelled by user"
        if safe_res.exitcode == 0:
            self.manifest.data["git_safe_directory_added"] = True
            self.manifest.save()

        # Set locale-independent folder permissions (*S-1-5-32-544 = Builtin Administrators on ALL Windows languages)
        if self._stop_requested:
            return False, "Cancelled by user"
        self._emit_summary("Configuring folder permissions for current user and Administrators...\n")
        current_user = os.environ.get("USERNAME", "")
        user_domain = os.environ.get("USERDOMAIN", "")
        user_principal = f"{user_domain}\\{current_user}" if (user_domain and current_user) else current_user

        res_admin = self._run_proc(
            ["icacls", str(target), "/grant", "*S-1-5-32-544:(OI)(CI)F", "/T", "/Q"],
            timeout=120,
        )
        res_user = None
        if user_principal:
            res_user = self._run_proc(
                ["icacls", str(target), "/grant", f"{user_principal}:(OI)(CI)M", "/T", "/Q"],
                timeout=120,
            )
            if res_user.exitcode != 0 and current_user and user_principal != current_user:
                res_user = self._run_proc(
                    ["icacls", str(target), "/grant", f"{current_user}:(OI)(CI)M", "/T", "/Q"],
                    timeout=120,
                )

        if res_admin.exitcode == 0 and (res_user is None or res_user.exitcode == 0):
            self._emit_summary("Folder permissions configured.\n")
        else:
            self._emit_summary(
                f"[WARNING] icacls returned admin={res_admin.exitcode}, user={res_user.exitcode if res_user else 'skipped'}.\n"
            )

        self.set_indeterminate.emit(False)
        return True, f"{action_summary} (HEAD: {final_short})"

    # ---------- Step 7: Install Python Requirements ----------
    @staticmethod
    def diagnose_pip_failure(stdout: str, stderr: str) -> str:
        combined = stdout + "\n" + stderr
        lower = combined.lower()
        hints: List[str] = []

        failed_wheels = re.findall(r"failed building wheel for ([^\s\r\n]+)", combined, re.IGNORECASE)
        if failed_wheels:
            hints.append(f"Failed building wheel(s): {', '.join(dict.fromkeys(failed_wheels))}")

        if "microsoft visual c++ 14.0 or greater is required" in lower or "vcvarsall.bat" in lower:
            hints.append("MSVC C++ compiler not detected by setuptools. Verify Visual Studio Build Tools C++ workload is installed and reboot.")
        if "no matching distribution found for" in lower:
            m = re.search(r"no matching distribution found for ([^\r\n]+)", combined, re.IGNORECASE)
            hints.append(f"No compatible package distribution: {m.group(1).strip() if m else 'unknown'}")
        if "ssl:" in lower or "certificate_verify_failed" in lower:
            hints.append("TLS/SSL certificate verification error (proxy, antivirus HTTPS inspection, or system clock).")
        if "permissionerror" in lower or "access is denied" in lower:
            hints.append("Permission denied writing to Python site-packages (close running Python apps or check antivirus).")
        if "read timed out" in lower or "connectionerror" in lower or "newconnectionerror" in lower:
            hints.append("Network connection dropped while downloading from PyPI.")

        # Extract last concrete ERROR line
        err_lines = [l.strip() for l in combined.splitlines() if "error:" in l.lower()]
        if err_lines:
            hints.append(f"Last error: {err_lines[-1][:240]}")

        return " | ".join(hints) if hints else "Check Debug tab for full pip output."

    def _snapshot_pip_packages(self, py_exec: str) -> Dict[str, str]:
        res = _quick_run([py_exec, "-m", "pip", "list", "--format=freeze"], timeout=30)
        pkgs: Dict[str, str] = {}
        if res and res.returncode == 0:
            for line in res.stdout.splitlines():
                if "==" in line:
                    name, ver = line.strip().split("==", 1)
                    pkgs[name.lower()] = ver
        return pkgs

    def step_pip_install_requirements(self) -> Tuple[bool, str]:
        py_info = self.python_info or find_python_info(log_cb=self._emit_debug)
        if not py_info:
            refresh_environment_path()
            py_info = find_python_info(log_cb=self._emit_debug)
        if not py_info:
            return False, "No working Python 3 executable found. Reboot Windows and retry."

        self.python_info = py_info
        py_exec = py_info.path
        self._emit_summary(f"Using {py_info.version_str} at {py_exec}\n")

        reqs = get_install_dir() / "requirements.txt"
        if not reqs.is_file():
            return False, f"requirements.txt not found at {reqs}"

        pip_env = os.environ.copy()
        pip_env["PIP_NO_INPUT"] = "1"
        pip_env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        pip_env.pop("PIP_REQUIRE_VIRTUALENV", None)

        before_pkgs = self._snapshot_pip_packages(py_exec)

        # Ensure pip is available on this interpreter (handles stripped/minimal Python installs)
        if not py_info.has_pip:
            self._emit_summary("pip module missing in detected Python; bootstrapping via ensurepip...\n")
            ep = self._run_proc([py_exec, "-m", "ensurepip", "--upgrade"], env=pip_env, timeout=180)
            if self._stop_requested or ep.cancelled:
                return False, "Cancelled by user"

        def _run_pip_with_fallbacks(base_args: List[str], cwd: Optional[str], timeout: float) -> CommandResult:
            active_args = list(base_args)
            r = self._run_proc([py_exec, "-m", "pip"] + active_args, cwd=cwd, env=pip_env, timeout=timeout)
            if r.exitcode == 0 or r.cancelled or self._stop_requested:
                return r
            combined_low = (r.stdout + "\n" + r.stderr).lower()
            # Compatibility fallback for older pip (<22) lacking --progress-bar on
            if "--progress-bar" in active_args and ("no such option: --progress-bar" in combined_low or "invalid choice: 'on'" in combined_low):
                cleaned = []
                skip_next = False
                for arg in active_args:
                    if skip_next:
                        skip_next = False
                        continue
                    if arg == "--progress-bar":
                        skip_next = True
                        continue
                    cleaned.append(arg)
                active_args = cleaned
                self._emit_summary("Older pip detected; retrying without --progress-bar flag...\n")
                r = self._run_proc([py_exec, "-m", "pip"] + active_args, cwd=cwd, env=pip_env, timeout=timeout)
                if r.exitcode == 0 or r.cancelled or self._stop_requested:
                    return r
                combined_low = (r.stdout + "\n" + r.stderr).lower()
            # Safe Windows Schannel OS truststore fallback (pip >= 24.2) on corporate/sandbox TLS cert errors
            if any(tok in combined_low for tok in ("ssl:", "certificate_verify_failed", "sslcertverificationerror")):
                self._emit_summary("pip hit a TLS certificate error; retrying with Windows OS certificate store (--use-feature=truststore)...\n")
                r = self._run_proc(
                    [py_exec, "-m", "pip"] + active_args + ["--use-feature=truststore"],
                    cwd=cwd,
                    env=pip_env,
                    timeout=timeout,
                )
            return r

        self._emit_summary("Upgrading pip, setuptools, and wheel...\n")
        self.current_progress_format_changed.emit("pip: Upgrading pip, setuptools, wheel...")
        res_up = _run_pip_with_fallbacks(
            ["install", "--progress-bar", "on", "--upgrade", "pip", "setuptools", "wheel"],
            cwd=None,
            timeout=300,
        )
        if self._stop_requested or res_up.cancelled:
            self.current_progress_format_changed.emit("Current: %p%")
            return False, "Cancelled by user"
        if res_up.exitcode != 0:
            self._emit_summary(f"[WARNING] pip tooling upgrade exited with {res_up.exitcode}; continuing with requirements install.\n")

        self._emit_summary(f"Installing Python requirements from {reqs} (this may take several minutes)...\n")
        self.current_progress_format_changed.emit("pip: Resolving requirements...")
        res = _run_pip_with_fallbacks(
            ["install", "--progress-bar", "on", "--prefer-binary", "-r", str(reqs)],
            cwd=str(reqs.parent),
            timeout=PIP_TIMEOUT,
        )
        self.current_progress_format_changed.emit("Current: %p%")
        if self._stop_requested or res.cancelled:
            return False, "Cancelled by user"

        if res.exitcode == 0:
            after_pkgs = self._snapshot_pip_packages(py_exec)
            added = sorted(set(after_pkgs.keys()) - set(before_pkgs.keys()))
            if added:
                existing_tracked = set(self.manifest.data.get("pip_packages_installed") or [])
                existing_tracked.update(added)
                self.manifest.data["pip_packages_installed"] = sorted(existing_tracked)
                self.manifest.save()
                self._emit_debug(f"[PIP] Recorded {len(added)} newly installed packages in manifest.\n")
            return True, f"All Python requirements installed ({py_info.version_str})"

        diag = self.diagnose_pip_failure(res.stdout, res.stderr)
        self._emit_summary(f"Diagnosis: {diag}\n")
        return False, f"Package installation failed (exit code {res.exitcode}): {diag}"

    # ---------- Step 8: Verify Installation ----------
    def step_verify(self) -> Tuple[bool, str]:
        failures: List[str] = []
        warnings: List[str] = []

        py_info = self.python_info or find_python_info(log_cb=self._emit_debug)
        if not py_info:
            failures.append("Python executable not found")
        else:
            self._emit_summary(f"Python: {py_info.version_str} ({py_info.path})\n")
            # Smoke-test core runtime imports (supports both pycryptodomex 'Cryptodome' and pycryptodome 'Crypto')
            smoke = self._run_proc(
                [
                    py_info.path,
                    "-c",
                    "import usb, colorama\ntry:\n import Cryptodome\nexcept ImportError:\n import Crypto\nprint('CORE_IMPORTS_OK')",
                ],
                timeout=20,
            )
            if self._stop_requested or smoke.cancelled:
                return False, "Cancelled by user"
            if smoke.exitcode != 0 or "CORE_IMPORTS_OK" not in smoke.stdout:
                failures.append("Core Python dependencies (pyusb/pycryptodome/colorama) failed import check")
            else:
                self._emit_summary("Core Python imports verified (pyusb, pycryptodome, colorama).\n")

            gui_chk = self._run_proc(
                [
                    py_info.path,
                    "-c",
                    "try:\n import PySide6\n print('GUI_OK')\nexcept ImportError:\n import PyQt6\n print('GUI_OK')",
                ],
                timeout=20,
            )
            if gui_chk.exitcode != 0 or "GUI_OK" not in gui_chk.stdout:
                warnings.append("Neither PySide6 nor PyQt6 is importable (CLI works, GUI may fail)")

        git_exe = find_git_executable()
        if not git_exe:
            failures.append("Git not found in PATH")
        else:
            self._emit_summary(f"Git: {git_exe}\n")

        mtkclient_path = get_install_dir()
        if not mtkclient_path.is_dir():
            failures.append("MTKClient directory missing")
        else:
            for req_file in ("mtk_gui.py", "requirements.txt", "mtkclient/__init__.py"):
                if not (mtkclient_path / req_file).exists():
                    failures.append(f"{req_file} missing")
            if git_exe and (mtkclient_path / ".git").exists():
                _, short_sha, ref_desc = self._get_repo_head_info(git_exe, mtkclient_path)
                self._emit_summary(f"MTKClient repo: {mtkclient_path} ({short_sha} / {ref_desc})\n")

        if not is_usbdk_installed():
            warnings.append("UsbDk not detected")
        if not is_winfsp_installed():
            warnings.append("WinFsp not detected")

        for w in warnings:
            self._emit_summary(f"[WARNING] {w}\n")

        if failures:
            return False, "Verification failed: " + "; ".join(failures)

        suffix = f" ({len(warnings)} warning(s))" if warnings else ""
        return True, f"All components verified successfully{suffix}."


# ----------------------------- Uninstaller Planning & Worker -----------------------------
def build_uninstall_items(manifest: InstallManifest) -> List[UninstallItem]:
    """
    Build the granular list of removable components with descriptions, detection state,
    whether our installer installed them, and safety warnings.
    """
    items: List[UninstallItem] = []

    install_dir = Path(manifest.data.get("install_dir") or str(get_install_dir()))
    runtime_dir = Path(manifest.data.get("runtime_dir") or str(get_user_runtime_dir(create=False)))
    mtk_exists = install_dir.exists() or runtime_dir.exists()
    items.append(
        UninstallItem(
            key="mtkclient_files",
            title="MTKClient Application & Runtime Files",
            description=f"Deletes {install_dir} and user runtime/log folder {runtime_dir}.",
            detected=mtk_exists,
            installed_by_us=mtk_exists,
            status_text="Installed" if mtk_exists else "Not found",
            default_checked=mtk_exists,
        )
    )

    shortcut_path = Path(manifest.data.get("desktop_shortcut_path") or str(get_desktop_dir() / "MTKClient.lnk"))
    path_has_mtk = _is_dir_in_machine_path(install_dir)
    shortcut_exists = shortcut_path.exists()
    env_detected = path_has_mtk or shortcut_exists or bool(manifest.data.get("git_safe_directory_added"))
    items.append(
        UninstallItem(
            key="path_and_shortcut",
            title="Desktop Shortcut, System PATH Entry & Git safe.directory",
            description="Removes MTKClient.lnk from Desktop, removes MTKClient from system PATH, and cleans the git safe.directory entry.",
            detected=env_detected,
            installed_by_us=env_detected,
            status_text="Configured" if env_detected else "Not configured",
            default_checked=env_detected,
            extra={"shortcut_path": str(shortcut_path), "install_dir": str(install_dir)},
        )
    )

    pip_pkgs = list(manifest.data.get("pip_packages_installed") or [])
    items.append(
        UninstallItem(
            key="pip_packages",
            title=f"MTKClient Python Packages ({len(pip_pkgs)} tracked)",
            description="Uninstalls pip packages added by this installer (only runs if you keep Python installed; skipped automatically if Python is uninstalled).",
            detected=bool(pip_pkgs),
            installed_by_us=bool(pip_pkgs),
            status_text=f"{len(pip_pkgs)} packages tracked" if pip_pkgs else "None tracked",
            default_checked=bool(pip_pkgs),
            extra={"packages": pip_pkgs},
        )
    )

    def dep_item(
        key: str,
        title: str,
        desc: str,
        detected_path: str,
        default_winget_id: str,
        extra_warning: str = "",
        force_unchecked: bool = False,
    ) -> UninstallItem:
        comp = manifest.get_component(key)
        by_us = bool(comp.get("installed_by_us", False))
        detected = bool(detected_path)
        ver = comp.get("version") or ""
        if by_us and detected:
            status = f"Installed by this installer{f' ({ver})' if ver else ''}"
        elif by_us and not detected:
            status = "Recorded in manifest (already removed)"
        elif detected and manifest.loaded_from_disk:
            status = "Pre-existing on this PC (NOT installed by us)"
        elif detected:
            status = "Detected on PC (no manifest — origin unknown)"
        else:
            status = "Not detected"

        warning = extra_warning
        if detected and not by_us and not force_unchecked:
            pre_warn = "This tool was already on your PC before this installer ran (or has no manifest). Removing it may affect other software."
            warning = f"{pre_warn} {warning}".strip() if warning else pre_warn

        return UninstallItem(
            key=key,
            title=title,
            description=desc,
            detected=detected,
            installed_by_us=by_us,
            status_text=status,
            default_checked=(by_us and detected and not force_unchecked),
            warning=warning,
            extra={
                "winget_id": comp.get("winget_id") or default_winget_id,
                "path": detected_path or comp.get("path") or "",
            },
        )

    usbdk_path = is_usbdk_installed()
    items.append(
        dep_item(
            "usbdk",
            "UsbDk Driver (USB Development Kit)",
            "Low-level USB filter driver used by MTKClient to talk to MediaTek BROM/Preloader devices.",
            str(usbdk_path) if usbdk_path else "",
            "daynix.UsbDk",
            extra_warning="Uninstalling UsbDk requires a system reboot to unload the kernel driver cleanly.",
        )
    )

    winfsp_path = is_winfsp_installed()
    items.append(
        dep_item(
            "winfsp",
            "WinFsp (Windows File System Proxy)",
            "Filesystem driver used by MTKClient for mounting partitions.",
            str(winfsp_path) if winfsp_path else "",
            "WinFsp.WinFsp",
        )
    )

    vs_ok, vs_path = find_vs_cpp_build_tools()
    items.append(
        dep_item(
            "vs_build_tools",
            "Visual Studio Build Tools (C++ Workload)",
            "Microsoft C++ compiler toolchain installed for building native Python wheels.",
            vs_path if vs_ok else "",
            "Microsoft.VisualStudio.2022.BuildTools",
            extra_warning="Removing VS Build Tools can take several minutes and frees ~4-6 GB.",
        )
    )

    py_info = find_python_info()
    py_comp = manifest.get_component("python")
    items.append(
        dep_item(
            "python",
            f"Python 3 ({py_info.version_str if py_info else 'not found'})",
            "Python runtime used to execute MTKClient.",
            py_info.path if py_info else "",
            py_comp.get("winget_id") or "",
        )
    )

    git_exe = find_git_executable()
    items.append(
        dep_item(
            "git",
            "Git for Windows",
            "Git version control CLI used to clone and update the MTKClient repository.",
            git_exe or "",
            "Git.Git",
        )
    )

    winget_exe = find_winget_executable()
    items.append(
        dep_item(
            "winget_prereqs",
            "Windows App Installer (winget) & Store Prerequisites",
            "Windows Package Manager (Microsoft.DesktopAppInstaller) used to install Windows packages.",
            winget_exe or "",
            "Microsoft.DesktopAppInstaller",
            extra_warning=(
                "DANGER: Windows and other Microsoft Store apps rely on App Installer (winget), VCLibs, and UI.Xaml. "
                "Uninstalling winget is NOT recommended and may break package management on this PC."
            ),
            force_unchecked=True,
        )
    )

    return items


def _is_dir_in_machine_path(target_dir: Path) -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            0,
            winreg.KEY_READ,
        ) as key:
            current_path, _ = winreg.QueryValueEx(key, "Path")
        target_norm = _norm_path_entry(str(target_dir))
        return any(_norm_path_entry(p) == target_norm for p in current_path.split(";") if p.strip())
    except Exception:
        return False


def remove_dir_from_machine_path(target_dir: Path) -> Tuple[bool, str]:
    try:
        env_key = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, env_key, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                current_path, value_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return True, "System PATH empty"

            target_norm = _norm_path_entry(str(target_dir))
            parts = [p.strip() for p in current_path.split(";") if p.strip()]
            filtered = [p for p in parts if _norm_path_entry(p) != target_norm]
            if len(filtered) == len(parts):
                return True, "MTKClient was not in system PATH"

            if value_type not in (winreg.REG_EXPAND_SZ, winreg.REG_SZ):
                value_type = winreg.REG_EXPAND_SZ
            winreg.SetValueEx(key, "Path", 0, value_type, ";".join(filtered))

        broadcast_environment_change()
        refresh_environment_path()
        return True, f"Removed {target_dir} from system PATH"
    except Exception as e:
        return False, f"Failed to remove PATH entry: {e}"


class UninstallWorker(BaseWorker):
    finished_uninstall = QtCore.pyqtSignal(bool, str)  # all_ok, summary

    def __init__(self, selected_items: List[UninstallItem], manifest: InstallManifest, parent=None):
        super().__init__(parent)
        self.selected_items = selected_items
        self.manifest = manifest

    def _uninstall_via_winget_or_registry(
        self,
        label: str,
        winget_id: str,
        registry_needle: str,
        extra_fallback_cmd: Optional[List[str]] = None,
    ) -> Tuple[bool, str]:
        if winget_id and find_winget_executable():
            if self._stop_requested:
                return False, "Cancelled by user"
            self._emit_summary(f"Uninstalling {label} via winget ({winget_id})...\n")
            res = self._run_winget(
                [
                    "uninstall",
                    "--id",
                    winget_id,
                    "-e",
                    "--silent",
                    "--accept-source-agreements",
                ],
                timeout=TIMEOUT_WINGET,
                allow_source_reset=False,
            )
            if self._stop_requested or res.cancelled:
                return False, "Cancelled by user"
            norm = normalize_exit_code(res.exitcode)
            if res.exitcode in (0, 3010, 1641) or norm == WINGET_HR_UNINSTALL_NOT_FOUND:
                if res.exitcode in (3010, 1641):
                    self._needs_reboot = True
                return True, f"{label} removed via winget"
            self._emit_summary(f"[WARNING] winget uninstall for {label} returned {format_exit_code(res.exitcode)}; trying native uninstaller...\n")

        if self._stop_requested:
            return False, "Cancelled by user"

        if extra_fallback_cmd:
            res_fb = self._run_proc(extra_fallback_cmd, timeout=TIMEOUT_WINGET)
            if self._stop_requested or res_fb.cancelled:
                return False, "Cancelled by user"
            if res_fb.exitcode in (0, 3010, 1641):
                if res_fb.exitcode in (3010, 1641):
                    self._needs_reboot = True
                return True, f"{label} removed via native uninstaller"

        # Registry QuietUninstallString / MSI fallback
        if not registry_needle:
            return False, f"Could not automatically uninstall {label}. You may remove it manually from Windows Installed Apps."
        entries = find_uninstall_entries(registry_needle)
        for entry in entries:
            if self._stop_requested:
                return False, "Cancelled by user"
            disp_low = (entry.get("DisplayName") or "").lower()
            # Avoid accidentally matching Python Launcher / helper sub-packages when removing a specific Python
            if label == "Python" and any(skip in disp_low for skip in ("launcher", "development", "documentation", "test suite")):
                continue
            quiet_cmd = entry.get("QuietUninstallString") or ""
            raw_cmd = quiet_cmd or entry.get("UninstallString") or ""
            if not raw_cmd:
                continue
            self._emit_debug(f"[UNINSTALL] Registry fallback for {label}: {entry.get('DisplayName')} -> {raw_cmd}\n")
            m_guid = re.search(r"(\{[0-9A-Fa-f\-]{36}\})", raw_cmd)
            if "msiexec" in raw_cmd.lower() and m_guid:
                res_msi = self._run_proc(["msiexec", "/x", m_guid.group(1), "/qn", "/norestart"], timeout=600)
                if self._stop_requested or res_msi.cancelled:
                    return False, "Cancelled by user"
                if res_msi.exitcode in (0, 3010, 1641, 1605):
                    if res_msi.exitcode in (3010, 1641):
                        self._needs_reboot = True
                    return True, f"{label} removed via MSI ({m_guid.group(1)})"
            elif quiet_cmd:
                try:
                    parts = [p.strip('"') for p in shlex.split(quiet_cmd, posix=False)]
                    if parts and Path(parts[0]).is_file():
                        res_q = self._run_proc(parts, timeout=600)
                        if self._stop_requested or res_q.cancelled:
                            return False, "Cancelled by user"
                        if res_q.exitcode in (0, 3010, 1641):
                            if res_q.exitcode in (3010, 1641):
                                self._needs_reboot = True
                            return True, f"{label} removed via QuietUninstallString"
                except Exception as e:
                    self._emit_debug(f"[UNINSTALL] QuietUninstallString parse/run failed: {e}\n")

        return False, f"Could not automatically uninstall {label}. You may remove it manually from Windows Installed Apps."

    def run(self):
        selected_map = {it.key: it for it in self.selected_items}
        # Strict reverse-dependency order so git/python/winget stay available while needed
        ordered_keys = [
            "path_and_shortcut",
            "pip_packages",
            "mtkclient_files",
            "vs_build_tools",
            "winfsp",
            "usbdk",
            "python",
            "git",
            "winget_prereqs",
        ]
        plan = [selected_map[k] for k in ordered_keys if k in selected_map]
        if not plan:
            self.finished_uninstall.emit(True, "Nothing selected to uninstall.")
            return

        self._emit_summary(f"\n=== Starting Uninstall ({len(plan)} component(s)) ===\n")
        total = len(plan)
        errors: List[str] = []

        for idx, item in enumerate(plan, start=1):
            if self._stop_requested:
                self._emit_summary("Uninstall cancelled by user.\n")
                self.finished_uninstall.emit(False, "Uninstall cancelled.")
                return

            self.progress_changed.emit(int((idx - 1) / total * 100))
            self.set_indeterminate.emit(True)
            self.status_changed.emit(f"Uninstalling [{idx}/{total}]: {item.title}")
            self._emit_summary(f"\n--- [{idx}/{total}] {item.title} ---\n")

            ok = True
            msg = ""

            if item.key == "path_and_shortcut":
                shortcut = Path(item.extra.get("shortcut_path") or (get_desktop_dir() / "MTKClient.lnk"))
                if shortcut.exists():
                    try:
                        shortcut.unlink()
                        self._emit_summary(f"Removed desktop shortcut: {shortcut}\n")
                    except Exception as e:
                        errors.append(f"Shortcut removal failed: {e}")
                self.manifest.data["desktop_shortcut_path"] = ""

                inst_dir = Path(item.extra.get("install_dir") or get_install_dir())
                p_ok, p_msg = remove_dir_from_machine_path(inst_dir)
                self._emit_summary(p_msg + "\n")
                if not p_ok:
                    errors.append(p_msg)
                self.manifest.data["added_to_path"] = False

                git_exe = find_git_executable()
                if git_exe:
                    posix_dir = str(inst_dir).replace("\\", "/")
                    self._run_proc([git_exe, "config", "--system", "--unset-all", "safe.directory", posix_dir], timeout=15)
                self.manifest.data["git_safe_directory_added"] = False
                self.manifest.save()
                msg = "Cleaned shortcut, PATH, and git safe.directory"

            elif item.key == "pip_packages":
                if "python" in selected_map:
                    msg = "Skipped pip package uninstall (Python itself is selected for removal)"
                else:
                    pkgs = item.extra.get("packages") or []
                    # Prefer the exact Python interpreter recorded in manifest before scanning PATH
                    recorded_py = self.manifest.get_component("python").get("path") or ""
                    py_path = recorded_py if (recorded_py and Path(recorded_py).is_file()) else ""
                    if not py_path:
                        fallback_py = find_python_info()
                        py_path = fallback_py.path if fallback_py else ""
                    if pkgs and py_path:
                        pip_env = os.environ.copy()
                        pip_env["PIP_NO_INPUT"] = "1"
                        pip_env.pop("PIP_REQUIRE_VIRTUALENV", None)
                        self._emit_summary(f"Uninstalling {len(pkgs)} pip packages via {py_path}...\n")
                        res = self._run_proc([py_path, "-m", "pip", "uninstall", "-y"] + pkgs, env=pip_env, timeout=300)
                        if res.exitcode == 0:
                            self.manifest.data["pip_packages_installed"] = []
                            self.manifest.save()
                            msg = f"Uninstalled {len(pkgs)} pip packages"
                        else:
                            ok = False
                            msg = f"pip uninstall returned exit {res.exitcode}"
                    else:
                        msg = "No pip packages to uninstall"

            elif item.key == "mtkclient_files":
                inst_dir = Path(self.manifest.data.get("install_dir") or str(get_install_dir()))
                rt_dir = Path(self.manifest.data.get("runtime_dir") or str(get_user_runtime_dir(create=False)))
                # Safety guard: never allow a corrupted manifest path to delete root or Program Files
                if inst_dir.name.lower() != "mtkclient" or len(inst_dir.parts) < 2:
                    ok1, m1 = False, f"Refused to delete unsafe install_dir path: {inst_dir}"
                else:
                    ok1, m1 = rmtree_force(inst_dir)
                if rt_dir.name.lower() != "mtkclient" or len(rt_dir.parts) < 2:
                    ok2, m2 = False, f"Refused to delete unsafe runtime_dir path: {rt_dir}"
                else:
                    ok2, m2 = rmtree_force(rt_dir)
                self._emit_summary(f"{m1}\n{m2}\n")
                ok = ok1 and ok2
                msg = "MTKClient directories removed" if ok else f"{m1}; {m2}"

            elif item.key == "vs_build_tools":
                vs_inst = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / "Installer" / "vs_installer.exe"
                vs_path = item.extra.get("path") or ""
                fb_cmd = [str(vs_inst), "uninstall", "--installPath", vs_path, "--quiet", "--norestart"] if (vs_inst.is_file() and vs_path) else None
                ok, msg = self._uninstall_via_winget_or_registry(
                    "Visual Studio Build Tools",
                    item.extra.get("winget_id") or "Microsoft.VisualStudio.2022.BuildTools",
                    "Visual Studio Build Tools",
                    extra_fallback_cmd=fb_cmd,
                )
                if ok:
                    self.manifest.clear_component("vs_build_tools")

            elif item.key == "winfsp":
                ok, msg = self._uninstall_via_winget_or_registry(
                    "WinFsp", item.extra.get("winget_id") or "WinFsp.WinFsp", "WinFsp"
                )
                if ok:
                    self.manifest.clear_component("winfsp")

            elif item.key == "usbdk":
                ok, msg = self._uninstall_via_winget_or_registry(
                    "UsbDk", item.extra.get("winget_id") or "daynix.UsbDk", "UsbDk"
                )
                if ok:
                    self._needs_reboot = True
                    self.manifest.clear_component("usbdk")

            elif item.key == "python":
                py_id = item.extra.get("winget_id") or ""
                py_ver_needle = ""
                if py_id:
                    m_pyv = re.search(r"Python\.Python\.(\d+\.\d+)", py_id)
                    if m_pyv:
                        py_ver_needle = f"Python {m_pyv.group(1)}"
                if not py_id:
                    py_info = find_python_info()
                    if py_info:
                        py_id = f"Python.Python.{py_info.version[0]}.{py_info.version[1]}"
                        py_ver_needle = f"Python {py_info.version[0]}.{py_info.version[1]}"
                ok, msg = self._uninstall_via_winget_or_registry("Python", py_id, py_ver_needle)
                if ok:
                    self.manifest.clear_component("python")
                    self.manifest.data["pip_packages_installed"] = []
                    self.manifest.save()

            elif item.key == "git":
                git_unins_candidates = [
                    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "unins000.exe",
                    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Git" / "unins000.exe",
                    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Git" / "unins000.exe",
                ]
                unins = next((p for p in git_unins_candidates if p.is_file()), None)
                fb_cmd = [str(unins), "/VERYSILENT", "/NORESTART"] if unins else None
                ok, msg = self._uninstall_via_winget_or_registry(
                    "Git", item.extra.get("winget_id") or "Git.Git", "Git", extra_fallback_cmd=fb_cmd
                )
                if ok:
                    self.manifest.clear_component("git")

            elif item.key == "winget_prereqs":
                self._emit_summary("Removing App Installer (winget)...\n")
                ps = "Get-AppxPackage Microsoft.DesktopAppInstaller | Remove-AppxPackage -ErrorAction Stop"
                res = self._run_proc(_ps_run_cmd(ps), timeout=120)
                ok = res.exitcode == 0
                msg = "App Installer removed" if ok else f"App Installer removal failed (exit {res.exitcode})"
                if ok:
                    self.manifest.clear_component("winget")

            self.set_indeterminate.emit(False)
            if ok:
                self._emit_summary(f"[OK] {msg}\n")
            else:
                self._emit_summary(f"[WARNING] {msg}\n")
                errors.append(f"{item.title}: {msg}")

            self.progress_changed.emit(int(idx / total * 100))

        # Clean up manifest if nothing installer-managed remains
        if not self.manifest.any_installed_by_us() and not get_install_dir().exists():
            self.manifest.delete()
            self._emit_summary("Removed installer manifest.\n")

        refresh_environment_path()
        if self._needs_reboot:
            self.reboot_required.emit()

        if errors:
            summary = f"Uninstall completed with {len(errors)} warning(s). Check log for details."
            self.finished_uninstall.emit(False, summary)
        else:
            self.finished_uninstall.emit(True, "Selected components were cleanly uninstalled.")


# ----------------------------- GUI -----------------------------
class StepListItem(QtWidgets.QWidget):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self._icon = QtWidgets.QLabel()
        self._label = QtWidgets.QLabel(text)
        self._status = QtWidgets.QLabel("")
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.addWidget(self._icon)
        layout.addWidget(self._label)
        layout.addStretch()
        layout.addWidget(self._status)

    def set_state(self, state: str):
        pix = QtGui.QPixmap(20, 20)
        pix.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        if state == "pending":
            p.setBrush(QtGui.QBrush(QtGui.QColor("#ffeb3b")))
            p.setPen(QtCore.Qt.GlobalColor.black)
            p.drawEllipse(1, 1, 18, 18)
            self._status.setText("Pending")
            self._status.setStyleSheet("color: #ffeb3b;")
        elif state == "running":
            p.setBrush(QtGui.QBrush(QtGui.QColor("#2196f3")))
            p.setPen(QtCore.Qt.GlobalColor.white)
            p.drawEllipse(1, 1, 18, 18)
            self._status.setText("Running")
            self._status.setStyleSheet("color: #2196f3;")
        elif state == "ok":
            p.setBrush(QtGui.QBrush(QtGui.QColor("#4caf50")))
            p.setPen(QtCore.Qt.GlobalColor.white)
            p.drawEllipse(1, 1, 18, 18)
            p.drawText(pix.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "\u2713")
            self._status.setText("Done")
            self._status.setStyleSheet("color: #4caf50;")
        elif state == "failed":
            p.setBrush(QtGui.QBrush(QtGui.QColor("#f44336")))
            p.setPen(QtCore.Qt.GlobalColor.white)
            p.drawEllipse(1, 1, 18, 18)
            p.drawText(pix.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "X")
            self._status.setText("Failed")
            self._status.setStyleSheet("color: #f44336;")

        p.end()
        self._icon.setPixmap(pix)


class UninstallDialog(QtWidgets.QDialog):
    """Granular component selector dialog for safe, non-destructive uninstallation."""

    def __init__(self, items: List[UninstallItem], manifest_loaded: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Uninstall MTKClient & Dependencies")
        self.resize(680, 560)
        self._items = items
        self._checkboxes: List[Tuple[QtWidgets.QCheckBox, UninstallItem]] = []
        self._build_ui(manifest_loaded)

    def _build_ui(self, manifest_loaded: bool):
        layout = QtWidgets.QVBoxLayout(self)

        banner = QtWidgets.QLabel(
            "<b>Select components to uninstall</b><br>"
            + (
                "Install manifest found: components installed by this installer are pre-selected. "
                "Pre-existing and system components are unchecked for safety."
                if manifest_loaded
                else "No install manifest found (e.g., installed by an older version). "
                "Only MTKClient files/shortcuts are pre-selected; review system dependencies carefully before checking them."
            )
        )
        banner.setWordWrap(True)
        layout.addWidget(banner)

        quick_row = QtWidgets.QHBoxLayout()
        btn_default = QtWidgets.QPushButton("Select Installer-Managed Only")
        btn_all = QtWidgets.QPushButton("Select All Detected (Except winget)")
        btn_none = QtWidgets.QPushButton("Deselect All")
        btn_default.clicked.connect(self._select_defaults)
        btn_all.clicked.connect(self._select_all_safe)
        btn_none.clicked.connect(self._deselect_all)
        quick_row.addWidget(btn_default)
        quick_row.addWidget(btn_all)
        quick_row.addWidget(btn_none)
        quick_row.addStretch()
        layout.addLayout(quick_row)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        container = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(container)
        vbox.setSpacing(8)

        for item in self._items:
            frame = QtWidgets.QFrame()
            frame.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
            fl = QtWidgets.QVBoxLayout(frame)
            fl.setContentsMargins(8, 6, 8, 6)
            fl.setSpacing(3)

            top_row = QtWidgets.QHBoxLayout()
            cb = QtWidgets.QCheckBox(item.title)
            font = cb.font()
            font.setBold(True)
            cb.setFont(font)
            cb.setChecked(item.default_checked)
            cb.setEnabled(item.detected or item.installed_by_us)

            status_lbl = QtWidgets.QLabel(item.status_text)
            if item.installed_by_us and item.detected:
                status_lbl.setStyleSheet("color: #4caf50; font-weight: bold;")
            elif item.detected:
                status_lbl.setStyleSheet("color: #ff9800;")
            else:
                status_lbl.setStyleSheet("color: #888888;")

            top_row.addWidget(cb)
            top_row.addStretch()
            top_row.addWidget(status_lbl)
            fl.addLayout(top_row)

            desc_lbl = QtWidgets.QLabel(item.description)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet("color: #cccccc; margin-left: 20px;")
            fl.addWidget(desc_lbl)

            if item.warning:
                warn_lbl = QtWidgets.QLabel(f"Warning: {item.warning}")
                warn_lbl.setWordWrap(True)
                color = "#f44336" if item.key == "winget_prereqs" else "#ff9800"
                warn_lbl.setStyleSheet(f"color: {color}; margin-left: 20px; font-weight: bold;")
                fl.addWidget(warn_lbl)

            vbox.addWidget(frame)
            self._checkboxes.append((cb, item))

        vbox.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll, stretch=1)

        btn_box = QtWidgets.QHBoxLayout()
        btn_box.addStretch()
        btn_cancel = QtWidgets.QPushButton("Cancel")
        btn_confirm = QtWidgets.QPushButton("Uninstall Selected")
        btn_confirm.setStyleSheet("background-color: #c62828; color: white; font-weight: bold; padding: 6px 14px;")
        btn_cancel.clicked.connect(self.reject)
        btn_confirm.clicked.connect(self._on_confirm)
        btn_box.addWidget(btn_cancel)
        btn_box.addWidget(btn_confirm)
        layout.addLayout(btn_box)

    def _select_defaults(self):
        for cb, item in self._checkboxes:
            cb.setChecked(item.default_checked if cb.isEnabled() else False)

    def _select_all_safe(self):
        for cb, item in self._checkboxes:
            if cb.isEnabled() and item.key != "winget_prereqs":
                cb.setChecked(True)
            else:
                cb.setChecked(False)

    def _deselect_all(self):
        for cb, _ in self._checkboxes:
            cb.setChecked(False)

    def _on_confirm(self):
        selected = self.selected_items()
        if not selected:
            QtWidgets.QMessageBox.information(self, "Nothing Selected", "Select at least one component to uninstall.")
            return

        risky = [it.title for it in selected if it.key == "winget_prereqs" or (it.detected and not it.installed_by_us)]
        if risky:
            reply = QtWidgets.QMessageBox.warning(
                self,
                "Confirm Removal of System / Pre-Existing Components",
                "You selected component(s) that are system-critical or were NOT installed by this installer:\n\n"
                + "\n".join(f"- {r}" for r in risky)
                + "\n\nAre you sure you want to remove them?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        self.accept()

    def selected_items(self) -> List[UninstallItem]:
        return [item for cb, item in self._checkboxes if cb.isChecked()]


class InstallerWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"MTKClient Windows Auto-Installer {VERSION}")
        self.resize(1020, 780)
        icon_path = resource_path("res/icon.ico")
        if Path(icon_path).exists():
            self.setWindowIcon(QtGui.QIcon(icon_path))

        self.manifest = InstallManifest()
        self.worker: Optional[BaseWorker] = None
        self.version_fetcher: Optional[GitHubVersionFetcher] = None
        self._version_choices: List[VersionChoice] = parse_github_versions(None, None, None)
        self._failed_step_index: int = -1
        self._mutex_handle: Optional[int] = None
        self._cancelling = False

        self._build_ui()

        if not is_admin():
            self._admin_lbl.setText("<b style='color:red'>RESTARTING AS ADMIN...</b>")
            QtCore.QTimer.singleShot(100, self._elevate_or_warn)
        else:
            acquired, handle = acquire_single_instance_mutex()
            if not acquired:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Already Running",
                    "Another instance of MTKClient Windows Installer is already running.",
                )
                QtCore.QTimer.singleShot(0, self.close)
                return
            self._mutex_handle = handle
            init_logfile(truncate=True)
            self._admin_lbl.setText("<b style='color:green'>ADMINISTRATOR ACCESS GRANTED</b>")
            self._fetch_versions_async()

    def _elevate_or_warn(self):
        if not relaunch_as_admin():
            self._admin_lbl.setText("<b style='color:red'>ADMIN ACCESS REQUIRED</b>")
            QtWidgets.QMessageBox.critical(
                self,
                "Administrator Access Required",
                "MTKClient Installer requires Administrator privileges to install drivers, Visual Studio Build Tools, "
                "and files in Program Files. Please re-run and accept the UAC prompt.",
            )
            self.close()

    def _build_ui(self):
        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.setSpacing(8)

        # Header
        header = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel(f"<h2>MTKClient Installer by <span style='color: #ff8ff5;'>fl0w</span> <small>({VERSION})</small></h2>")
        self._admin_lbl = QtWidgets.QLabel("Checking permissions...")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self._admin_lbl)
        layout.addLayout(header)

        # Version selector row
        ver_row = QtWidgets.QHBoxLayout()
        ver_lbl = QtWidgets.QLabel("MTKClient Version:")
        self.version_combo = QtWidgets.QComboBox()
        self.version_combo.setMinimumWidth(360)
        self.version_combo.currentIndexChanged.connect(self._on_version_changed)

        self.custom_ref_edit = QtWidgets.QLineEdit()
        self.custom_ref_edit.setPlaceholderText("Enter commit SHA, tag, or branch (e.g. a1b2c3d or 2.0.1)")
        self.custom_ref_edit.setVisible(False)
        self.custom_ref_edit.setMinimumWidth(260)

        self.btn_refresh_versions = QtWidgets.QPushButton("Refresh")
        self.btn_refresh_versions.clicked.connect(self._fetch_versions_async)

        self.version_status_lbl = QtWidgets.QLabel("")
        self.version_status_lbl.setStyleSheet("color: #aaaaaa; font-size: 11px;")

        ver_row.addWidget(ver_lbl)
        ver_row.addWidget(self.version_combo, stretch=1)
        ver_row.addWidget(self.custom_ref_edit)
        ver_row.addWidget(self.btn_refresh_versions)
        layout.addLayout(ver_row)
        layout.addWidget(self.version_status_lbl)
        self._populate_version_combo(self._version_choices)

        # Progress bars
        self.overall_pbar = QtWidgets.QProgressBar()
        self.overall_pbar.setRange(0, 100)
        self.overall_pbar.setFormat("Overall: %p%")

        self.current_pbar = QtWidgets.QProgressBar()
        self.current_pbar.setRange(0, 100)
        self.current_pbar.setFormat("Current: %p%")

        self.status_lbl = QtWidgets.QLabel("Ready")
        layout.addWidget(self.status_lbl)
        layout.addWidget(self.overall_pbar)
        layout.addWidget(self.current_pbar)

        # Splitter: step list + logs
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)

        checklist_widget = QtWidgets.QWidget()
        checklist_layout = QtWidgets.QVBoxLayout(checklist_widget)
        checklist_layout.setContentsMargins(4, 4, 4, 4)
        checklist_layout.setSpacing(4)

        self.step_items: List[StepListItem] = []
        for label in INSTALL_STEP_LABELS:
            item = StepListItem(label)
            item.set_state("pending")
            checklist_layout.addWidget(item)
            self.step_items.append(item)
        checklist_layout.addStretch()
        splitter.addWidget(checklist_widget)

        logs_widget = QtWidgets.QWidget()
        logs_layout = QtWidgets.QVBoxLayout(logs_widget)
        self.tab_logs = QtWidgets.QTabWidget()

        self.summary_log = QtWidgets.QTextEdit()
        self.summary_log.setReadOnly(True)
        self.summary_log.setFont(QtGui.QFont("Consolas", 10))
        self.summary_log.setStyleSheet("background-color: #1e1e1e; color: #eaeaea;")

        self.debug_log = QtWidgets.QPlainTextEdit()
        self.debug_log.setReadOnly(True)
        self.debug_log.setMaximumBlockCount(10000)
        self.debug_log.setFont(QtGui.QFont("Consolas", 9))
        self.debug_log.setStyleSheet("background-color: #111; color: #cfcfcf;")

        self.tab_logs.addTab(self.summary_log, "Log")
        self.tab_logs.addTab(self.debug_log, "Debug")
        logs_layout.addWidget(self.tab_logs)

        log_actions = QtWidgets.QHBoxLayout()
        self.btn_copy_debug = QtWidgets.QPushButton("Copy Debug Log")
        self.btn_open_log = QtWidgets.QPushButton("Open Log File")
        self.btn_copy_debug.clicked.connect(self._copy_debug_log)
        self.btn_open_log.clicked.connect(self._open_log_file)
        log_actions.addWidget(self.btn_copy_debug)
        log_actions.addWidget(self.btn_open_log)
        log_actions.addStretch()
        logs_layout.addLayout(log_actions)

        splitter.addWidget(logs_widget)
        splitter.setSizes([280, 720])
        layout.addWidget(splitter, stretch=1)

        # Bottom controls
        bottom_layout = QtWidgets.QHBoxLayout()
        about_link = QtWidgets.QLabel('<a href="#about" style="color: #2196f3;">About</a>')
        about_link.setTextFormat(QtCore.Qt.TextFormat.RichText)
        about_link.setOpenExternalLinks(False)
        about_link.linkActivated.connect(self.show_about)
        about_link.setCursor(QtGui.QCursor(QtCore.Qt.CursorShape.PointingHandCursor))
        bottom_layout.addWidget(about_link)
        bottom_layout.addStretch()

        btn_layout = QtWidgets.QHBoxLayout()
        self.btn_start = QtWidgets.QPushButton("Start Installation")
        self.btn_retry = QtWidgets.QPushButton("Retry Failed Step")
        self.btn_uninstall = QtWidgets.QPushButton("Uninstall...")
        self.btn_cancel = QtWidgets.QPushButton("Cancel")
        for b in (self.btn_start, self.btn_retry, self.btn_uninstall, self.btn_cancel):
            b.setMinimumHeight(40)
            b.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.btn_retry.setEnabled(False)

        btn_layout.addWidget(self.btn_start)
        btn_layout.addWidget(self.btn_retry)
        btn_layout.addWidget(self.btn_uninstall)
        btn_layout.addWidget(self.btn_cancel)
        bottom_layout.addLayout(btn_layout)
        layout.addLayout(bottom_layout)

        self.setCentralWidget(central)

        self.btn_start.clicked.connect(self.on_start)
        self.btn_retry.clicked.connect(self.on_retry)
        self.btn_uninstall.clicked.connect(self.on_uninstall)
        self.btn_cancel.clicked.connect(self.on_cancel)

    # ---------- Version Selector Helpers ----------
    def _fetch_versions_async(self):
        if self.version_fetcher and self.version_fetcher.isRunning():
            return
        self.btn_refresh_versions.setEnabled(False)
        self.version_status_lbl.setText("Fetching MTKClient releases & recent commits from GitHub...")
        self.version_fetcher = GitHubVersionFetcher(self)
        self.version_fetcher.versions_ready.connect(self._on_versions_ready)
        self.version_fetcher.start()

    def _on_versions_ready(self, choices: list, status: str):
        self.btn_refresh_versions.setEnabled(True)
        self.version_status_lbl.setText(status)
        self._populate_version_combo(choices)

    def _populate_version_combo(self, choices: List[VersionChoice]):
        prev_choice = self._get_selected_version()
        self._version_choices = choices
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        restore_idx = 0
        for idx, ch in enumerate(choices):
            self.version_combo.addItem(ch.label, ch)
            if ch.detail:
                self.version_combo.setItemData(idx, ch.detail, QtCore.Qt.ItemDataRole.ToolTipRole)
            if prev_choice and ch.kind == prev_choice.kind and ch.ref == prev_choice.ref:
                restore_idx = idx
        self.version_combo.setCurrentIndex(restore_idx)
        self.version_combo.blockSignals(False)
        self._on_version_changed(restore_idx)

    def _on_version_changed(self, idx: int):
        choice = self.version_combo.itemData(idx)
        is_custom = isinstance(choice, VersionChoice) and choice.kind == "custom"
        self.custom_ref_edit.setVisible(is_custom)

    def _get_selected_version(self) -> VersionChoice:
        choice = self.version_combo.currentData()
        if not isinstance(choice, VersionChoice):
            return VersionChoice("latest", "main", "Latest (main branch)")
        if choice.kind == "custom":
            custom_ref = self.custom_ref_edit.text().strip()
            return VersionChoice("custom", custom_ref, f"Custom ({custom_ref})" if custom_ref else "Custom")
        return choice

    # ---------- Log Utilities ----------
    def _append_summary_ui(self, text: str):
        self.summary_log.moveCursor(QtGui.QTextCursor.MoveOperation.End)
        self.summary_log.insertPlainText(text)
        self.summary_log.ensureCursorVisible()

    def _append_debug_ui(self, text: str):
        self.debug_log.moveCursor(QtGui.QTextCursor.MoveOperation.End)
        self.debug_log.insertPlainText(text)
        self.debug_log.ensureCursorVisible()

    def append_summary(self, text: str):
        self._append_summary_ui(text)
        log_to_file(text, "SUMMARY")

    def append_debug(self, text: str):
        self._append_debug_ui(text)
        log_to_file(text, "DEBUG")

    def _copy_debug_log(self):
        QtWidgets.QApplication.clipboard().setText(self.debug_log.toPlainText())
        self.status_lbl.setText("Debug log copied to clipboard.")

    def _open_log_file(self):
        if LOGFILE.exists():
            try:
                os.startfile(str(LOGFILE))
            except Exception as e:
                QtWidgets.QMessageBox.warning(self, "Log Error", f"Could not open log file: {e}")
        else:
            QtWidgets.QMessageBox.information(self, "Log File", f"Log file not created yet:\n{LOGFILE}")

    def show_about(self):
        about_text = f"""
        <h3>MTKClient Windows Installer</h3>
        <p>
            <b>Version:</b> {VERSION} ({BUILD_ID})<br>
            <b>Developer:</b>
            <a href="https://github.com/codefl0w">fl0w</a>
        </p>
        <p style="margin-top: 15px;">
            <b>Important Notice:</b><br>
            This application is an independent automation and installer tool.
            The developer is <b>not</b> the author of the software being installed.
            All original tools remain the property of their respective authors
            and are distributed under their original licenses.
        </p>
        <p style="margin-top: 15px;"><b>Credits & Licenses:</b></p>
        <ul style="margin-top: 5px;">
            <li>
                <b>MTKClient</b> - Created by bkerler<br>
                Licensed under the GNU General Public License V3.0 (GPL-3.0)<br>
                <a href="https://github.com/bkerler/mtkclient">https://github.com/bkerler/mtkclient</a>
            </li>
            <li style="margin-top: 8px;">
                <b>Other Components:</b><br>
                Git, Python, Visual Studio Build Tools, WinFsp, and UsbDk
                are trademarks and products of their respective owners and are
                distributed under their own licenses.
            </li>
        </ul>
        """
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle("About")
        msg.setTextFormat(QtCore.Qt.TextFormat.RichText)
        msg.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextBrowserInteraction)
        msg.setText(about_text)
        msg.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
        msg.exec()

    # ---------- Control Flows ----------
    def _set_controls_busy(self, busy: bool):
        self.btn_start.setEnabled(not busy)
        self.btn_uninstall.setEnabled(not busy)
        self.version_combo.setEnabled(not busy)
        self.custom_ref_edit.setEnabled(not busy)
        self.btn_refresh_versions.setEnabled(not busy)
        if busy:
            self.btn_retry.setEnabled(False)

    def on_start(self):
        choice = self._get_selected_version()
        if choice.kind == "custom":
            ref_ok, ref_err = validate_git_ref(choice.ref)
            if not ref_ok:
                QtWidgets.QMessageBox.warning(self, "Invalid Version", f"Invalid custom ref: {ref_err}")
                return
        self.start_worker(0)

    def on_retry(self):
        if self._failed_step_index >= 0:
            self.start_worker(self._failed_step_index)

    def start_worker(self, step_idx: int):
        if self.worker and self.worker.isRunning():
            self.worker.request_stop()
            self._set_controls_busy(True)
            poll = QtCore.QTimer(self)
            poll.setInterval(250)

            def _resume():
                if not self.worker or not self.worker.isRunning():
                    poll.stop()
                    poll.deleteLater()
                    self._start_worker_internal(step_idx)

            poll.timeout.connect(_resume)
            poll.start()
            return
        self._start_worker_internal(step_idx)

    def _start_worker_internal(self, step_idx: int):
        if step_idx == 0:
            self.summary_log.clear()
            self.debug_log.clear()
            for it in self.step_items:
                it.set_state("pending")
        else:
            for i, it in enumerate(self.step_items):
                if i >= step_idx:
                    it.set_state("pending")

        self._set_controls_busy(True)
        self._failed_step_index = -1
        self.overall_pbar.setValue(int(step_idx / len(self.step_items) * 100))
        self.current_pbar.setValue(0)

        self.manifest.load()
        worker = InstallerWorker(
            start_from_step=step_idx,
            version_choice=self._get_selected_version(),
            manifest=self.manifest,
        )
        self.worker = worker
        worker.progress_changed.connect(self.overall_pbar.setValue)
        worker.current_progress_changed.connect(self._on_current_progress)
        worker.current_progress_format_changed.connect(self._on_current_progress_format)
        worker.set_indeterminate.connect(lambda v: self.current_pbar.setRange(0, 0) if v else self.current_pbar.setRange(0, 100))
        worker.status_changed.connect(self.status_lbl.setText)
        worker.log_summary.connect(self._append_summary_ui)
        worker.log_debug.connect(self._append_debug_ui)
        worker.step_started.connect(self._on_step_started)
        worker.step_failed.connect(self.on_fail)
        worker.step_succeeded.connect(self.on_success)
        worker.finished_all.connect(self.on_done)
        worker.reboot_required.connect(self.on_reboot_required)
        worker.start()

    def on_uninstall(self):
        if self.worker and self.worker.isRunning():
            return
        self.manifest.load()
        items = build_uninstall_items(self.manifest)
        dlg = UninstallDialog(items, self.manifest.loaded_from_disk, self)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        selected = dlg.selected_items()
        if not selected:
            return

        self._set_controls_busy(True)
        self._failed_step_index = -1
        self.overall_pbar.setValue(0)
        self.current_pbar.setRange(0, 100)
        self.current_pbar.setValue(0)

        worker = UninstallWorker(selected, self.manifest)
        self.worker = worker
        worker.progress_changed.connect(self.overall_pbar.setValue)
        worker.current_progress_changed.connect(self._on_current_progress)
        worker.current_progress_format_changed.connect(self._on_current_progress_format)
        worker.set_indeterminate.connect(lambda v: self.current_pbar.setRange(0, 0) if v else self.current_pbar.setRange(0, 100))
        worker.status_changed.connect(self.status_lbl.setText)
        worker.log_summary.connect(self._append_summary_ui)
        worker.log_debug.connect(self._append_debug_ui)
        worker.reboot_required.connect(self.on_reboot_required)
        worker.finished_uninstall.connect(self._on_uninstall_done)
        worker.start()

    def _on_uninstall_done(self, ok: bool, summary: str):
        self._set_controls_busy(False)
        self.btn_retry.setEnabled(False)
        self.current_pbar.setRange(0, 100)
        self.current_pbar.setFormat("Current: %p%")
        self.current_pbar.setValue(100 if ok else 0)
        self.status_lbl.setText(summary)
        for it in self.step_items:
            it.set_state("pending")
        if ok:
            QtWidgets.QMessageBox.information(self, "Uninstall Complete", summary)
        else:
            QtWidgets.QMessageBox.warning(self, "Uninstall Finished with Warnings", summary)

    def _on_current_progress(self, value: int):
        if value is None or value < 0:
            return
        if self.current_pbar.maximum() == 0:
            self.current_pbar.setRange(0, 100)
        self.current_pbar.setValue(max(0, min(100, value)))

    def _on_current_progress_format(self, fmt: str):
        self.current_pbar.setFormat(fmt or "Current: %p%")

    def _on_step_started(self, label: str, idx: int):
        if 0 <= idx < len(self.step_items):
            self.step_items[idx].set_state("running")

    def on_success(self, label: str, idx: int):
        if 0 <= idx < len(self.step_items):
            self.step_items[idx].set_state("ok")

    def on_fail(self, label: str, idx: int):
        self._failed_step_index = idx
        self._set_controls_busy(False)
        self.btn_retry.setEnabled(True)
        self.current_pbar.setRange(0, 100)
        self.current_pbar.setFormat("Current: %p%")
        if 0 <= idx < len(self.step_items):
            self.step_items[idx].set_state("failed")
        self.status_lbl.setText(f"Failed at: {label}")

    def on_reboot_required(self):
        QtWidgets.QMessageBox.warning(
            self,
            "Reboot Required",
            "Some components (such as UsbDk or Visual Studio Build Tools) require a system reboot to finalize. "
            "Save your work and restart Windows.",
        )

    def on_done(self):
        self.status_lbl.setText("Installation Complete")
        self._set_controls_busy(False)
        self.btn_retry.setEnabled(False)
        self.overall_pbar.setValue(100)
        self.current_pbar.setRange(0, 100)
        self.current_pbar.setFormat("Current: %p%")
        self.current_pbar.setValue(100)

        install_path = get_install_dir()
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Installation Complete")
        dialog.setMinimumWidth(620)
        layout = QtWidgets.QVBoxLayout(dialog)

        msg_layout = QtWidgets.QHBoxLayout()
        icon_label = QtWidgets.QLabel()
        icon_label.setPixmap(dialog.style().standardPixmap(QtWidgets.QStyle.StandardPixmap.SP_MessageBoxInformation))
        msg_layout.addWidget(icon_label)

        text_label = QtWidgets.QLabel(
            f"<b>Installation completed successfully!</b><br><br>"
            f"MTKClient has been installed to:<br><code>{install_path}</code><br><br>"
            f"You can now launch MTKClient, add commands to PATH, or create a desktop shortcut for the GUI.<br><br>"
            f"<small>Log saved to: {LOGFILE}</small>"
        )
        text_label.setWordWrap(True)
        msg_layout.addWidget(text_label, stretch=1)
        layout.addLayout(msg_layout)

        button_layout = QtWidgets.QHBoxLayout()
        btn_explorer = QtWidgets.QPushButton("Show in Explorer")
        btn_path = QtWidgets.QPushButton("Add Commands to PATH")
        btn_shortcut = QtWidgets.QPushButton("Add Desktop Shortcut")
        btn_ok = QtWidgets.QPushButton("OK")
        btn_ok.setDefault(True)

        btn_explorer.clicked.connect(lambda: self._open_in_explorer(install_path))
        btn_path.clicked.connect(lambda: self._add_mtkclient_to_path(install_path))
        btn_shortcut.clicked.connect(lambda: self._create_desktop_shortcut(install_path))
        btn_ok.clicked.connect(dialog.accept)

        button_layout.addWidget(btn_explorer)
        button_layout.addWidget(btn_path)
        button_layout.addWidget(btn_shortcut)
        button_layout.addStretch()
        button_layout.addWidget(btn_ok)
        layout.addLayout(button_layout)

        dialog.exec()
        self.append_summary(f"\nLog saved to: {LOGFILE}\n")

    def _open_in_explorer(self, path: Path):
        try:
            subprocess.run(["explorer", str(path)], shell=False)
            self.append_summary(f"Opened {path} in Explorer\n")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"Failed to open Explorer: {e}")

    def _add_mtkclient_to_path(self, install_path: Path):
        try:
            missing = [p.name for p in (install_path / "mtk.bat", install_path / "mtk_gui.bat") if not p.exists()]
            if missing:
                QtWidgets.QMessageBox.warning(
                    self,
                    "PATH Error",
                    f"Missing {', '.join(missing)} in {install_path}.",
                )
                return

            env_key = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, env_key, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
                try:
                    current_path, value_type = winreg.QueryValueEx(key, "Path")
                except FileNotFoundError:
                    current_path, value_type = "", winreg.REG_EXPAND_SZ

                install_dir = str(install_path)
                install_norm = _norm_path_entry(install_dir)
                parts = [p.strip() for p in current_path.split(";") if p.strip()]
                if any(_norm_path_entry(p) == install_norm for p in parts):
                    self.append_summary(f"MTKClient commands already in system PATH: {install_path}\n")
                    QtWidgets.QMessageBox.information(self, "PATH", "MTKClient commands are already in PATH.")
                    return

                new_path = f"{current_path.rstrip(';')};{install_dir}" if current_path else install_dir
                if value_type not in (winreg.REG_EXPAND_SZ, winreg.REG_SZ):
                    value_type = winreg.REG_EXPAND_SZ
                winreg.SetValueEx(key, "Path", 0, value_type, new_path)

            refresh_environment_path()
            b_ok, b_msg = broadcast_environment_change()
            if not b_ok:
                self.append_debug(f"[PATH] Environment broadcast failed: {b_msg}\n")

            self.manifest.data["added_to_path"] = True
            self.manifest.save()
            self.append_summary(f"Added MTKClient commands to system PATH: {install_path}\n")
            QtWidgets.QMessageBox.information(
                self,
                "PATH Updated",
                "mtk and mtk_gui commands added to system PATH. Open a new terminal to use them.",
            )
        except Exception as e:
            self.append_debug(f"[PATH] Failed: {e}\n")
            QtWidgets.QMessageBox.warning(self, "PATH Error", f"Failed to update PATH: {e}")

    def _create_desktop_shortcut(self, install_path: Path):
        try:
            desktop = get_desktop_dir()
            shortcut_path = desktop / "MTKClient.lnk"
            bat_file = install_path / "mtk_gui.bat"
            icon_path = install_path / "mtkclient" / "icon.ico"
            work_dir = get_user_runtime_dir()
            if not icon_path.is_file():
                bundled_icon = Path(resource_path("res/icon.ico"))
                if bundled_icon.is_file():
                    fallback_icon = work_dir / "icon.ico"
                    try:
                        shutil.copy2(bundled_icon, fallback_icon)
                        icon_path = fallback_icon
                    except Exception:
                        pass

            if bat_file.exists():
                target = str(bat_file)
                args = ""
            else:
                target = find_python_executable()
                args = f'"{install_path / "mtk_gui.py"}"'

            sp = _ps_single_quote_escape(str(shortcut_path))
            tp = _ps_single_quote_escape(target)
            ap = _ps_single_quote_escape(args)
            wd = _ps_single_quote_escape(str(work_dir))
            ip = _ps_single_quote_escape(str(icon_path))

            ps_script = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$s = $ws.CreateShortcut('{sp}'); "
                f"$s.TargetPath = '{tp}'; "
                f"$s.Arguments = '{ap}'; "
                f"$s.WorkingDirectory = '{wd}'; "
                f"$s.IconLocation = '{ip}'; "
                "$s.Save();"
            )
            res = _quick_run(_ps_run_cmd(ps_script), timeout=20)
            if not res or res.returncode != 0 or not shortcut_path.exists():
                err = (res.stderr.strip() if res else "PowerShell execution failed")
                raise RuntimeError(err or "Shortcut file was not created")

            self.manifest.data["desktop_shortcut_path"] = str(shortcut_path)
            self.manifest.save()
            self.append_summary(f"Shortcut created: {shortcut_path}\n")
            QtWidgets.QMessageBox.information(self, "Success", "Desktop shortcut created successfully.")
        except Exception as e:
            self.append_debug(f"[SHORTCUT] Failed: {e}\n")
            QtWidgets.QMessageBox.warning(self, "Shortcut Error", f"Failed to create shortcut: {e}")

    def on_cancel(self):
        if self.worker and self.worker.isRunning():
            if self._cancelling:
                return
            self._cancelling = True
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.setText("Cancelling...")
            try:
                self.worker.request_stop()
            except Exception:
                pass
            self.append_summary("\nCancellation requested. Cleaning up...\n")
            poll = QtCore.QTimer(self)
            poll.setInterval(200)

            def _reenable():
                if not self.worker or not self.worker.isRunning():
                    poll.stop()
                    poll.deleteLater()
                    self._cancelling = False
                    self.btn_cancel.setText("Cancel")
                    self.btn_cancel.setEnabled(True)
                    self._set_controls_busy(False)
                    self.current_pbar.setRange(0, 100)
                    self.current_pbar.setFormat("Current: %p%")
                    self.status_lbl.setText("Cancelled")
                    for it in self.step_items:
                        if it._status.text() == "Running":
                            it.set_state("pending")

            poll.timeout.connect(_reenable)
            poll.start()
        else:
            self.close()

    def closeEvent(self, event: QtGui.QCloseEvent):
        if self.worker and self.worker.isRunning():
            self.worker.request_stop()
            self.worker.wait(4000)
        if self.version_fetcher and self.version_fetcher.isRunning():
            self.version_fetcher.requestInterruption()
            self.version_fetcher.wait(1500)
        if self._mutex_handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None
        super().closeEvent(event)


# ----------------------------- Main -----------------------------
def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setStyle("Fusion")
    win = InstallerWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
