#!/usr/bin/env python3
"""
Quill OS Installer and Configuration  (qsetup.py)
=================================================
A small Windows tool for installing / updating Quill OS:

  * browse any drive (USB included), select several items, copy / cut / paste, move, extract .zip files and copy paths
    - copy / move / delete / zip extraction are handed to Windows Explorer's own engine (its progress + replace dialogs)
  * delete the Quill OS folder (so a new zip can be unzipped in its place)
  * boot Quill OS (it asks where to boot: Terminal or Kernel), open its core system folder (after a warning)
  * build Quill OS (opens build.bat)
  * change the Quill OS disk size and apply it to the system

Needs Python 3.8+ with tkinter (the normal python.org install has it).   Run:  py qsetup.py   (or launch.bat)
Pure standard library.
"""
import ctypes
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
import zlib

IS_WIN = os.name == "nt"
APP = "Quill OS Installer and Configuration"
VERSION = "1.7"
MAX_LIMIT_MB = 128                      # the same ceiling Quill OS itself uses


# ===================================================================================================== settings
def tool_dir():
    return os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))


def config_dir():
    base = os.environ.get("QUILLSETUP_HOME")
    if base:
        return base
    if IS_WIN:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "QuillSetup")
    return os.path.join(os.path.expanduser("~"), ".config", "QuillSetup")


