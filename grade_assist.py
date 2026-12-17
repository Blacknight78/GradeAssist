"""Launch the standalone Grade Assist companion and its optional game watcher."""
import argparse
from pathlib import Path
import subprocess
import sys

from auto_start import claim, watch
from panel import run_panel


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--watch",action="store_true",help="Wait for Dirt Town and handle F6")
    mode.add_argument("--game",type=int,metavar="PID",help=argparse.SUPPRESS)
    args=parser.parse_args()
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
