"""Update only the loader DLL owned by the Grade Assist installer."""
from hashlib import sha256
from io import BytesIO
import json
import re
import time
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

import live_setup as setup
from survey import HOME


ORIGIN="https://github.com/veilednet/DirtTownModLoader/releases/download"
RELEASES="https://api.github.com/repos/veilednet/DirtTownModLoader/releases?per_page=20"
PREFERENCE=HOME/"grade-assist-loader-auto-update.txt"
STATUS=HOME/"grade-assist-loader-update-status.txt"
CHECK_INTERVAL=6*60*60
MAX_ARCHIVE=8*1024*1024
GAME_ID="25c710534b58"
GAME_SUPPORT=re.compile(
    rf"(?im)^\s*(?:[-*]\s*)?(?:same game builds|supported game builds|supports|works on|public)"
    rf"[^\r\n]*\b{GAME_ID}\b[^\r\n]*$")


def automatic():
    return PREFERENCE.is_file()


def set_automatic(enabled):
    setup.atomic_write(PREFERENCE,b"enabled\n" if enabled else None)


def report(message):
    setup.atomic_write(STATUS,message.encode("utf-8"))
    return message


def status():
    try:
        return STATUS.read_text(encoding="utf-8")
    except OSError:
        return ""


def fetch(url,limit):
    request=Request(url,headers={"User-Agent":"Grade-Assist-Loader-Update"})
    with urlopen(request,timeout=10) as response:
        data=response.read(limit+1)
    if len(data)>limit:
        raise setup.SetupError("The GitHub response exceeds the expected size.")
    return data


def choose_release(releases,installed):
    if not isinstance(releases,list):
        raise setup.SetupError("GitHub did not return a loader release list.")
    candidates=[]
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        match=re.fullmatch(r"v(\d+\.\d+\.\d+)",release.get("tag_name") or "")
        if not match:
            continue
        version=match[1]
        parts=tuple(map(int,version.split(".")))
        body=release.get("body") or ""
        support=GAME_SUPPORT.search(body)
        if (parts<=installed or not support
                or re.search(r"(?i)\b(?:unsupported|no longer|not supported|dropped|removed)\b",support[0])
                or not re.search(r"(?i)\bSDK API v5\b",body)):
            continue
        name=f"DirtTownModLoader_{version}.zip"
        url=f"{ORIGIN}/v{version}/{name}"
        for asset in release.get("assets",[]):
            digest=asset.get("digest") or ""
            if (asset.get("name")==name and asset.get("browser_download_url")==url
                    and re.fullmatch(r"sha256:[0-9a-f]{64}",digest)
                    and 0<asset.get("size",0)<=MAX_ARCHIVE):
                candidates.append((parts,version,url,digest[7:],asset["size"]))
    return max(candidates,default=None)


def loader_binary(version,url,digest,size):
    data=fetch(url,MAX_ARCHIVE)
    if len(data)!=size or sha256(data).hexdigest()!=digest:
        raise setup.SetupError("The loader download failed its checksum.")
    with ZipFile(BytesIO(data)) as archive:
        files=[item for item in archive.infolist() if item.filename=="version.dll"]
        if len(files)!=1 or not 0<files[0].file_size<=MAX_ARCHIVE:
            raise setup.SetupError("The loader archive has an unexpected layout.")
        dll=archive.read(files[0])
    marker=f"DT-MOD-LOADER-VERSION={version};".encode("ascii")
    if not dll.startswith(b"MZ") or marker not in dll:
        raise setup.SetupError("The downloaded DLL does not match the release.")
    return dll


def update_loader(game):
    game=game.resolve()
    executable=game/"dirttown.exe"
    if setup.game_running(executable):
        raise setup.SetupError("Close Dirt Town to update the loader.")
    with executable.open("rb") as file:
        if setup.file_digest(file)!=setup.PUBLIC_BUILD:
            raise setup.SetupError("This Dirt Town build is unsupported.")
    marker=setup.read_optional(game/setup.MARKER)
    files=json.loads(marker) if marker else {}
    record=files.get("version.dll")
    if not record:
        raise setup.SetupError("Enable Live Terrain to use app-managed updates.")
    current=setup.read_optional(game/"version.dll")
    if current is None or sha256(current).hexdigest()!=record["installed"]:
        raise setup.SetupError("The loader changed outside Grade Assist.")
    installed=record.get("version","4.0.1")
    releases=json.loads(fetch(RELEASES,2*1024*1024))
    release=choose_release(releases,tuple(map(int,installed.split("."))))
    if release is None:
        return f"No newer compatible loader found ({installed})."
    _,version,url,digest,size=release
    replacement=loader_binary(version,url,digest,size)
    if (setup.game_running(executable) or setup.read_optional(game/setup.MARKER)!=marker
            or setup.read_optional(game/"version.dll")!=current):
        raise setup.SetupError("The game or loader changed during the check.")
    with executable.open("rb") as file:
        if setup.file_digest(file)!=setup.PUBLIC_BUILD:
            raise setup.SetupError("The Dirt Town build changed during the check.")
    record.update(installed=sha256(replacement).hexdigest(),version=version)
    setup.transact(game,[("version.dll",current,replacement),
                         (setup.MARKER,marker,json.dumps(files).encode())])
    return f"Installed compatible loader {version}."


def background_check():
    try:
        game=setup.current_game()
        if not automatic() or not (game/setup.MARKER).is_file():
            return
        if (STATUS.exists() and not status().startswith("Close Dirt Town")
                and time.time()-STATUS.stat().st_mtime<CHECK_INTERVAL):
            return
        if setup.game_running(game/"dirttown.exe"):
            return
        try:
            report(update_loader(game))
        except PermissionError:
            report("Windows permission needed. Use Check & install.")
        except (OSError,ValueError,TypeError,KeyError,BadZipFile) as error:
            report(str(error) if isinstance(error,setup.SetupError) else "Loader check unavailable. Try again.")
    except OSError:
        pass
