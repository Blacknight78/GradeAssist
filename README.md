# Grade Assist for Dirt Town

Grade Assist is a Windows companion for viewing grade stakes, terrain profiles, and compatible vehicle readings. It reads local Dirt Town data. The in-game vehicle is installed separately from the Dirt Town Workshop.

## Run the Windows build

Extract the full Windows ZIP to a folder you can keep. Double-click **Grade Assist.exe**. The download includes the Python runtime and Tk. Keep the executable beside the bundled files.

The gear icon opens **Settings**, where you can change text size, set up Live Terrain and check for app updates.

Grade Assist checks GitHub when the panel opens. **Update available** opens the app updates page, which shows the installed version and links to the newer release. You can also use **Settings → App Updates → Check now**. For a release to appear, publish it with a versioned tag such as `v0.7-preview.4` and attach the matching Windows ZIP, such as `GradeAssist-Windows-x64-0.7-preview.4.zip`. Preview builds see newer previews and stable releases. Stable builds stay on the stable channel.

While Dirt Town has focus, press **F6** to reopen a closed panel and tap **Ctrl** to give the panel mouse focus. The launcher keeps a background watcher for those shortcuts until sign-out. Launching the executable again brings back a closed panel. For windowed mode, move the panel by dragging its title bar.

In **Terrain profile**, choose two sticks in the same group. The amber line connects their target heights. The green trace comes from the current save or a debug dump. A compatible crawler reports ground elevation under its blade as it moves.

For an area, set a group to **PAD** in Dirt Town and place at least three stakes in perimeter order. Select that group in Grade Assist and open **Pad map**. Red samples show cut, blue samples show fill, and green samples are on grade. Hover to inspect a sample. Blank areas inside the outline have no displayed reading. The map uses the latest local save or debug dump. **Rescan** rereads the local save.

Set all marks to the same height for a level pad. With different marks, the app estimates the target by interpolating between the stakes. The in-game Grade Hold surface may differ. With a compatible vehicle, the live marker shows its sensor position and the cut or fill at that point while it is inside the pad.

With full terrain coverage, **No-import level** estimates the flat height that balances cut and fill inside the pad. It uses the ground elevations weighted by area and rounds down to the centimetre. Set all the pad stakes to that height or the next lower common setting if you need to avoid importing soil. The estimate uses soil volume in place.

Both views show estimated cut and fill in cubic metres and how many square metres of the footprint had terrain readings. In **Terrain profile**, click **Width** and enter the full width in metres. The initial width is 6 m. The road estimate uses a centred strip with the same target height across its width at each point along the grade. The pad estimate uses the enclosed footprint. Volume totals cover the sampled area only, use the saved or dumped terrain, and describe soil in place before it is loosened or compacted.

For live totals, close Dirt Town. In Grade Assist, open **Settings**, choose **Live Terrain Setup**, and click **Enable Live Terrain**. If an earlier bridge is already set up through the app, click **Update bridge**. Choose the folder containing `dirttown.exe` if Steam is installed in a different location. Windows may prompt for permission to write to the game folder. This preview supports public Steam build **27366926** and includes veilednet's Dirt Town Mod Loader 4.0.1 and Grade Assist Live Bridge 1.3. Setup enables Extended Luau for the game's scripts.

Install **V10 – Grade Assist Crawler Dozer** through Steam Workshop using an account that can access the item. On a single-player test site, spawn the crawler and open **Terrain profile** for a road or **Pad map** for a pad. To survey on foot, leave the crawler spawned and equip the grade-stick tool. The selected area refreshes about every three seconds while the sampler is active. The app labels the source **Live**, **Save**, or **Dump**. It returns to saved readings when the live stream stops. An open debug dump takes priority.

With the game closed, **Disable Live Terrain** removes the files installed by setup and restores its Extended Luau setting. The separate dozer and the saved-terrain features remain available.

**Auto-update** is optional in **Live Terrain Setup**. While Grade Assist's watcher is running, it checks the official loader releases when Dirt Town is closed, up to once every six hours. It installs a newer stable release when the release notes explicitly support the installed game build and SDK API v5, and the download's checksum matches GitHub. It updates only the loader installed by Grade Assist. **Check & install** runs the same check immediately and can ask for Windows permission if the game folder is protected.

## Build from source on Windows

Use 64-bit Windows with Python 3.14 and Tcl/Tk to reproduce the preview build. From the source folder:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest -q
.\.venv\Scripts\python.exe -m PyInstaller --onedir --windowed --noupx --name "Grade Assist" --add-data "live_bridge/plugin;live_bridge/plugin" --add-data "live_test/DirtTownModLoader_4.0.1.zip;live_test" grade_assist.py
```

The program is in **dist/Grade Assist**. Distribute the whole folder, including its runtime notices.