def load_cfg():
    try:
        with open(os.path.join(config_dir(), "config.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cfg(cfg):
    try:
        os.makedirs(config_dir(), exist_ok=True)
        with open(os.path.join(config_dir(), "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=1)
    except OSError:
        pass


# ===================================================================================================== finding Quill
def is_os_dir(p):
    return bool(p) and os.path.isfile(os.path.join(p, "quillos.py")) and os.path.isdir(os.path.join(p, "osimage"))


def _subdirs(p):
    try:
        return [os.path.join(p, n) for n in sorted(os.listdir(p)) if os.path.isdir(os.path.join(p, n))]
    except OSError:
        return []


def search_roots():
    roots, seen = [], set()
    d = tool_dir()
    for _ in range(4):
        roots.append(d)
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    home = os.path.expanduser("~")
    for base in (home, os.environ.get("OneDrive", ""), os.environ.get("OneDriveConsumer", "")):
        if base:
            roots += [os.path.join(base, "Documents", "Quill"), os.path.join(base, "Documents"),
                      os.path.join(base, "Desktop"), os.path.join(base, "Downloads")]
    roots.append(os.getcwd())
    out = []
    for r in roots:
        k = os.path.normcase(os.path.abspath(r))
        if k not in seen and os.path.isdir(r):
            seen.add(k)
            out.append(os.path.abspath(r))
    return out


def find_dir(marker):
    """First folder near here (or in Documents / Desktop / Downloads) that passes `marker`."""
    for r in search_roots():
        if marker(r):
            return r
        kids = _subdirs(r)
        for k in kids:
            if marker(k):
                return k
        for k in kids:                               # one more level, but only inside folders named like Quill
            if "quill" in os.path.basename(k).lower():
                for k2 in _subdirs(k):
                    if marker(k2):
                        return k2
    return ""


def desktop_dirs():
    dirs = []
    if IS_WIN:
        try:
            buf = ctypes.create_unicode_buffer(520)
            for csidl in (0x10, 0x00):
                if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
                    dirs.append(buf.value)
        except Exception:
            pass
    home = os.path.expanduser("~")
    for base in (home, os.environ.get("OneDrive", ""), os.environ.get("OneDriveConsumer", "")):
        if base:
            dirs.append(os.path.join(base, "Desktop"))
    out = []
    for d in dirs:
        if os.path.isdir(d) and os.path.normcase(d) not in [os.path.normcase(x) for x in out]:
            out.append(d)
    return out


def find_shortcut(words, banned=()):
    folders = desktop_dirs()
    if os.environ.get("APPDATA"):
        folders.append(os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs"))
    for d in folders:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            low = n.lower()
            if low.endswith(".lnk") and any(w in low for w in words) and not any(b in low for b in banned):
                return os.path.join(d, n)
    return ""


BOOT_EXE_TEMPLATE = r"C:\Users\%USERNAME%\OneDrive\Documents\Quill\QuillOS\dist\QuillOS.exe"
BUILD_BAT_TEMPLATE = r"C:\Users\%USERNAME%\OneDrive\Documents\Quill\QuillOS\build.bat"


def fixed_boot_exe():
    """The exact QuillOS.exe that 'Boot Quill OS' starts (%USERNAME% is filled in with the signed-in Windows user)."""
    return os.path.expandvars(BOOT_EXE_TEMPLATE)


def boot_target(os_dir):
    """What 'Boot Quill OS' starts: QuillOS.exe, else launch.bat. -> (path, kind)"""
    for rel in (os.path.join("dist", "QuillOS.exe"), "QuillOS.exe"):
        p = os.path.join(os_dir, rel) if os_dir else ""
        if p and os.path.isfile(p):
            return p, "QuillOS.exe"
    p = os.path.join(os_dir, "launch.bat") if os_dir else ""
    if p and os.path.isfile(p) and is_os_dir(os_dir):
        return p, "launch.bat"
    return "", ""


# ===================================================================================================== starting things
def prepare_child_env():
    """Programs started from here must not inherit this program's PyInstaller settings.  When QuillSetup.exe (a PyInstaller
    program) starts QuillOS.exe (another one) and passes those settings on, QuillOS.exe looks for its files inside
    QuillSetup's temporary folder and stops with a KERNEL PANIC (boot.q not found).  This clears them for everything we start."""
    for k in list(os.environ):
        if k == "_MEIPASS2" or k.startswith("_PYI_"):
            os.environ.pop(k, None)
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for k in ("QUILL_OWN_WINDOW", "QUILL_NO_RELAUNCH"):         # Quill's own switches never carry over either
        os.environ.pop(k, None)


def start_file(path, cwd=None, admin=False):
    """Open a file / shortcut / batch file like a double-click; admin=True asks Windows for administrator
    permission first (the UAC question).  -> (ok, message)"""
    if not IS_WIN:
        return False, "this only works on Windows"
    try:
        prepare_child_env()
        sh = ctypes.windll.shell32.ShellExecuteW
        sh.restype = ctypes.c_void_p
        sh.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        rc = sh(None, "runas" if admin else "open", path, None, cwd or os.path.dirname(path), 1) or 0
        if rc > 32:
            return True, ""
        if admin and rc in (5, 1223):
            return False, "administrator permission was refused"
        return False, {2: "file not found", 3: "path not found", 5: "access denied"}.get(rc, "Windows error code %s" % rc)
    except Exception as e:
        return False, str(e)


def open_in_explorer(path, select=False):
    if not IS_WIN:
        return False, "Windows Explorer is only on Windows"
    try:
        if select and os.path.exists(path):
            subprocess.Popen(["explorer.exe", "/select," + os.path.normpath(path)])
        else:
            subprocess.Popen(["explorer.exe", os.path.normpath(path)])
        return True, ""
    except OSError as e:
        return False, str(e)


def quill_os_running():
    """True when a QuillOS.exe process is running (a copy started with 'py quillos.py' cannot be seen)."""
    if not IS_WIN:
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq QuillOS.exe", "/NH"], capture_output=True, text=True,
                           timeout=10, creationflags=0x08000000)
        return "quillos.exe" in r.stdout.lower()
    except Exception:
        return False


# ===================================================================================================== drives / folders
def list_drives():
    """[(root, text)] for every drive on the computer, USB drives included."""
    out = []
    if IS_WIN:
        k = ctypes.windll.kernel32
        old = k.SetErrorMode(1)                      # no "insert a disk" pop-ups
        try:
            mask = k.GetLogicalDrives()
            kinds = {2: "USB / removable", 3: "Local disk", 4: "Network", 5: "CD / DVD", 6: "RAM disk"}
            for i in range(26):
                if not mask & (1 << i):
                    continue
                root = chr(65 + i) + ":\\"
                kind = k.GetDriveTypeW(root)
                label = ctypes.create_unicode_buffer(261)
                ok = k.GetVolumeInformationW(root, label, 261, None, None, None, None, 0)
                text = root + "  " + kinds.get(kind, "Drive")
                if ok and label.value:
                    text += "  (" + label.value + ")"
                elif not ok:
                    text += "  (not ready)"
                out.append((root, text))
        finally:
            k.SetErrorMode(old)
    else:
        out.append(("/", "/  Root"))
        for base in ("/media", "/mnt"):
            for p in _subdirs(base):
                out.append((p, p + "  (mounted)"))
    return out


def quick_places():
    home = os.path.expanduser("~")
    places = [("Home", home)]
    for n in ("Desktop", "Documents", "Downloads"):
        p = os.path.join(home, n)
        if os.path.isdir(p):
            places.append((n, p))
    return places


def list_dir(path):
    """[(name, is_dir, size, mtime)] folders first.  Raises OSError."""
    rows = []
    with os.scandir(path) as it:
        for e in it:
            try:
                isd = e.is_dir()
                st = e.stat()
                rows.append((e.name, isd, 0 if isd else st.st_size, st.st_mtime))
            except OSError:
                rows.append((e.name, False, 0, 0))
    rows.sort(key=lambda r: (not r[1], r[0].lower()))
    return rows


def human(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return "%d B" % n if u == "B" else "%.1f %s" % (n, u)
        n /= 1024


# ===================================================================================================== Explorer's file engine
FO_MOVE, FO_COPY, FO_DELETE = 1, 2, 3
FOF_RENAMEONCOLLISION, FOF_ALLOWUNDO = 0x8, 0x40


def _unique(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s (%d)%s" % (stem, n, ext)):
        n += 1
    return "%s (%d)%s" % (stem, n, ext)


def shell_op(op, sources, dest=None, flags=0):
    """Copy / move / delete with Windows Explorer's own engine (its progress and 'replace?' dialogs).
    op: 'copy' | 'move' | 'delete'.  -> (ok, message)"""
    sources = [os.path.normpath(s) for s in sources]
    if not sources:
        return False, "nothing selected"
    if IS_WIN:
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 0
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                        ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        src = ctypes.create_unicode_buffer("\0".join(sources) + "\0\0")
        dst = ctypes.create_unicode_buffer(os.path.normpath(dest) + "\0\0") if dest else None
        fo = SHFILEOPSTRUCTW()
        fo.wFunc = {"move": FO_MOVE, "copy": FO_COPY, "delete": FO_DELETE}[op]
        fo.pFrom = ctypes.cast(src, ctypes.c_void_p)
        fo.pTo = ctypes.cast(dst, ctypes.c_void_p) if dst is not None else None
        fo.fFlags = flags | FOF_ALLOWUNDO if op != "delete" else flags
        try:
            rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(fo))
        except Exception as e:
            return False, str(e)
        if rc != 0:
            return False, "Windows reported error 0x%X" % rc
        if fo.fAnyOperationsAborted:
            return False, "cancelled"
        return True, ""
    # not Windows (only used when testing): do it with plain Python
    try:
        for s in sources:
            if op == "delete":
                shutil.rmtree(s) if os.path.isdir(s) else os.remove(s)
                continue
            target = os.path.join(dest, os.path.basename(s))
            if flags & FOF_RENAMEONCOLLISION:
                target = _unique(target)
            elif os.path.exists(target):
                if os.path.isdir(target) and os.path.isdir(s):
                    for n in os.listdir(s):                      # merge
                        shell_op(op, [os.path.join(s, n)], target)
                    if op == "move":
                        shutil.rmtree(s, ignore_errors=True)
                    continue
                os.remove(target)
            if op == "copy":
                shutil.copytree(s, target) if os.path.isdir(s) else shutil.copy2(s, target)
            else:
                shutil.move(s, target)
        return True, ""
    except OSError as e:
        return False, str(e)


def remove_tree(path, tries=12):
    """Delete a folder for good, however stubborn: retries (Explorer's extractor can hold files for a moment), clears
    read-only flags, then Explorer's own silent delete, then rmdir.  -> True when it is gone."""
    def fix(func, p, *_):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    for _ in range(tries):
        if not os.path.lexists(path):
            return True
        try:
            try:
                shutil.rmtree(path, onexc=fix)               # Python 3.12 and newer
            except TypeError:
                shutil.rmtree(path, onerror=fix)             # older Python
        except OSError:
            pass
        if not os.path.lexists(path):
            return True
        time.sleep(0.4)
    if IS_WIN:
        shell_op("delete", [path], flags=0x10 | 0x04 | 0x400)           # no questions, no windows, no Recycle Bin
        if os.path.lexists(path):
            try:
                subprocess.run(["cmd.exe", "/c", "rmdir", "/s", "/q", os.path.normpath(path)], timeout=60,
                               capture_output=True, creationflags=0x08000000)
            except (OSError, subprocess.SubprocessError):
                pass
    return not os.path.lexists(path)


TEMP_PREFIX = ".quillsetup_extracting"


def clean_stale_temp(dest_dir):
    """Remove leftovers of an earlier extraction in this folder."""
    try:
        for n in os.listdir(dest_dir):
            if n.startswith(TEMP_PREFIX):
                remove_tree(os.path.join(dest_dir, n), tries=3)
    except OSError:
        pass


def paste_items(mode, sources, dest_dir):
    """mode 'copy' or 'cut' (move).  Pasting a copy into the folder it came from makes a renamed copy."""
    if not os.path.isdir(dest_dir):
        return False, "the destination folder does not exist"
    for s in sources:
        d = os.path.normcase(os.path.abspath(dest_dir))
        if os.path.isdir(s) and (d + os.sep).startswith(os.path.normcase(os.path.abspath(s)) + os.sep):
            return False, "cannot put a folder inside itself"
    same = all(os.path.normcase(os.path.dirname(os.path.abspath(s))) == os.path.normcase(os.path.abspath(dest_dir))
               for s in sources)
    if mode == "cut":
        if same:
            return True, "already in this folder"
        return shell_op("move", sources, dest_dir)
    return shell_op("copy", sources, dest_dir, FOF_RENAMEONCOLLISION if same else 0)


# ===================================================================================================== zip files
_PS_EXTRACT = r'''
$ErrorActionPreference = 'Stop'
$zip = $args[0]; $dst = $args[1]
function CountItems($f) { $n = 0; foreach ($i in $f.Items()) { $n++; if ($i.IsFolder) { $n += CountItems $i.GetFolder } }; return $n }
$sh = New-Object -ComObject Shell.Application
$z = $sh.NameSpace($zip); $d = $sh.NameSpace($dst)
if ($z -eq $null -or $d -eq $null) { exit 3 }
$expected = CountItems $z
$d.CopyHere($z.Items(), 16)
$end = (Get-Date).AddMinutes(30); $have = 0; $last = -1; $same = 0
while ((Get-Date) -lt $end) {
  $all = @(Get-ChildItem -LiteralPath $dst -Recurse -Force -ErrorAction SilentlyContinue)
  $have = $all.Count
  $size = ($all | Where-Object { -not $_.PSIsContainer } | Measure-Object Length -Sum).Sum
  if ($have -ge $expected) { if ($size -eq $last) { $same++ } else { $same = 0 }; $last = $size; if ($same -ge 3) { break } }
  Start-Sleep -Milliseconds 400
}
if ($have -lt $expected) { exit 4 }
'''


def _extract_with_explorer(zip_path, out_dir):
    """Windows Explorer's own zip extraction (the Shell.Application engine). -> (ok, message)"""
    fd, ps1 = tempfile.mkstemp(suffix=".ps1")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
            f.write(_PS_EXTRACT)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1,
                            os.path.abspath(zip_path), os.path.abspath(out_dir)],
                           capture_output=True, text=True, timeout=3600, creationflags=0x08000000)
        if r.returncode == 0:
            return True, ""
        return False, (r.stderr or r.stdout or "exit code %d" % r.returncode).strip()[:300]
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    finally:
        try:
            os.remove(ps1)
        except OSError:
            pass


def _extract_with_python(zip_path, out_dir):
    try:
        base = os.path.realpath(out_dir)
        with zipfile.ZipFile(zip_path) as z:
            for info in z.infolist():
                target = os.path.realpath(os.path.join(out_dir, info.filename))
                if target != base and not target.startswith(base + os.sep):
                    return False, "the zip tries to write outside the folder: " + info.filename
            z.extractall(out_dir)
        return True, ""
    except (OSError, zipfile.BadZipFile) as e:
        return False, str(e)


def extract_zip(zip_path, dest_dir):
    """Extract a .zip next to where it is (into dest_dir).  A zip with one top folder (like QuillOS.zip) gives that
    folder; a zip of loose files gets a folder named after the zip.  -> (ok, message, result path)"""
    stem = os.path.splitext(os.path.basename(zip_path))[0]
    clean_stale_temp(dest_dir)
    tmp = _unique(os.path.join(dest_dir, TEMP_PREFIX))
    try:
        os.makedirs(tmp)
    except OSError as e:
        return False, "cannot write in this folder: %s" % e, ""
    try:
        ok, why = False, ""
        if IS_WIN:
            ok, why = _extract_with_explorer(zip_path, tmp)
            if not ok and not os.listdir(tmp):                  # Explorer's engine did not run at all: plain Python
                ok, why = _extract_with_python(zip_path, tmp)
        else:
            ok, why = _extract_with_python(zip_path, tmp)
        if not ok:
            return False, "extraction failed: " + why, ""
        kids = os.listdir(tmp)
        if not kids:
            return False, "the zip file is empty", ""
        if len(kids) == 1 and os.path.isdir(os.path.join(tmp, kids[0])):
            result = os.path.join(dest_dir, kids[0])
            ok, why = shell_op("move", [os.path.join(tmp, kids[0])], dest_dir)
        else:
            result = os.path.join(dest_dir, stem)
            os.makedirs(result, exist_ok=True)
            ok, why = shell_op("move", [os.path.join(tmp, k) for k in kids], result)
        if not ok:
            return False, why, ""
        return True, "", result
    finally:
        remove_tree(tmp)                                     # the work folder never stays behind


def zip_result_name(zip_path):
    """The folder an extraction creates inside the destination: the zip's one top folder (QuillOS.zip -> QuillOS), or a
    folder named after the zip when it holds loose files.  Never raises."""
    stem = os.path.splitext(os.path.basename(zip_path))[0]
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = [n.replace("\\", "/") for n in z.namelist() if n and n.strip("/")]
        tops = {n.split("/")[0] for n in names}
        if len(tops) == 1:
            top = tops.pop()
            if any(n.startswith(top + "/") for n in names):
                return top
    except Exception:
        pass
    return stem


def crumb_parts(path):
    """The clickable parts of an address bar: [(label, full path)], e.g. C:\\ > Users > me > Documents."""
    path = os.path.abspath(path)
    drive, rest = os.path.splitdrive(path)
    out = []
    if drive:
        root = drive + os.sep
        out.append((drive + os.sep if not drive.startswith("\\\\") else drive, root))
    else:
        root = os.sep
        out.append((os.sep, root))
    cur = root
    for part in [p for p in rest.replace("/", os.sep).split(os.sep) if p]:
        cur = os.path.join(cur, part)
        out.append((part, cur))
    if len(out) > 7:                                   # long paths: keep the start and the last five parts
        hidden = out[1:-5]
        out = [out[0], ("...", hidden[-1][1])] + out[-5:]
    return out


def subfolders(path):
    """Names of the folders inside `path` (hidden / system folders left out, like Explorer's tree).  [] when unreadable."""
    names = []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if not e.is_dir():
                        continue
                    attrs = getattr(e.stat(), "st_file_attributes", 0)
                    if attrs & 0x2 or attrs & 0x4 or e.name.startswith("$"):
                        continue
                    names.append(e.name)
                except OSError:
                    continue
    except OSError:
        return []
    names.sort(key=lambda n: n.lower())
    return names


def extract_and_delete(zip_path, dest_dir, delete=True):
    """extract_zip, then (unless delete is False) move the .zip to the Recycle Bin once everything is out.
    -> (ok, message, result path)"""
    ok, why, out = extract_zip(zip_path, dest_dir)
    if not ok:
        return False, why, out
    if not delete:
        return True, "zip kept", out
    ok2, why2 = shell_op("delete", [zip_path], flags=FOF_ALLOWUNDO | 0x10)       # 0x10: do not ask again
    if ok2 and not os.path.exists(zip_path):
        return True, "zip deleted", out
    return True, "the zip could not be deleted (%s)" % (why2 or "still in use"), out


# ===================================================================================================== Quill OS disk
def disk_path():
    p = os.environ.get("QUILLOS_DISK")
    if p:
        return p
    base = os.environ.get("QUILLOS_HOME")
    if not base:
        base = (os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "QuillOS") if IS_WIN
                else os.path.join(os.path.expanduser("~"), ".config", "QuillOS"))
    return os.path.join(base, "quillos.disk")


def read_disk(path):
    with open(path, "rb") as f:
        return json.loads(zlib.decompress(f.read()).decode("utf-8"))


def disk_used(root):
    total, stack = 0, [root]
    while stack:
        n = stack.pop()
        total += 64
        if n.get("t") == "d":
            stack.extend(n.get("c", {}).values())
        else:
            total += len(str(n.get("d", "")).encode("utf-8"))
    return total


def disk_info(path):
    """-> {"limit": bytes, "used": bytes}  (raises when there is no / a damaged disk)"""
    obj = read_disk(path)
    return {"limit": int(obj.get("limit", 16 * 1024 * 1024)), "used": disk_used(obj["root"])}


def set_disk_limit(path, mb):
    """Write a new size into the disk image (a copy of the old one is kept as .bak). -> (ok, message)"""
    try:
        mb = int(mb)
    except (TypeError, ValueError):
        return False, "type a whole number of megabytes"
    if mb < 1 or mb > MAX_LIMIT_MB:
        return False, "the size must be between 1 and %d MB" % MAX_LIMIT_MB
    try:
        obj = read_disk(path)
    except FileNotFoundError:
        return False, "Quill OS has not made its disk yet - start Quill OS once first"
    except (OSError, ValueError, zlib.error) as e:
        return False, "cannot read the disk image: %s" % e
    used = disk_used(obj["root"])
    if mb * 1024 * 1024 < used:
        return False, "that is smaller than the data already stored (%s)" % human(used)
    obj["limit"] = mb * 1024 * 1024
    try:
        shutil.copy2(path, path + ".bak")
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(zlib.compress(json.dumps({"limit": obj["limit"], "root": obj["root"]}).encode("utf-8"), 6))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        return False, "cannot write the disk image: %s" % e
    return True, ""


def request_disk_limit_running(path, mb):
    """Quill OS is open: leave it a note (quillos.disk.resize) instead of touching its disk file.  Quill OS applies it
    itself and shows a box asking for a restart.  -> (ok, message)"""
    try:
        mb = int(mb)
    except (TypeError, ValueError):
        return False, "type a whole number of megabytes"
    if mb < 1 or mb > MAX_LIMIT_MB:
        return False, "the size must be between 1 and %d MB" % MAX_LIMIT_MB
    try:
        tmp = path + ".resize.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(str(mb))
        os.replace(tmp, path + ".resize")
    except OSError as e:
        return False, "cannot write the request: %s" % e
    return True, ""


# ===================================================================================================== deleting the OS folder
def check_deletable(path):
    """None when it is safe to delete this as 'the Quill OS folder', otherwise the reason."""
    if not path or not os.path.isdir(path):
        return "The Quill OS folder was not found."
    p = os.path.abspath(path)
    if os.path.dirname(p) == p:
        return "That is a whole drive."
    if not is_os_dir(p):
        return "That folder does not look like Quill OS (it has no quillos.py and osimage folder), so it will not be deleted."
    me = os.path.normcase(tool_dir())
    if (me + os.sep).startswith(os.path.normcase(p) + os.sep):
        return "Quill Setup is running from inside this folder - move Quill Setup out of it first."
    home = os.path.normcase(os.path.expanduser("~"))
    if os.path.normcase(p) == home:
        return "That is your user folder."
    return None


def delete_os_folder(path):
    """Recycle Bin first (so it can be undone).  -> (ok, message)"""
    why = check_deletable(path)
    if why:
        return False, why
    ok, msg = shell_op("delete", [path], flags=FOF_ALLOWUNDO)
    if os.path.isdir(path):
        return False, msg or "some files could not be removed (is Quill OS still running?)"
    return True, ""


# ===================================================================================================== the window
def run_gui():
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk

    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    def fill_crumbs(frame, path, command):
        """The clickable address bar:  C:\\ > Users > me > Documents  (each part is a button)."""
        for w in frame.winfo_children():
            w.destroy()
        for i, (label, full) in enumerate(crumb_parts(path)):
            if i:
                ttk.Label(frame, text=">").pack(side="left")
            ttk.Button(frame, text=label, style="Toolbutton", command=lambda p=full: command(p)).pack(side="left")

    class NavTree:
        """The folder tree on the left (like Explorer's navigation pane): Quick access, then every drive with folders that
        open one level at a time.  Clicking a folder calls command(path)."""
        def __init__(self, parent, command, extras=()):
            self.command = command
            self.extras = list(extras)
            self.current = ""
            self.quiet = False
            self.frame = ttk.Frame(parent)
            self.tv = ttk.Treeview(self.frame, show="tree", selectmode="browse")
            self.tv.column("#0", width=200, stretch=True)
            sb = ttk.Scrollbar(self.frame, orient="vertical", command=self.tv.yview)
            self.tv.configure(yscrollcommand=sb.set)
            self.tv.pack(side="left", fill="both", expand=True)
            sb.pack(side="left", fill="y")
            self.tv.bind("<<TreeviewOpen>>", self.on_open)
            self.tv.bind("<<TreeviewSelect>>", self.on_select)
            self.build()

        def build(self):
            tv = self.tv
            tv.delete(*tv.get_children())
            tv.insert("", "end", iid="Q", text="Quick access", open=True)
            for name, p in quick_places() + self.extras:
                if p and os.path.isdir(p) and not tv.exists("Q|" + p):
                    tv.insert("Q", "end", iid="Q|" + p, text=name)
            tv.insert("", "end", iid="D", text="This PC" if IS_WIN else "Computer", open=True)
            for root, text in list_drives():
                self.add_folder("D", root, text)

        def add_folder(self, parent, path, text):
            iid = "P|" + path
            if self.tv.exists(iid):
                return iid
            self.tv.insert(parent, "end", iid=iid, text=text)
            self.tv.insert(iid, "end", iid=iid + "|more", text="")          # makes the little arrow appear
            return iid

        def load(self, iid):
            """Fill a folder node with its sub-folders (once)."""
            kids = self.tv.get_children(iid)
            if len(kids) == 1 and kids[0].endswith("|more"):
                self.tv.delete(kids[0])
                path = iid[2:]
                for name in subfolders(path):
                    self.add_folder(iid, os.path.join(path, name), name)

        def on_open(self, _e=None):
            iid = self.tv.focus()
            if iid.startswith("P|"):
                self.load(iid)

        def on_select(self, _e=None):
            sel = self.tv.selection()
            if self.quiet or not sel or "|" not in sel[0] or sel[0].endswith("|more"):
                return
            path = sel[0].split("|", 1)[1]
            if os.path.normcase(path) != os.path.normcase(self.current):
                self.current = path
                self.command(path)

        def reveal(self, path):
            """Open the tree down to `path` and highlight it (without calling command)."""
            path = os.path.abspath(path)
            self.current = path
            tv = self.tv
            roots = [r for r, _ in list_drives() if os.path.normcase(path).startswith(os.path.normcase(r))]
            if not roots:
                return
            root = max(roots, key=len)
            iid = "P|" + root
            if not tv.exists(iid):
                self.build()
                if not tv.exists(iid):
                    return
            rel = os.path.relpath(path, root)
            parts = [] if rel == "." else [p for p in rel.split(os.sep) if p]
            cur = root
            for part in parts:
                self.load(iid)
                tv.item(iid, open=True)
                nxt = None
                for kid in tv.get_children(iid):
                    if tv.item(kid, "text").lower() == part.lower():
                        nxt = kid
                        break
                if nxt is None:
                    break
                iid = nxt
                cur = os.path.join(cur, part)
            self.quiet = True
            try:
                tv.selection_set(iid)
                tv.see(iid)
            finally:
                self.quiet = False

    class Picker:
        """An Explorer-style 'choose a folder' window: back / forward / up, a clickable address bar, a folder tree on the left,
        the folders (and, dimmed, the files) of the open folder on the right, New folder, and an address box you can type in.
        run() returns (folder, delete_zip) or None."""
        def __init__(self, app, title, intro, start, zips=None, show_delete=False, ok_text="Select this folder"):
            self.app = app
            self.zips = zips or []
            self.result = None
            self.cwd = ""
            self.hist = []
            self.hpos = -1
            root = app.root
            win = self.win = tk.Toplevel(root)
            win.title(title)
            win.transient(root)
            try:
                scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
                win.geometry("%dx%d+%d+%d" % (int(780 * scale), int(520 * scale), root.winfo_rootx() + 30, root.winfo_rooty() + 30))
            except Exception:
                win.geometry("780x520")
            win.minsize(560, 380)
            ttk.Label(win, text=intro, wraplength=700, justify="left").pack(anchor="w", padx=8, pady=(8, 2))
            nav = ttk.Frame(win)
            nav.pack(fill="x", padx=6, pady=2)
            ttk.Button(nav, text="Back", width=6, command=self.back).pack(side="left")
            ttk.Button(nav, text="Forward", width=8, command=self.forward).pack(side="left", padx=2)
            ttk.Button(nav, text="Up", width=5, command=self.up).pack(side="left")
            self.crumbs = ttk.Frame(nav)
            self.crumbs.pack(side="left", fill="x", expand=True, padx=8)
            ttk.Button(nav, text="New folder", command=self.new_folder).pack(side="right")
            paned = ttk.PanedWindow(win, orient="horizontal")
            paned.pack(fill="both", expand=True, padx=6, pady=4)
            self.nav = NavTree(paned, self.go, app.nav_extras())
            paned.add(self.nav.frame, weight=1)
            right = ttk.Frame(paned)
            paned.add(right, weight=3)
            self.lst = ttk.Treeview(right, columns=("date",), selectmode="browse")
            self.lst.heading("#0", text="Name")
            self.lst.heading("date", text="Modified")
            self.lst.column("#0", width=300, stretch=True)
            self.lst.column("date", width=130, stretch=False)
            self.lst.tag_configure("file", foreground="#888888")
            sb = ttk.Scrollbar(right, orient="vertical", command=self.lst.yview)
            self.lst.configure(yscrollcommand=sb.set)
            self.lst.pack(side="left", fill="both", expand=True)
            sb.pack(side="left", fill="y")
            self.lst.bind("<<TreeviewSelect>>", self.on_pick)
            self.lst.bind("<Double-1>", self.on_double)
            self.lst.bind("<Return>", self.on_double)
            self.lst.bind("<BackSpace>", lambda e: self.up())
            foot = ttk.Frame(win)
            foot.pack(fill="x", padx=8, pady=2)
            ttk.Label(foot, text="Folder:").pack(side="left")
            self.choice = tk.StringVar()
            self.entry = ttk.Entry(foot, textvariable=self.choice)
            self.entry.pack(side="left", fill="x", expand=True, padx=6)
            self.entry.bind("<Return>", lambda e: self.go(self.choice.get().strip().strip('"')))
            self.info = tk.StringVar()
            ttk.Label(win, textvariable=self.info, foreground="#444444", wraplength=700, justify="left").pack(anchor="w", padx=8)
            self.delete_var = tk.BooleanVar(value=True)
            if show_delete:
                ttk.Checkbutton(win, text="Move the .zip file to the Recycle Bin after it has been extracted",
                                variable=self.delete_var).pack(anchor="w", padx=8, pady=2)
            btns = ttk.Frame(win)
            btns.pack(fill="x", padx=8, pady=8)
            ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right", padx=4)
            ttk.Button(btns, text=ok_text, command=self.ok).pack(side="right")
            win.bind("<Escape>", lambda e: win.destroy())
            win.bind("<Alt-Left>", lambda e: self.back())
            win.bind("<Alt-Right>", lambda e: self.forward())
            win.bind("<Alt-Up>", lambda e: self.up())
            win.bind("<Control-l>", lambda e: (self.entry.focus_set(), self.entry.select_range(0, "end")))
            self.go(start if os.path.isdir(start) else os.path.expanduser("~"))
            self.lst.focus_set()

        def go(self, path, hist=True):
            path = os.path.abspath(os.path.expandvars(os.path.expanduser(path or "")))
            if not os.path.isdir(path):
                self.info.set("There is no folder called %s" % path)
                return
            try:
                rows = list_dir(path)
            except OSError as e:
                self.info.set("Cannot open %s (%s)" % (path, e.strerror or e))
                return
            self.cwd = path
            self.choice.set(path)
            self.lst.delete(*self.lst.get_children())
            for name, isd, size, mtime in rows:
                when = time.strftime("%d/%m/%Y %H:%M", time.localtime(mtime)) if mtime else ""
                self.lst.insert("", "end", iid=os.path.join(path, name), text=(name + "\\") if isd else name, values=(when,),
                                tags=() if isd else ("file",))
            if hist:
                self.hist = self.hist[:self.hpos + 1]
                if not self.hist or self.hist[-1] != path:
                    self.hist.append(path)
                self.hpos = len(self.hist) - 1
            fill_crumbs(self.crumbs, path, self.go)
            self.nav.reveal(path)
            self.describe()

        def describe(self):
            if not self.zips:
                self.info.set("Folder: " + self.choice.get())
                return
            dest = self.choice.get()
            lines = ["%s  ->  %s" % (os.path.basename(z), os.path.join(dest, zip_result_name(z))) for z in self.zips[:3]]
            if len(self.zips) > 3:
                lines.append("(+ %d more)" % (len(self.zips) - 3))
            self.info.set("Will create:   " + "\n                      ".join(lines))

        def back(self):
            if self.hpos > 0:
                self.hpos -= 1
                self.go(self.hist[self.hpos], hist=False)

        def forward(self):
            if self.hpos < len(self.hist) - 1:
                self.hpos += 1
                self.go(self.hist[self.hpos], hist=False)

        def up(self):
            parent = os.path.dirname(self.cwd)
            if parent and parent != self.cwd:
                self.go(parent)

        def on_pick(self, _e=None):
            sel = self.lst.selection()
            if len(sel) == 1 and os.path.isdir(sel[0]):
                self.choice.set(sel[0])                    # one click on a folder chooses it (double-click opens it)
            else:
                self.choice.set(self.cwd)
            self.describe()

        def on_double(self, _e=None):
            sel = self.lst.selection()
            if len(sel) == 1 and os.path.isdir(sel[0]):
                self.go(sel[0])

        def new_folder(self):
            name = simpledialog.askstring("New folder", "Name of the new folder (inside %s):" % self.cwd, parent=self.win)
            if not name or not name.strip():
                return
            new = os.path.join(self.cwd, name.strip())
            try:
                os.makedirs(new, exist_ok=False)
            except OSError as e:
                self.info.set("Could not make the folder: %s" % (e.strerror or e))
                return
            self.go(new)

        def ok(self):
            dest = os.path.abspath(os.path.expandvars(self.choice.get().strip().strip('"')))
            if not os.path.isdir(dest):
                self.info.set("There is no folder called %s - press New folder to make it." % dest)
                return
            self.result = (dest, bool(self.delete_var.get()))
            self.win.destroy()

        def run(self):
            self.win.grab_set()
            self.app.root.wait_window(self.win)
            return self.result

    class App:
        def __init__(self, root):
            self.root = root
            self.cfg = load_cfg()
            self.cwd = ""
            self.clip = None                       # ("copy" | "cut", [paths])
            self.busy = False
            self.drives = []
            self.hist = []
            self.hpos = -1
            self.os_dir = self.cfg.get("os_dir", "")
            if not is_os_dir(self.os_dir):
                self.os_dir = find_dir(is_os_dir)
            self.status = tk.StringVar(value="Ready.")
            self.osdir_text = tk.StringVar()
            self.build_ui()
            start = self.cfg.get("last_dir", "")
            if not os.path.isdir(start):
                start = os.path.dirname(self.os_dir) if self.os_dir else os.path.expanduser("~")
            self.refresh_drives()
            self.go(start)
            self.show_osdir()

        # ---------------------------------------------------------------- layout
        def build_ui(self):
            r = self.root
            r.title(APP)
            r.geometry("700x520")               # replaced below by a size that fits the buttons at any screen scaling
            try:
                ico = os.path.join(getattr(sys, "_MEIPASS", tool_dir()), "assets", "quillos.ico")
                if IS_WIN and os.path.isfile(ico):
                    r.iconbitmap(ico)
            except Exception:
                pass
            style = ttk.Style()
            for theme in ("vista", "clam"):
                if theme in style.theme_names():
                    style.theme_use(theme)
                    break
            bold = ("Segoe UI" if IS_WIN else "TkDefaultFont", 9, "bold")
            try:
                style.configure("Primary.TButton", font=bold)
                style.configure("Danger.TButton", font=bold, foreground="#b00000")            # bold red: it deletes things
                style.map("Danger.TButton", foreground=[("disabled", "#b08080"), ("active", "#d00000")])
            except Exception:
                style.configure("Danger.TButton", foreground="#b00000")
            pad = {"padx": 8, "pady": 3}

            # ---- row 1: where you are
            top = ttk.Frame(r)
            top.pack(fill="x", padx=8, pady=(8, 3))
            ttk.Button(top, text="< Back", width=7, command=self.back).pack(side="left")
            ttk.Button(top, text="Forward >", width=9, command=self.forward).pack(side="left", padx=(3, 0))
            ttk.Button(top, text="Up", width=5, command=self.up).pack(side="left", padx=(3, 0))
            self.path_var = tk.StringVar()
            self.path_entry = ttk.Entry(top, textvariable=self.path_var)
            self.path_entry.pack(side="left", fill="x", expand=True, padx=8)
            self.path_entry.bind("<Return>", lambda e: self.go(self.path_var.get().strip().strip('"')))
            ttk.Button(top, text="Open in Explorer", command=self.explorer).pack(side="left")

            self.crumb_bar = ttk.Frame(r)                       # clickable address bar: C:\\ > Users > me > Documents
            self.crumb_bar.pack(fill="x", padx=8)

            # ---- the folder tree and the file list
            paned = ttk.PanedWindow(r, orient="horizontal")
            paned.pack(fill="both", expand=True, **pad)
            self.nav = NavTree(paned, self.go, self.nav_extras())
            paned.add(self.nav.frame, weight=1)
            mid = ttk.Frame(paned)
            paned.add(mid, weight=4)
            self.tree = ttk.Treeview(mid, columns=("size", "date"), selectmode="extended", height=8)
            self.tree.heading("#0", text="Name")
            self.tree.heading("size", text="Size")
            self.tree.heading("date", text="Modified")
            self.tree.column("#0", width=330, stretch=True)
            self.tree.column("size", width=80, anchor="e", stretch=False)
            self.tree.column("date", width=130, stretch=False)
            sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
            self.tree.configure(yscrollcommand=sb.set)
            self.tree.pack(side="left", fill="both", expand=True)
            sb.pack(side="left", fill="y")
            self.tree.bind("<Double-1>", self.on_double)
            self.tree.bind("<Return>", self.on_double)
            self.tree.bind("<BackSpace>", lambda e: self.up())
            self.tree.bind("<Control-a>", self.select_all)
            self.tree.bind("<Control-c>", lambda e: self.do_copy())
            self.tree.bind("<Control-x>", lambda e: self.do_cut())
            self.tree.bind("<Control-v>", lambda e: self.do_paste())
            self.tree.bind("<F5>", lambda e: self.go(self.cwd))
            self.tree.bind("<Button-3>", self.context_menu)
            r.bind("<Control-l>", lambda e: (self.path_entry.focus_set(), self.path_entry.select_range(0, "end")))

            # ---- one slim row of file buttons (the rest are under More, and in the right-click menu)
            bar = ttk.Frame(r)
            bar.pack(fill="x", padx=8, pady=(0, 3))
            for label, cmd in (("Copy", self.do_copy), ("Cut", self.do_cut), ("Paste", self.do_paste)):
                ttk.Button(bar, text=label, width=7, command=cmd).pack(side="left", padx=(0, 3))
            ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
            for label, cmd in (("Move to", self.move_to), ("Extract to", self.extract)):
                ttk.Button(bar, text=label, command=cmd).pack(side="left", padx=(0, 3))
            more = ttk.Menubutton(bar, text="More")
            more_menu = tk.Menu(more, tearoff=0)
            more_menu.add_command(label="Copy folder path", command=self.copy_folder_path)
            more_menu.add_command(label="Copy item path", command=self.copy_item_path)
            more_menu.add_separator()
            more_menu.add_command(label="Show in Explorer", command=lambda: self.explorer(True))
            more["menu"] = more_menu
            more.pack(side="left", padx=(3, 0))
            ttk.Label(bar, text="Ctrl / Shift click selects several", foreground="#666666").pack(side="right")

            # ---- Quill OS: its folder, then what you can do with it, then (set apart) the dangerous one
            q = ttk.LabelFrame(r, text="Quill OS")
            q.pack(fill="x", **pad)
            info = ttk.Frame(q)
            info.pack(fill="x", padx=8, pady=(5, 3))
            ttk.Label(info, text="Folder:").pack(side="left", anchor="n")
            folder_lbl = ttk.Label(info, textvariable=self.osdir_text, foreground="#444444", justify="left")
            folder_lbl.pack(side="left", fill="x", expand=True, padx=(5, 8))
            self.autowrap(folder_lbl)
            ttk.Button(info, text="Use this folder", command=self.set_os_folder).pack(side="right", anchor="n")
            acts = ttk.Frame(q)
            acts.pack(fill="x", padx=8, pady=(2, 6))
            for col, (label, cmd, st) in enumerate((("Boot Quill OS", self.boot_os, "Primary.TButton"),
                                                    ("Build Quill OS", self.build_os, "TButton"),
                                                    ("Disk size", self.disk_dialog, "TButton"),
                                                    ("System folder", self.open_system_folder, "TButton"))):
                acts.columnconfigure(col, weight=1, uniform="osbtn")
                ttk.Button(acts, text=label, style=st, command=cmd).grid(row=0, column=col, sticky="ew",
                                                                          padx=(0 if col == 0 else 4, 0))
            ttk.Separator(q, orient="horizontal").pack(fill="x", padx=8, pady=(0, 6))
            danger = ttk.Frame(q)
            danger.pack(fill="x", padx=8, pady=(0, 8))
            note = ttk.Label(danger, text="Removes the program folder only. Your Quill OS accounts and files are kept.",
                             foreground="#666666", justify="left")
            note.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self.autowrap(note)
            ttk.Button(danger, text="Delete Quill OS folder", style="Danger.TButton",
                       command=self.delete_os).pack(side="right")

            status_lbl = ttk.Label(r, textvariable=self.status, anchor="w", relief="sunken", justify="left")
            status_lbl.pack(fill="x", side="bottom")
            self.autowrap(status_lbl, 8)

            # default size: big enough for every button, scaled for high-DPI screens (the old fixed 600x430 was too small)
            try:
                r.update_idletasks()
                scale = max(1.0, r.winfo_fpixels("1i") / 96.0)
                w = max(int(720 * scale), r.winfo_reqwidth() + 24)
                h = max(int(540 * scale), r.winfo_reqheight() + 24)
                w, h = min(w, r.winfo_screenwidth() - 40), min(h, r.winfo_screenheight() - 80)
                r.geometry("%dx%d" % (w, h))
                r.minsize(min(w, r.winfo_reqwidth() + 8), min(h, r.winfo_reqheight() + 8))
            except Exception:
                r.geometry("760x560")

            self.menu = tk.Menu(r, tearoff=0)
            for label, cmd in (("Copy", self.do_copy), ("Cut", self.do_cut), ("Paste", self.do_paste),
                               (None, None), ("Move to", self.move_to), ("Extract to", self.extract),
                               (None, None), ("Copy item path", self.copy_item_path),
                               ("Copy folder path", self.copy_folder_path),
                               (None, None), ("Show in Explorer", lambda: self.explorer(True))):
                if label is None:
                    self.menu.add_separator()
                else:
                    self.menu.add_command(label=label, command=cmd)

        # ---------------------------------------------------------------- helpers
        def autowrap(self, label, pad=4):
            """Long text wraps onto the next line to fit the window (it used to be cut off)."""
            label.bind("<Configure>", lambda e, lb=label: lb.configure(wraplength=max(80, e.width - pad)))

        def say(self, text):
            self.status.set(text)

        def nav_extras(self):
            extras = []
            if self.os_dir and os.path.isdir(self.os_dir):
                extras.append(("Quill OS", self.os_dir))
            return extras

        def show_osdir(self):
            self.osdir_text.set(self.os_dir if self.os_dir else "(not set - open the folder above and press 'Use this folder')")

        def run_bg(self, label, work, done=None):
            """Run `work()` -> (ok, message) in a thread so the window stays alive; then refresh."""
            if self.busy:
                self.say("Please wait - still busy.")
                return
            self.busy = True
            self.say(label)
            self.root.config(cursor="watch")
            box = {}

            def target():
                try:
                    box["r"] = work()
                except Exception as e:                       # never leave the window stuck
                    box["r"] = (False, str(e))

            t = threading.Thread(target=target, daemon=True)
            t.start()

            def poll():
                if t.is_alive():
                    self.root.after(120, poll)
                    return
                self.busy = False
                self.root.config(cursor="")
                ok, msg = box.get("r", (False, "failed"))[:2]
                self.say((label + " - done." if ok and not msg else msg) if (ok or msg) else label + " - failed.")
                if done:
                    done(box["r"])
                self.go(self.cwd, keep_status=True)
            self.root.after(120, poll)

        def selected(self):
            return list(self.tree.selection())

        def error(self, text):
            self.say(text)
            messagebox.showwarning(APP, text)

        # ---------------------------------------------------------------- navigating
        def refresh_drives(self):
            self.drives = list_drives()

        def go(self, path, keep_status=False, hist=True):
            if not path:
                return
            path = os.path.abspath(os.path.expandvars(path))
            try:
                rows = list_dir(path)
            except OSError as e:
                self.say("Cannot open %s (%s)" % (path, e.strerror or e))
                self.path_var.set(self.cwd)
                return
            self.cwd = path
            self.path_var.set(path)
            if hist:
                self.hist = self.hist[:self.hpos + 1]
                if not self.hist or self.hist[-1] != path:
                    self.hist.append(path)
                self.hpos = len(self.hist) - 1
            fill_crumbs(self.crumb_bar, path, self.go)
            self.nav.reveal(path)
            self.tree.delete(*self.tree.get_children())
            for name, isd, size, mtime in rows:
                full = os.path.join(path, name)
                when = time.strftime("%d/%m/%Y %H:%M", time.localtime(mtime)) if mtime else ""
                self.tree.insert("", "end", iid=full, text=(name + "\\") if isd else name,
                                 values=("folder" if isd else human(size), when))
            self.refresh_drives()
            self.cfg["last_dir"] = path
            save_cfg(self.cfg)
            if not self.busy and not keep_status:
                self.say("%d items in %s" % (len(rows), path))

        def up(self):
            parent = os.path.dirname(self.cwd)
            if parent and parent != self.cwd:
                self.go(parent)

        def back(self):
            if self.hpos > 0:
                self.hpos -= 1
                self.go(self.hist[self.hpos], hist=False)

        def forward(self):
            if self.hpos < len(self.hist) - 1:
                self.hpos += 1
                self.go(self.hist[self.hpos], hist=False)

        def on_double(self, _e=None):
            sel = self.selected()
            if len(sel) != 1:
                return
            p = sel[0]
            if os.path.isdir(p):
                self.go(p)
            elif p.lower().endswith(".zip"):
                self.extract()
            else:
                self.say(p)

        def select_all(self, _e=None):
            self.tree.selection_set(self.tree.get_children())
            return "break"

        def context_menu(self, e):
            row = self.tree.identify_row(e.y)
            if row and row not in self.tree.selection():
                self.tree.selection_set(row)
            self.menu.tk_popup(e.x_root, e.y_root)

        def explorer(self, select=False):
            sel = self.selected()
            if select and sel:
                ok, why = open_in_explorer(sel[0], True)
            else:
                ok, why = open_in_explorer(self.cwd)
            if not ok:
                self.error("Could not open Explorer: " + why)

        # ---------------------------------------------------------------- copy / cut / paste / move / extract
        def do_copy(self):
            sel = self.selected()
            if not sel:
                self.say("Select something to copy first.")
                return
            self.clip = ("copy", sel)
            self.say("Copied %d item(s) - open the destination folder and press Paste." % len(sel))

        def do_cut(self):
            sel = self.selected()
            if not sel:
                self.say("Select something to cut first.")
                return
            self.clip = ("cut", sel)
            self.say("Cut %d item(s) - open the destination folder and press Paste." % len(sel))

        def do_paste(self):
            if not self.clip:
                self.say("Nothing to paste - Copy or Cut something first.")
                return
            mode, paths = self.clip
            missing = [p for p in paths if not os.path.exists(p)]
            if missing:
                self.error("Some copied items no longer exist: " + os.path.basename(missing[0]))
                self.clip = None
                return
            dest = self.cwd
            label = ("Moving" if mode == "cut" else "Copying") + " %d item(s)" % len(paths)

            def work():
                return paste_items(mode, paths, dest)

            def done(r):
                if mode == "cut" and r[0]:
                    self.clip = None
            self.run_bg(label, work, done)

        def move_to(self):
            sel = self.selected()
            if not sel:
                self.say("Select the files / folders to move first.")
                return
            pick = Picker(self, "Move to", "Move %d item(s) to which folder?" % len(sel), self.cwd,
                          ok_text="Move here").run()
            if not pick:
                return
            dest = os.path.normpath(pick[0])
            self.run_bg("Moving %d item(s)" % len(sel), lambda: paste_items("cut", sel, dest))

        def extract(self):
            zips = [p for p in self.selected() if p.lower().endswith(".zip") and os.path.isfile(p)]
            if not zips:
                self.say("Select one or more .zip files to extract.")
                return
            start = self.cfg.get("extract_dir", "")
            if not os.path.isdir(start):
                start = os.path.dirname(zips[0])
            what = os.path.basename(zips[0]) if len(zips) == 1 else "%d zip files" % len(zips)
            pick = Picker(self, "Extract to", "Extract %s to which folder?  Pick a folder below (or type its path) and press "
                          "Extract here." % what, start, zips=zips, show_delete=True, ok_text="Extract here").run()
            if not pick:
                return
            dest, delete = pick
            self.cfg["extract_dir"] = dest
            save_cfg(self.cfg)

            def work():
                last = (True, "")
                for z in zips:
                    ok, why, out = extract_and_delete(z, dest, delete)
                    if not ok:
                        return False, "%s: %s" % (os.path.basename(z), why)
                    last = (True, "Extracted %s -> %s  (%s)" % (os.path.basename(z), out, why))
                return last

            def done(r):
                if r[0]:
                    self.go(dest)                          # show the result
            self.run_bg("Extracting", work, done)

        # ---------------------------------------------------------------- paths
        def put_clipboard(self, text, what):
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
            self.say("Copied %s to the clipboard: %s" % (what, text.replace("\n", "  |  ")[:150]))

        def copy_folder_path(self):
            self.put_clipboard(self.cwd, "the folder path")

        def copy_item_path(self):
            sel = [os.path.normpath(p) for p in self.selected()]
            if not sel:
                self.say("Select a file or folder first (or use 'Copy folder path').")
                return
            self.put_clipboard("\n".join(sel), "%d path(s)" % len(sel) if len(sel) > 1 else "the path")

        # ---------------------------------------------------------------- Quill
        def need_os(self):
            if self.os_dir and os.path.isdir(self.os_dir):
                return True
            if self.os_dir:
                self.error("The Quill OS folder does not exist:\n%s\n\nUnzip Quill OS there, or open another folder and press "
                           "'Use this folder'." % self.os_dir)
                return False
            self.error("The Quill OS folder is not set. Open it in the list above and press 'Use this folder'.")
            return False

        def set_os_folder(self):
            sel = self.selected()
            target = sel[0] if len(sel) == 1 and os.path.isdir(sel[0]) else self.cwd
            if not is_os_dir(target):
                if not messagebox.askyesno(APP, "This folder does not look like Quill OS (no quillos.py / osimage).\n\n%s\n\n"
                                           "Use it anyway? (Delete will still refuse it.)" % target, parent=self.root):
                    return
            self.os_dir = target
            self.cfg["os_dir"] = target
            save_cfg(self.cfg)
            self.show_osdir()
            self.say("Quill OS folder set.")

        def boot_os(self):
            path = fixed_boot_exe()
            if not os.path.isfile(path):
                self.error("QuillOS.exe was not found at:\n\n%s\n\nBuild it first (Build Quill OS)." % path)
                return
            ok, why = start_file(path, os.path.dirname(path))
            self.say("Starting Quill OS from %s - a window asks where to boot (Terminal or Kernel)." % path if ok
                     else "Could not start Quill OS: " + why)

        def run_bat(self, name, what):
            if name == "build.bat":
                bat = os.path.expandvars(BUILD_BAT_TEMPLATE)                                    # always this exact file
            else:
                if not self.need_os():
                    return
                bat = os.path.join(self.os_dir, name)
            if not os.path.isfile(bat):
                self.error("%s was not found at:\n\n%s" % (name, bat))
                return
            ok, why = start_file(bat, os.path.dirname(bat), admin=True)          # as Administrator (Windows asks first)
            self.say(("Opened %s as Administrator in its own window - %s" % (name, what)) if ok
                     else "Could not run %s: %s" % (name, why))

        def build_os(self):
            self.run_bat("build.bat", "wait for it to finish; QuillOS.exe appears in the dist folder")

        def confirm_system_folder(self, folder):
            """The warning window for the core system folder.  Returns True only when the person ticks the box and presses Open."""
            win = tk.Toplevel(self.root)
            win.title("Open the Quill OS system folder")
            win.transient(self.root)
            win.resizable(False, False)
            result = {"ok": False}
            body = ttk.Frame(win, padding=12)
            body.pack(fill="both", expand=True)
            wrap = 520
            head_font = ("Segoe UI" if IS_WIN else "TkDefaultFont", 11, "bold")
            ttk.Label(body, text="WARNING - this is the core of Quill OS", font=head_font, foreground="#b00000").pack(anchor="w")
            ttk.Label(body, text="You are about to open this folder in Windows Explorer:", wraplength=wrap,
                      justify="left").pack(anchor="w", pady=(8, 2))
            path_var = tk.StringVar(value=folder)
            box = ttk.Entry(body, textvariable=path_var, state="readonly")
            box.pack(fill="x")
            ttk.Label(body, text="It holds the system files that make Quill OS run: the boot program (boot.q) and every built-in app.",
                      wraplength=wrap, justify="left").pack(anchor="w", pady=(8, 6))
            points = (
                ("You are responsible for any damage.", "If you edit, rename, move or delete files in this folder, Quill OS can stop "
                 "starting, crash or behave unpredictably. Any damage that follows is your responsibility, so make a copy of the "
                 "folder first."),
                ("Do NOT install or save any files here.", "Anything placed in this folder is treated as part of the system and "
                 "could be malware. Never add files from a source you do not fully trust."),
                ("Close Quill OS first.", "Changes are read the next time it starts. A built QuillOS.exe only picks them up after "
                 "Build Quill OS."))
            for head, text in points:
                row = ttk.Frame(body)
                row.pack(fill="x", pady=2)
                ttk.Label(row, text="\u2022", width=2).pack(side="left", anchor="n")
                ttk.Label(row, text=head + " " + text, wraplength=wrap - 20, justify="left").pack(side="left", fill="x", expand=True)
            agree = tk.BooleanVar(value=False)
            btns = ttk.Frame(body)
            open_btn = ttk.Button(btns, text="Open folder", state="disabled", command=lambda: (result.update(ok=True), win.destroy()))
            ttk.Checkbutton(body, text="I understand the risks and accept responsibility for any changes I make",
                            variable=agree, command=lambda: open_btn.configure(state="normal" if agree.get() else "disabled")
                            ).pack(anchor="w", pady=(10, 6))
            btns.pack(fill="x")
            cancel = ttk.Button(btns, text="Cancel", command=win.destroy)
            cancel.pack(side="right")
            open_btn.pack(side="right", padx=(0, 6))
            win.bind("<Escape>", lambda e: win.destroy())
            win.protocol("WM_DELETE_WINDOW", win.destroy)
            try:
                win.update_idletasks()
                win.geometry("+%d+%d" % (self.root.winfo_rootx() + 60, self.root.winfo_rooty() + 60))
            except Exception:
                pass
            cancel.focus_set()
            win.grab_set()
            self.root.wait_window(win)
            return result["ok"]

        def open_system_folder(self):
            if not self.need_os():
                return
            folder = os.path.normpath(os.path.join(self.os_dir, "osimage", "system"))
            if not os.path.isdir(folder):
                self.error("The system folder was not found:\n\n%s\n\nIt should be inside the Quill OS folder. "
                           "Unzip Quill OS again if it is missing." % folder)
                return
            if not self.confirm_system_folder(folder):
                self.say("Cancelled - the system folder was not opened.")
                return
            ok, why = open_in_explorer(folder)
            self.say("Opened the system folder in Explorer: %s" % folder if ok else "Could not open it: " + why)

        def delete_os(self):
            if not self.need_os():
                return
            why = check_deletable(self.os_dir)
            if why:
                self.error(why)
                return
            if quill_os_running():
                self.error("QuillOS.exe is running - close Quill OS first.")
                return
            msg = ("Delete the Quill OS folder?\n\n%s\n\nIt goes to the Recycle Bin, so you can undo it.\n"
                   "Your Quill OS accounts and files are kept (they live in %s).\n\n"
                   "Afterwards unzip the new Quill OS zip in its place." % (self.os_dir, os.path.dirname(disk_path())))
            if not messagebox.askyesno(APP, msg, icon="warning", default="no", parent=self.root):
                return
            target = self.os_dir
            parent = os.path.dirname(target)

            def work():
                ok, why2 = delete_os_folder(target)
                if not ok:
                    return False, why2
                return True, "Deleted %s" % target

            def done(r):
                if r[0]:
                    self.go(parent)
                    self.say("Deleted. Unzip the new Quill OS zip here (select it and press Extract to).")
            self.run_bg("Deleting the Quill OS folder", work, done)

        # ---------------------------------------------------------------- disk size
        def disk_dialog(self):
            path = disk_path()
            try:
                info = disk_info(path)
            except FileNotFoundError:
                self.error("Quill OS has not made its disk yet.\nStart Quill OS once, close it, then come back here.\n\n" + path)
                return
            except Exception as e:
                self.error("Cannot read the Quill OS disk:\n%s\n\n%s" % (path, e))
                return
            win = tk.Toplevel(self.root)
            win.title("Quill OS disk size")
            win.transient(self.root)
            win.resizable(False, False)
            win.grab_set()
            f = ttk.Frame(win, padding=12)
            f.pack(fill="both", expand=True)
            ttk.Label(f, text="Disk file:  " + path, wraplength=420).pack(anchor="w")
            cur = ttk.Label(f, text="")
            cur.pack(anchor="w", pady=(6, 2))

            def show():
                i = disk_info(path)
                cur.config(text="Now: %s total, %s used (%d%%)" % (human(i["limit"]), human(i["used"]),
                                                                  100 * i["used"] // max(1, i["limit"])))
                return i
            info = show()
            row = ttk.Frame(f)
            row.pack(anchor="w", pady=6)
            ttk.Label(row, text="New size (MB, 1 - %d):" % MAX_LIMIT_MB).pack(side="left")
            var = tk.StringVar(value=str(max(1, info["limit"] // (1024 * 1024))))
            spin = ttk.Spinbox(row, from_=1, to=MAX_LIMIT_MB, textvariable=var, width=6)
            spin.pack(side="left", padx=6)
            ttk.Label(f, text="If Quill OS is open it will show a box asking you to restart it after the change.",
                      foreground="#444444", wraplength=420).pack(anchor="w")
            msg = ttk.Label(f, text="", wraplength=420)
            msg.pack(anchor="w", pady=(6, 0))

            def apply():
                if quill_os_running():
                    ok, why = request_disk_limit_running(path, var.get())
                    if ok:
                        msg.config(text="Sent to the running Quill OS - it will show a box asking you to restart it.", foreground="#006000")
                        self.say("Quill OS disk size change sent (%s MB). Restart Quill OS to finish." % var.get())
                    else:
                        msg.config(text=why, foreground="#a00000")
                    return
                ok, why = set_disk_limit(path, var.get())
                if ok:
                    show()
                    msg.config(text="Done - the new size is used the next time Quill OS starts.", foreground="#006000")
                    self.say("Quill OS disk size set to %s MB." % var.get())
                else:
                    msg.config(text=why, foreground="#a00000")
            btns = ttk.Frame(f)
            btns.pack(anchor="e", pady=(10, 0))
            ttk.Button(btns, text="Apply", command=apply).pack(side="left", padx=4)
            ttk.Button(btns, text="Close", command=win.destroy).pack(side="left")
            spin.focus_set()
            win.bind("<Return>", lambda e: apply())
            win.bind("<Escape>", lambda e: win.destroy())

    root = tk.Tk()
    app = App(root)
    root.mainloop()
    return app


if __name__ == "__main__":
    run_gui()
