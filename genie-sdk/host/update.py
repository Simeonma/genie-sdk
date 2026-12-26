"""Prepare the production SDK release. No URL, path or command comes from the UI."""
from __future__ import annotations

import hashlib
import io
import json
import tempfile
import threading
from contextlib import suppress
from email.parser import BytesHeaderParser
from importlib import metadata
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from packaging.version import Version

from genie import __version__, paths
from genie.net._http import call
from genie.net.errors import GenieHTTPError
from .app import DEFAULT_GATEWAY

_RELEASE = "https://api.github.com/repos/Simeonma/genie-sdk/releases/tags/v"
_MAX_BYTES = 64 * 1024 * 1024


def installed_wheel() -> bool:
    """An editable checkout must never update a different installed copy."""
    try:
        dist = metadata.distribution("genie-sdk")
    except metadata.PackageNotFoundError:
        return False
    return (dist.version == __version__
            and Path(dist.locate_file("genie/host/update.py")).resolve() == Path(__file__).resolve())


def _fetch(url, limit):
    with call("GET", url, headers={"User-Agent": f"Genie-Studio/{__version__}"}) as response:
        if response.status != 200:
            raise RuntimeError(f"Update unavailable (HTTP {response.status}). Try again later.")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("unexpected download size")
        return data


def _verified_wheel(version):
    # The gateway switches after publication. Its version selects the exact
    # release, including prereleases which GitHub omits from /latest.
    release = json.loads(_fetch(_RELEASE + version, 1024 * 1024))
    if release["tag_name"] != "v" + version or release["draft"]:
        raise ValueError("unexpected tag")
    name = f"genie-sdk-{version}.zip"
    asset, = (item for item in release["assets"] if item["name"] == name)
    size = asset["size"]
    if not 0 < size <= _MAX_BYTES:
        raise ValueError("invalid size")
    data = _fetch(f"{DEFAULT_GATEWAY}/assets/downloads/{name}", size)
    if len(data) != size or "sha256:" + hashlib.sha256(data).hexdigest() != asset["digest"]:
        raise ValueError("release checksum mismatch")

    # Never unpack or run scripts from the archive. Keep the verified wheel
    # in memory until the user has finished saving or cancels.
    filename = f"genie_sdk-{version}-py3-none-any.whl"
    with ZipFile(io.BytesIO(data)) as package:
        wheel, = (item for item in package.infolist() if item.filename.endswith(".whl"))
        if wheel.filename != filename or wheel.file_size > _MAX_BYTES:
            raise ValueError("unexpected wheel")
        payload = package.read(wheel)
    with ZipFile(io.BytesIO(payload)) as whl:
        info = whl.getinfo(f"genie_sdk-{version}.dist-info/METADATA")
        if info.file_size > 1024 * 1024:
            raise ValueError("invalid metadata")
        meta = BytesHeaderParser().parsebytes(whl.read(info))
        if meta["Name"] != "genie-sdk" or meta["Version"] != version:
            raise ValueError("unexpected SDK version")
    return filename, payload


class Updater:
    """One Studio process, one checked version and at most one pending wheel."""

    def __init__(self, app, *, native):
        self.app = app
        self.native = native
        self.installing = False
        self.after_stop = None
        self._lock = threading.Lock()
        self._latest = self._wheel = None
        self._notice = Path(paths.home()).resolve() / "update.txt"

    def check(self):
        with self._lock:
            result = dict(supported=True, native=self.native, current=__version__, latest=None)
            with suppress(OSError, UnicodeError):
                result["notice"] = self._notice.read_text(encoding="utf-8")
                self._notice.unlink()
            try:
                res = self.app.gw_call("GET", "/api/health", upstream={})
                version = json.loads(b"".join(res.chunks))["sdk_version"]
                parsed = Version(version)
                if res.status != 200 or str(parsed) != version:
                    raise ValueError("invalid version")
                latest = version if parsed > Version(__version__) else None
            except (GenieHTTPError, ValueError, KeyError, TypeError) as exc:
                self._latest = self._wheel = None
                if "notice" in result:
                    return dict(result, unavailable=True)
                raise RuntimeError("Could not reach the release service.") from exc
            if self._latest != latest:
                self._wheel = None
            self._latest = result["latest"] = latest
            return result

    def download(self, version):
        with self._lock:
            if self.installing or not version or version != self._latest:
                raise RuntimeError("Check for updates again.")
            if self._wheel is None:
                try:
                    self._wheel = _verified_wheel(version)
                except GenieHTTPError as exc:
                    raise RuntimeError("Download failed. Check your connection and retry.") from exc
                except (BadZipFile, KeyError, TypeError, ValueError) as exc:
                    raise RuntimeError("The SDK download could not be verified. Try again later.") from exc

    def install(self, version):
        from . import _install

        with self._lock:
            if self.installing or not self._wheel or version != self._latest:
                raise RuntimeError("Check for updates and download the release first.")
            filename, payload = self._wheel
            wheel = None
            try:
                wheel = Path(tempfile.mkdtemp(prefix="genie-update-")) / filename
                wheel.write_bytes(payload)
                self.after_stop = _install.spawn(wheel, version, self.native, self.app.port,
                                                 self.app.workspace, self._notice)
            except (OSError, RuntimeError) as exc:
                if wheel is not None:
                    with suppress(OSError):
                        wheel.unlink(missing_ok=True)
                        wheel.parent.rmdir()
                raise RuntimeError("Could not start the SDK installer. Please retry.") from exc
            self.installing = True
            self._wheel = None
