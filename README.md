# Grade Assist for Dirt Town

Grade Assist is a Windows companion for viewing grade stakes, terrain profiles, and compatible vehicle readings. It reads local Dirt Town data. The in-game vehicle is installed separately from the Dirt Town Workshop.

[Download the Windows preview](https://github.com/Blacknight78/GradeAssist/releases/tag/v0.7-preview.1)

## Run the Windows build

Extract the full Windows ZIP to a folder you can keep. Double-click **Grade Assist.exe**. The download includes the Python runtime and Tk. Keep the executable beside the bundled files.

While Dirt Town has focus, press **F6** to reopen a closed panel and tap **Ctrl** to give the panel mouse focus. The launcher keeps a background watcher for those shortcuts until sign-out. Launching the executable again brings back a closed panel. For windowed mode, move the panel by dragging its title bar.

In **Terrain profile**, choose two sticks in the same group. The amber line connects their target heights. The green trace comes from the current save or a debug dump. A compatible crawler reports ground elevation under its blade as it moves.

## Build from source on Windows

Use 64-bit Windows with Python 3.14 and Tcl/Tk to reproduce the preview build. From the source folder:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest -q
.\.venv\Scripts\python.exe -m PyInstaller --onedir --windowed --noupx --name "Grade Assist" grade_assist.py
```

The program is in **dist/Grade Assist**. Distribute the whole folder, including its runtime notices.
