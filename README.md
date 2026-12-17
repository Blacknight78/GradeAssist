# Grade Assist for Dirt Town

Grade Assist is a Windows companion for viewing grade stakes, terrain profiles, and compatible vehicle readings. It reads local Dirt Town data. The in-game vehicle is installed separately from the Dirt Town Workshop.

[Download the Windows preview](https://github.com/Blacknight78/GradeAssist/releases/tag/v0.7-preview.2)

## Run the Windows build

Extract the full Windows ZIP to a folder you can keep. Double-click **Grade Assist.exe**. The download includes the Python runtime and Tk. Keep the executable beside the bundled files.

While Dirt Town has focus, press **F6** to reopen a closed panel and tap **Ctrl** to give the panel mouse focus. The launcher keeps a background watcher for those shortcuts until sign-out. Launching the executable again brings back a closed panel. For windowed mode, move the panel by dragging its title bar.

In **Terrain profile**, choose two sticks in the same group. The amber line connects their target heights. The green trace comes from the current save or a debug dump. A compatible crawler reports ground elevation under its blade as it moves.

For an area, set a group to **PAD** in Dirt Town and place at least three stakes in perimeter order. Select that group in Grade Assist and open **Pad map**. Red samples show cut, blue samples show fill, and green samples are on grade. Hover to inspect a sample. Blank areas inside the outline have no displayed reading. The map uses the latest local save or debug dump. **Rescan** rereads the local save.

Set all marks to the same height for a level pad. With different marks, the app estimates the target by interpolating between the stakes. The in-game Grade Hold surface may differ. With a compatible vehicle, the live marker shows its sensor position and the cut or fill at that point while it is inside the pad.

Both views show estimated cut and fill in cubic metres and how many square metres of the footprint had terrain readings. In **Terrain profile**, click **Width** and enter the full width in metres. The initial width is 6 m. The road estimate uses a centred strip with the same target height across its width at each point along the grade. The pad estimate uses the enclosed footprint. Volume totals cover the sampled area only, use the saved or dumped terrain, and describe soil in place before it is loosened or compacted.

For live totals, close Dirt Town. In Grade Assist, open the **Text** menu, choose **Live Terrain Setup**, and click **Enable Live Terrain**. Choose the folder containing `dirttown.exe` if Steam is installed in a different location. Windows may prompt for permission to write to the game folder. This preview supports public Steam build **27366926** and includes veilednet's Dirt Town Mod Loader 4.0.1 and Grade Assist Live Bridge 1.1. Setup enables Extended Luau for the game's scripts.

Install or update **Grade Assist Crawler Dozer** through Dirt Town's Steam Workshop. Start a single-player site, sit in that dozer, and open **Terrain profile** for a road or **Pad map** for a pad. The dozer samples the selected area about every three seconds. The app labels the source **Live**, **Save**, or **Dump**. It returns to saved readings when the live stream stops. An open debug dump takes priority.

With the game closed, **Disable Live Terrain** removes the files installed by setup and restores its Extended Luau setting. The separate dozer and the saved-terrain features remain available.

## Build from source on Windows

Use 64-bit Windows with Python 3.14 and Tcl/Tk to reproduce the preview build. For the optional Live Terrain installer, use the tested Dirt Town Mod Loader 4.0.1 player ZIP at `live_test/DirtTownModLoader_4.0.1.zip` and the compiled Grade Assist bridge at `live_bridge/plugin/grade_assist_live.dll`. You can recover both files from `_internal` in the Windows release. Bridge source and its manifest are under `live_bridge`. The bridge builds with the Dirt Town Mod Loader 4.0.1 SDK and the Windows x64 MSVC toolchain. From the source folder:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest -q
.\.venv\Scripts\python.exe -m PyInstaller --onedir --windowed --noupx --name "Grade Assist" --add-data "live_test/DirtTownModLoader_4.0.1.zip:live_test" --add-data "live_bridge/plugin:live_bridge/plugin" grade_assist.py
```

The program is in **dist/Grade Assist**. Distribute the whole folder, including its runtime notices.
