"""genie.host.dialogs — native Windows file dialogs for the Studio surface.

The browser can only offer an ``<input type=file>`` picker; Studio's window
and its Open/Save/Save As need the **real** OS dialog (path entry, recent
places, overwrite prompt). This module wraps ``comdlg32`` directly — no
tkinter, no main-thread restrictions (host requests are served on a worker
thread).

Tk-free on purpose: tkinter needs the main thread on Windows, and the host
serves HTTP on a thread pool; ctypes dialogs are thread-agnostic.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

__all__ = ["ask_open", "ask_save", "ask_folder"]

_MB = 8 * 1024 * 1024
_MAX_PATH = 32767


class _OpenFileNameW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", wintypes.LPWSTR),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", wintypes.LPARAM),
        ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", ctypes.c_void_p),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


_OFN_OVERWRITEPROMPT = 0x00000002
_OFN_NOCHANGEDIR = 0x00000008
_OFN_PATHMUSTEXIST = 0x00000800
_OFN_FILEMUSTEXIST = 0x00001000
_OFN_EXPLORER = 0x00080000

_comdlg32 = ctypes.WinDLL("comdlg32")
_user32 = ctypes.WinDLL("user32")


def _owner_hwnd():
    """The foreground window at request time = the Studio window the user
    just clicked in. Passing it as ``hwndOwner`` makes the dialog **owned**
    by that window: it appears on top instantly instead of waiting ~1 s for
    Windows' focus-steal prevention to let a background process's window
    come forward (2026-12-01 实测：窗口 43ms 即存在、1 s 后才前台)."""
    try:
        return _user32.GetForegroundWindow()
    except Exception:                     # noqa: BLE001 — non-Windows edge
        return None


def _filter(filters):
    """``[("Genie simulation", "*.gensim")]`` → the double-NUL filter string."""
    if not filters:
        filters = [("All files", "*.*")]
    out = []
    for label, pattern in filters:
        out.append(f"{label} ({pattern})\0{pattern}\0")
    out.append("\0")
    return "".join(out)


def _run(which: str, title: str, filters, initial, defext, flags) -> str | None:
    import os
    if initial:
        # Windows 分隔符归一：comdlg32 对 "C:/a/b" 这类混合分隔符的
        # lpstrFile 会直接失败且不弹窗（2026-11-22 实测）。
        initial = os.path.normpath(initial)
    buf = ctypes.create_unicode_buffer(_MAX_PATH)
    if initial:
        buf.value = initial
    ofn = _OpenFileNameW()
    ofn.lStructSize = ctypes.sizeof(_OpenFileNameW)
    ofn.hwndOwner = _owner_hwnd()
    ofn.lpstrFilter = ctypes.c_wchar_p(_filter(filters))
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = _MAX_PATH
    ofn.lpstrTitle = title or None
    if initial:
        import os
        d = os.path.dirname(initial)
        if d:
            ofn.lpstrInitialDir = d
    ofn.lpstrDefExt = defext or None
    ofn.Flags = _OFN_EXPLORER | _OFN_NOCHANGEDIR | _OFN_PATHMUSTEXIST | flags
    ok = _comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
    if not ok:
        return None
    return buf.value or None


def ask_open(title="Open simulation", filters=None, initial=None) -> str | None:
    """Show the native Open dialog; ``None`` = cancelled."""
    return _run("open", title, filters, initial, defext="gensim",
                flags=_OFN_FILEMUSTEXIST)


def ask_save(title="Save simulation", filters=None, initial=None) -> str | None:
    """Show the native Save As dialog (overwrite confirmation included)."""
    return _run("save", title, filters, initial, defext="gensim",
                flags=_OFN_OVERWRITEPROMPT)


# ── folder picker（Set directory；现代 IFileDialog，FOS_PICKFOLDERS）──
# vtable 次序以本机 SDK ShObjIdl_core.h 为准（IFileDialog: SetOptions=9,
# SetFolder=12, SetTitle=17, GetResult=20；IShellItem: GetDisplayName=5）。

_IID_IFileDialog = "{42f85136-DB7E-439C-85F1-E4075D135FC8}"
_CLSID_FileOpenDialog = "{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}"
_IID_IShellItem = "{43826D1E-E718-42EE-BC55-A1E261C37BFE}"
_FOS_PICKFOLDERS = 0x20
_FOS_FORCEFILESYSTEM = 0x40
_SIGDN_FILESYSPATH = 0x80058000


def _guid(text: str):
    """``"{...}"`` → GUID bytes in REFIID memory layout
    (LE dword, LE word, LE word, 8 raw bytes) for CoCreateInstance & co."""
    raw = text.strip("{}").replace("-", "")
    b = bytes.fromhex(raw)
    return (ctypes.c_char * 16).from_buffer_copy(
        b[0:4][::-1] + b[4:6][::-1] + b[6:8][::-1] + b[8:16])


def _call(obj, index, *args):
    """One COM vtable call: obj is a c_void_p interface pointer.
    对象第一个 qword = vtable 指针 → 再索引才是槽位（差一次解引用，
    2026-11-30 实测 access violation 教训）。"""
    obj_at = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))
    vt = ctypes.cast(obj_at[0], ctypes.POINTER(ctypes.c_void_p))
    fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p,
                            *[a[0] for a in args])(vt[index])
    return fn(obj, *[a[1] for a in args])


def ask_folder(title="Choose working directory", initial=None) -> str | None:
    """Show the native folder picker (modern Vista+ IFileDialog);
    ``None`` = cancelled. Thread-agnostic (COM init balanced per call)."""
    import os
    if initial:
        initial = os.path.normpath(initial)
    ole32 = ctypes.OleDLL("ole32")
    shell32 = ctypes.OleDLL("shell32")
    init_hr = ole32.CoInitializeEx(None, 0x2)         # APARTMENTTHREADED
    must_uninit = init_hr == 0                         # S_OK (S_FALSE = already)
    try:
        dlg = ctypes.c_void_p()
        ole32.CoCreateInstance(_guid(_CLSID_FileOpenDialog), None,
                               0x1 | 0x4 | 0x10,      # CLSCTX_INPROC|LOCAL|REMOTE
                               _guid(_IID_IFileDialog),
                               ctypes.byref(dlg))
        opts = ctypes.c_uint(0)
        _call(dlg, 10, (ctypes.POINTER(ctypes.c_uint), ctypes.byref(opts)))
        opts.value |= _FOS_PICKFOLDERS | _FOS_FORCEFILESYSTEM
        _call(dlg, 9, (ctypes.c_uint, opts.value))
        if title:
            _call(dlg, 17, (ctypes.c_wchar_p, title))
        if initial and os.path.isdir(initial):
            psi = ctypes.c_void_p()
            shell32.SHCreateItemFromParsingName(
                ctypes.c_wchar_p(initial), None, _guid(_IID_IShellItem),
                ctypes.byref(psi))
            _call(dlg, 12, (ctypes.c_void_p, psi))
            _call(psi, 2)                              # Release
        try:
            hr = _call(dlg, 3, (ctypes.c_void_p, _owner_hwnd()))  # Show(owner)
        except OSError:
            hr = 1                                        # 取消（ctypes 把失败 HRESULT 抛成 OSError）
        if hr != 0:                                       # cancel / error
            _call(dlg, 2)
            return None
        res = ctypes.c_void_p()
        _call(dlg, 20, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(res)))
        _call(dlg, 2)                                  # Release dialog
        path = ctypes.c_wchar_p()
        _call(res, 5, (ctypes.c_uint, _SIGDN_FILESYSPATH),
              (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(path)))
        out = ctypes.wstring_at(path.value) if path.value else None
        _call(res, 2)                                  # Release item
        ole32.CoTaskMemFree(path)
        return out
    finally:
        if must_uninit:
            ole32.CoUninitialize()
