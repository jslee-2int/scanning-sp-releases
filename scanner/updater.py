"""Update check / download against the License Hub release feed.

The feed (GET /api/v1/releases/latest?product=...) has the same JSON shape as GitHub's
"latest release": tag_name, body, html_url and the assets ScanningSP-Setup-<ver>.exe and
ScanningSP-Setup-<ver>.exe.sha256 (installer\\release.ps1 uploads the installer; the server
serves the checksum).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from scanner import __version__

PRODUCT = "ssp_program"  # product id on the update server
UPDATE_SERVER = os.environ.get("SCANING_SP_UPDATE_SERVER", "https://ls.2int.duckdns.org")
LATEST_URL = f"{UPDATE_SERVER}/api/v1/releases/latest?product={PRODUCT}"
RELEASES_PAGE = f"{UPDATE_SERVER}/p/{PRODUCT}"
USER_AGENT = f"ScanningSP/{__version__}"


class UpdateError(Exception):
    pass


@dataclass
class Release:
    version: str
    notes: str
    page_url: str
    installer_url: str
    installer_name: str
    installer_size: int
    sha256_url: str


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def is_newer(remote: str, local: str = __version__) -> bool:
    return parse_version(remote) > parse_version(local)


def can_install() -> bool:
    """Only an installed (frozen) build can update itself; a dev checkout cannot."""
    return bool(getattr(sys, "frozen", False))


class NoRelease(UpdateError):
    """The server has no published release for this product yet."""


def _get(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NoRelease("공개된 릴리스가 없습니다.") from None
        raise UpdateError(f"업데이트 서버 오류 (HTTP {e.code})") from None
    except OSError as e:
        raise UpdateError(f"업데이트 서버에 연결할 수 없습니다: {getattr(e, 'reason', e)}") from None


def latest_release(timeout: float = 8) -> Release:
    data = json.loads(_get(LATEST_URL, timeout))
    version = data["tag_name"].lstrip("v")
    assets = {a["name"]: a for a in data.get("assets", [])}
    exe = next((a for n, a in assets.items() if n.lower().endswith(".exe")), None)
    if exe is None or exe["name"] + ".sha256" not in assets:
        raise UpdateError(f"릴리스 {version}에 설치 파일 또는 체크섬이 없습니다.")
    return Release(version, data.get("body") or "", data["html_url"],
                   exe["browser_download_url"], exe["name"], exe["size"],
                   assets[exe["name"] + ".sha256"]["browser_download_url"])


def check(timeout: float = 8) -> Release | None:
    """Newer release, or None when up to date (or nothing published yet).
    Raises UpdateError on network/format errors."""
    try:
        rel = latest_release(timeout)
    except NoRelease:
        return None
    return rel if is_newer(rel.version) else None


def download(rel: Release, progress: Callable[[int, int], bool] | None = None) -> Path:
    """Download the installer to %TEMP% and verify its SHA-256.
    progress(done, total) may return False to cancel."""
    expected = _get(rel.sha256_url, 15).decode().split()[0].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("체크섬 파일 형식이 올바르지 않습니다.")
    path = Path(tempfile.gettempdir()) / rel.installer_name
    req = urllib.request.Request(rel.installer_url, headers={"User-Agent": USER_AGENT})
    sha, done = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(path, "wb") as f:
            total = int(r.headers.get("Content-Length") or rel.installer_size)
            while chunk := r.read(256 * 1024):
                f.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress and progress(done, total) is False:
                    raise UpdateError("다운로드를 취소했습니다.")
    except OSError as e:
        path.unlink(missing_ok=True)
        raise UpdateError(f"다운로드 실패: {getattr(e, 'reason', e)}") from None
    except UpdateError:
        path.unlink(missing_ok=True)
        raise
    if sha.hexdigest() != expected:
        path.unlink(missing_ok=True)
        raise UpdateError("다운로드한 파일의 체크섬이 일치하지 않습니다. 다시 시도하세요.")
    return path


def launch_installer(path: Path) -> None:
    """Start the installer (UAC prompt) and return; the caller must quit the app right away.
    /RELAUNCH=1 makes the installer start the program again when it is done."""
    args = "/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /RELAUNCH=1"
    if os.name == "nt":
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "open", str(path), args, None, 1)
        if rc <= 32:  # user declined UAC, file missing, ...
            raise UpdateError(f"설치 프로그램을 실행하지 못했습니다 (code {rc}).")
    else:
        subprocess.Popen([str(path), *args.split()])
