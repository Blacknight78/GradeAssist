"""Launch the standalone Grade Assist companion and its optional game watcher."""
import argparse
import ctypes
from pathlib import Path
import subprocess
import sys

from auto_start import claim, watch
from panel import run_panel
from live_setup import configure
from loader_update import report, update_loader
from zipfile import BadZipFile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--watch",action="store_true",help="Wait for Dirt Town and handle F6")
    mode.add_argument("--game",type=int,metavar="PID",help=argparse.SUPPRESS)
    mode.add_argument("--live-setup",nargs=2,metavar=("ACTION","FOLDER"),help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.live_setup:
        action,folder=args.live_setup
        if action not in ("enable","disable","update"):
            parser.error("Unknown Live Terrain action")
        try:
            if action=="update":
                text=report(update_loader(Path(folder)))
            else:
                configure(Path(folder),action=="enable")
                text=("Start Dirt Town and use the updated crawler dozer." if action=="enable"
                      else "Live Terrain setup disabled.")
        except (OSError,ValueError,TypeError,KeyError,BadZipFile) as error:
            ctypes.windll.user32.MessageBoxW(None,str(error),"Live Terrain",0x10)
            raise SystemExit(1)
        ctypes.windll.user32.MessageBoxW(None,text,"Live Terrain",0x40)
        return
    if args.watch:
        if claim("watcher"):
            watch()
        return
    if args.game is None:
        executable=Path(sys.executable)
        launcher=[str(executable)]
        if not getattr(sys,"frozen",False):
            launcher.append(str(Path(__file__).resolve()))
        subprocess.Popen([*launcher,"--watch"])
    run_panel(args.game)


if __name__=="__main__":
    main()
