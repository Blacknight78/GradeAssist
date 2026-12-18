"""Install and remove the app-managed, optional live terrain components."""
from base64 import b64decode, b64encode
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from survey import HOME


DEFAULT_GAME=Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))/"Steam/steamapps/common/Dirt Town"
GAME_SETTING=HOME/"grade-assist-live-game.json"
MARKER="mod_configs/grade-assist-live-install.json"
BRIDGE="mods/ga_live_bridge"
OPTIONS="mod_configs/mod_loader.ini"
PUBLIC_BUILD="c8569b9d05f75550d7adc4ef868e2826fe792bcf194290c20979ca76e01acf35"
ASSETS=Path(__file__).resolve().parent
EXTENDED=re.compile(rb"(?im)^[ \t]*extended luau[ \t]*=[^\r\n]*")


class SetupError(ValueError):
    pass


def atomic_write(path,data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,delete=False) as file:
        temporary=Path(file.name)
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_optional(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def current_game():
    try:
        return Path(json.loads(GAME_SETTING.read_text(encoding="utf-8"))["game"])
    except (OSError,ValueError,TypeError,KeyError):
        return DEFAULT_GAME


def remember_game(game):
    atomic_write(GAME_SETTING,json.dumps({"game":str(game)}).encode())


def plugin_path(game):
    return game/BRIDGE/"grade_assist_live.dll"


def game_running(executable):
    """Check all processes, including Dirt Town while its startup window is absent."""
    psapi=ctypes.WinDLL("psapi",use_last_error=True)
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[
        wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    processes=(wintypes.DWORD*4096)()
    size=wintypes.DWORD()
    if not psapi.EnumProcesses(processes,ctypes.sizeof(processes),ctypes.byref(size)):
        raise SetupError("Could not check whether Dirt Town is open.")
    buffer=ctypes.create_unicode_buffer(32768)
    for pid in processes[:size.value//ctypes.sizeof(wintypes.DWORD)]:
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:
            continue
        try:
            length=wintypes.DWORD(len(buffer))
            if kernel.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(length)):
                if Path(buffer.value)==executable:
                    return True
        finally:
            kernel.CloseHandle(handle)
    return False


def bridge_assets():
    return {f"{BRIDGE}/{name}":(ASSETS/"live_bridge/plugin"/name).read_bytes()
            for name in ("mod.toml","grade_assist_live.dll")}


def bridge_update_available(game):
    try:
        return (game/MARKER).is_file() and any(
            read_optional(game/path)!=new for path,new in bridge_assets().items())
    except OSError:
        return False


def assets():
    with ZipFile(ASSETS/"live_test/DirtTownModLoader_4.0.1.zip") as archive:
        return {"version.dll":archive.read("version.dll"),**bridge_assets()}


def encoded(data):
    return None if data is None else b64encode(data).decode("ascii")


def decoded(value):
    return None if value is None else b64decode(value,validate=True)


def transact(game,changes):
    applied=[]
    try:
        for path,previous,replacement in changes:
            if previous!=replacement:
                atomic_write(game/path,replacement)
                applied.append((path,previous))
    except OSError:
        for path,previous in reversed(applied):
            atomic_write(game/path,previous)
        raise


def configure(game,enable):
    game=game.resolve()
    executable=game/"dirttown.exe"
    if not executable.is_file():
        raise SetupError("Select the folder containing dirttown.exe.")
    if game_running(executable):
        raise SetupError("Close this copy of Dirt Town and try again.")
    marker=read_optional(game/MARKER)
    if not enable:
        if marker is None:
            raise SetupError("This copy has no Grade Assist setup to remove.")
        files=json.loads(marker)
        allowed={"version.dll",f"{BRIDGE}/mod.toml",f"{BRIDGE}/grade_assist_live.dll",OPTIONS}
        if not files.keys()<=allowed:
            raise SetupError("The Live Terrain installation record is invalid.")
        changes=[]
        for path,record in files.items():
            current=read_optional(game/path)
            original=decoded(record["original"])
            if current==original:
                continue
            if current is None or sha256(current).hexdigest()!=record["installed"]:
                if path==OPTIONS and current is not None:
                    # Preserve settings edited after installation.
                    old=EXTENDED.search(original or b"")
                    line=EXTENDED.search(current)
                    if line and line[0]==b"extended luau = true":
                        restored=current[:line.start()]+(old[0] if old else b"")+current[line.end():]
                        changes.append((path,current,restored))
                    continue
                raise SetupError(f"{Path(path).name} changed outside Grade Assist. Review it before disabling.")
            changes.append((path,current,original))
        transact(game,[*changes,(MARKER,marker,None)])
        return

    with executable.open("rb") as file:
        if file_digest(file)!=PUBLIC_BUILD:
            raise SetupError("Live Terrain currently supports public Steam build 27366926.")
    if marker is not None:
        files=json.loads(marker)
        changes=[]
        for path,new in bridge_assets().items():
            current=read_optional(game/path)
            if current==new:
                continue
            record=files.get(path)
            if not record or current is None or sha256(current).hexdigest()!=record["installed"]:
                raise SetupError(f"{Path(path).name} changed outside Grade Assist. Review it before updating.")
            record["installed"]=sha256(new).hexdigest()
            changes.append((path,current,new))
        if changes:
            transact(game,[*changes,(MARKER,marker,json.dumps(files).encode())])
        return
    changes=[]
    for path,new in assets().items():
        current=read_optional(game/path)
        if current is not None and current!=new:
            raise SetupError(f"{Path(path).name} belongs to an existing setup. Grade Assist needs a clean target.")
        changes.append((path,current,new))
    options=read_optional(game/OPTIONS)
    raw=options or b""
    line=EXTENDED.search(raw)
    newline=b"\r\n" if b"\r\n" in raw else b"\n"
    if line:
        new=raw[:line.start()]+b"extended luau = true"+raw[line.end():]
    else:
        new=raw+(newline if raw and not raw.endswith(b"\n") else b"")+b"extended luau = true"+newline
    changes.append((OPTIONS,options,new))
    record={path:{"original":encoded(old),"installed":sha256(replacement).hexdigest()}
            for path,old,replacement in changes if old!=replacement}
    transact(game,[*changes,(MARKER,None,json.dumps(record).encode())])


def file_digest(file):
    digest=sha256()
    while chunk:=file.read(1024*1024):
        digest.update(chunk)
    return digest.hexdigest()


def elevated_setup(game,enable,*,update=False):
    launcher=[sys.executable]
    if not getattr(sys,"frozen",False):
        launcher.append(str(ASSETS/"grade_assist.py"))
    action="update" if update else "enable" if enable else "disable"
    launcher.extend(("--live-setup",action,str(game)))
    shell=ctypes.WinDLL("shell32",use_last_error=True)
    execute=shell.ShellExecuteW
    execute.argtypes=[wintypes.HWND,wintypes.LPCWSTR,wintypes.LPCWSTR,
                      wintypes.LPCWSTR,wintypes.LPCWSTR,ctypes.c_int]
    execute.restype=ctypes.c_void_p
    result=execute(None,"runas",launcher[0],subprocess.list2cmdline(launcher[1:]),None,1)
    if not result or result<=32:
        raise SetupError("Windows did not grant permission to update the game folder.")
