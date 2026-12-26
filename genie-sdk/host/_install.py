"""Run as a standalone script so replacing the SDK never mixes two imports."""
from __future__ import annotations

from contextlib import suppress
import os
from pathlib import Path
import site
import subprocess
import sys
import sysconfig
import time

_WINDOWS = os.name == "nt"
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_QUIET = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, creationflags=_HIDDEN)


def _target():
    # Do not resolve a venv's python symlink to the system interpreter.
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":
        py = py.with_name("python.exe")
    root = Path(__file__).resolve().parents[2]
    if root == Path(sysconfig.get_path("purelib")).resolve():
        return py, "--no-user", Path(sysconfig.get_path("scripts"))
    if (site.ENABLE_USER_SITE and not os.environ.get("PYTHONUSERBASE")
            and root == Path(site.getusersitepackages()).resolve()):
        scheme = sysconfig.get_preferred_scheme("user")
        return py, "--user", Path(sysconfig.get_path("scripts", scheme=scheme))
    raise RuntimeError("Cannot safely identify the SDK installation.")


def spawn(wheel: Path, version: str, native: bool, port: int, workspace: str, notice: Path):
    """On Unix return an exec callback for the foreground CLI after Studio stops."""
    py, scope, scripts = _target()
    argv = [str(py), "-I", "-S", str(Path(__file__).resolve()), str(os.getpid()),
            str(scripts), scope, str(wheel), version, str(int(native)), str(port),
            str(workspace), str(notice)]
    if _WINDOWS:
        subprocess.Popen(argv, cwd=py.parent, **_QUIET)
        return None
    return lambda: os.execv(py, argv)


def _wait_for_exit(pid, scripts, timeout=30):
    """Wait for Studio and the outer pip launchers, including venv redirects."""
    import _winapi as win

    if pid:
        try:
            handle = win.OpenProcess(win.SYNCHRONIZE, False, pid)
        except OSError as exc:
            if exc.winerror != 87:  # ERROR_INVALID_PARAMETER: pid already gone
                raise
        else:
            try:
                if win.WaitForSingleObject(handle, timeout * 1000) != win.WAIT_OBJECT_0:
                    raise TimeoutError
            finally:
                win.CloseHandle(handle)
    # The launchers can outlive the Python process. Probe without changing them.
    deadline = time.monotonic() + timeout
    for name in ("genie.exe", "genie-studio.exe"):
        while True:
            try:
                handle = win.CreateFile(str(scripts / name), win.GENERIC_WRITE, 0, 0,
                                        win.OPEN_EXISTING, 0, 0)
            except FileNotFoundError:
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError from exc
                time.sleep(0.1)
            else:
                win.CloseHandle(handle)
                break


def _alert(message):
    if _WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "GENIE-OPTICS Studio", 0x10)
    else:
        print(message, file=sys.stderr)


def _python(scope):
    # An explicit user install needs its user site. Never run -m pip in a case.
    return [sys.executable, "-E" if scope == "--user" else "-I"]


def _restart(scope, native, port, workspace):
    entry = "studio_main" if native else "main"
    code = ("import os,sys;sys.path[:]=[p for p in sys.path if p];"
            f"from genie.host.cli import {entry};os.chdir(sys.argv[1]);"
            f"sys.exit({entry}(sys.argv[2:]))")
    argv = _python(scope) + ["-c", code, workspace]
    if not native:
        argv.extend(["studio", "--browser"])
    argv.extend(["--port", str(port)])
    if not _WINDOWS:
        os.execv(sys.executable, argv)  # keep foreground terminal and Ctrl+C
        return
    flags = 0x08000000 if native else 0x10  # CREATE_NO_WINDOW / CREATE_NEW_CONSOLE
    proc = subprocess.Popen(argv, creationflags=flags)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        return
    raise OSError("Studio exited during startup.")


def _finish(pid, scripts, scope, wheel, version, native, port, workspace, notice):
    restart = not _WINDOWS
    reason = "Studio is still open or the launchers are not writable"
    try:
        if _WINDOWS:
            _wait_for_exit(pid, scripts)
            restart = True
        reason = "pip could not install the package. Check permissions and connectivity"
        py = _python(scope)
        # Pin the installation scope. Ignore pip redirects such as PIP_TARGET.
        subprocess.run(py + ["-m", "pip", "--isolated", "--disable-pip-version-check",
                             "--no-input", "install", scope, str(wheel),
                             "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"],
                       check=True, env=dict(os.environ, PIP_CONFIG_FILE=os.devnull), **_QUIET)
        reason = "the installed version could not be verified"
        check = ("import sys,genie,importlib.metadata as md;"
                 "sys.exit(0 if genie.__version__ == md.version('genie-sdk') == sys.argv[1] else 1)")
        subprocess.run(py + ["-c", check, version], check=True, timeout=30, **_QUIET)
        message = f"Updated to Genie SDK {version}."
    except (OSError, subprocess.SubprocessError):
        message = f"Update failed for Genie SDK {version}. {reason}."
    finally:
        with suppress(OSError):
            wheel.unlink()
            wheel.parent.rmdir()  # only if empty
    try:
        notice.write_text(message, encoding="utf-8")
    except OSError:
        _alert(message)
    if not restart:
        _alert(message)
        return
    try:
        _restart(scope, native, port, workspace)
    except OSError:
        message += " Could not restart Studio. Please reopen it manually."
        with suppress(OSError):
            notice.write_text(message, encoding="utf-8")
        _alert(message)


if __name__ == "__main__":
    _, pid, scripts, scope, wheel, version, native, port, workspace, notice = sys.argv
    os.chdir(Path(sys.executable).parent)
    _finish(int(pid), Path(scripts), scope, Path(wheel), version, native == "1",
            int(port), workspace, Path(notice))
