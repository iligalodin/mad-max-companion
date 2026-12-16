# Mad Max Companion

A local, phone-friendly companion map for **Mad Max**, built for Steam Deck and Linux. Follow your position, plan scrap and scavenging rounds, and send destinations to the game's GPS.

![Mad Max Companion in landscape mode, showing a scavenging route, the player's heading, and compact navigation controls](docs/images/companion-map.png)

*Captured from the running companion in landscape mode.*

## Features

- **Live, heading-up minimap** with smooth rotation between position samples. Dragging pauses following; pan and zoom survive a reload.
- **Independent scrap and scavenging rounds** with persistent visit order, skip history, and undo. Collecting something does not reshuffle the remaining itinerary.
- **Road-based navigation**, including explicit route optimization and routes to individual POIs or custom map destinations.
- **Active scavenging markers** read from the running game, rather than guessed from the aggregate completion counter.
- **Map layers and Legend progress**, with persistent layer preferences and an optional in-game visibility filter.
- **Landscape-friendly controls** with a compact, expandable destination panel.
- **Optional native GPS bridge** that places the selected waypoint through a guarded game-thread hook.

## Compatibility

This is a build-specific companion, not a universal Mad Max mod.

- Tested on **Steam Deck / Linux**, running the Windows Steam version through Proton.
- Python **3.14** was used for the tested setup. The Python tools use the standard library; no pip packages are required.
- Live features require a running game with a loaded world and permission to read its `/proc/<pid>/mem` on the host. A sandbox or host security policy may prevent this.
- The supported `MadMax.exe` SHA-256 is:

  ```text
  cd719a721db92575aa32ff01e07a590f47dd34b702b1bcd98ec698a07358bb0d
  ```

- Building the optional native bridge requires **Zig** with its Windows cross-compilation support. The build script has a fallback path for Zig 0.15.1.

Unsupported executables and unavailable runtime state are rejected rather than treated as valid empty data. Back up your save before installing mods.

## Setup

### 1. Get the source

```sh
git clone https://github.com/iligalodin/mad-max-companion.git
cd mad-max-companion
```

Set the paths for your own installation and active save:

```sh
export GAME_DIR="$HOME/.local/share/Steam/steamapps/common/Mad Max"
export SAVE_FILE="/absolute/path/to/GameSave01.sav"
```

Steam saves are normally under `Steam/userdata/<your-user-id>/234140/remote/`. Choose the save slot you actually play.

### 2. Prepare the local map assets

**Game textures, extracted assets, and saves are not included.** They must come from your own game installation. Asset preparation is currently a manual prerequisite, not a one-command installer.

Generate the native icon atlas and catalog directly from the installed game:

```sh
python3 build_map_icons.py --game-dir "$GAME_DIR" --out web_assets/icons
```

The terrain converter expects an extracted directory containing all **1,024** `map_terrain_<x>x<y>.ddsc` tiles. The road-overlay converter expects decoded GUI-road XML with `SamplesLeft` and `SamplesRight` arrays:

```sh
python3 extract_map.py /path/to/terrain-tiles web_assets/map \
  --terrain-dir /path/to/terrain-tiles
python3 build_roads.py /path/to/decoded-gui-roads.xml web_assets/map/roads.svg
```

The conversion helpers do **not** perform that initial terrain extraction or GUI-road XML export. Those inputs need to be prepared with a compatible game-asset extraction tool first.

The browser expects these generated files:

```text
web_assets/
  icons/
    catalog.json
    ... generated icon images
  map/
    map_terrain.png
    roads.svg
```

The navigation graph, POIs, localized game text, and Legend definitions are read from the installed game archives separately. `web_assets/` is deliberately ignored by Git.

### 3. Start the dashboard with Mad Max

The repository includes `launch_mad_max.sh`, which opens a separate **MAD MAX Companion** console, displays the local IP address and port, starts the dashboard in that console, and then launches Mad Max. Configure Steam:

1. Open **Mad Max → Properties → General → Launch Options**.
2. Set:

   ```text
   /home/deck/Documents/Sessions/madmax/launch_mad_max.sh %command%
   ```

3. Start Mad Max from Steam.

If you already use the native GPS bridge, use this combined launch option instead:

```text
WINEDLLOVERRIDES="dinput8=n,b" /home/deck/Documents/Sessions/madmax/launch_mad_max.sh %command%
```

The console shows:

- Local URL: `http://127.0.0.1:8787`
- Network URL, including the host's current LAN IP
- Dashboard output and errors

Keep the console open while using the companion. Closing it stops the webserver. Starting Mad Max again while that console is already open reuses the existing dashboard instead of opening a duplicate.

To start it manually without launching Mad Max:

```sh
/home/deck/Documents/Sessions/madmax/companion_console.sh
```

**Trusted LAN only:** the server does not provide TLS or user authentication. Do not expose it directly to the internet or configure port forwarding. Use `--host 127.0.0.1` if you only need access from the host itself.

### 4. Optional: enable in-game GPS waypoints

The web map and the native waypoint bridge are separate components. To build the bridge:

```sh
python3 build_native.py --zig /path/to/zig
```

This produces `dinput8.dll` in the project directory. With the game closed, place it next to `MadMax.exe`.

**Do not blindly overwrite an existing `dinput8.dll`.** Another mod may already use that filename; this project does not automatically merge proxy DLLs. Preserve any existing mod and resolve the conflict before installing.

For Proton, select the native proxy with this Steam launch option:

```text
WINEDLLOVERRIDES="dinput8=n,b" %command%
```

Restart the game after installation. The bridge exchanges `ScrapRouteWaypoint.txt` and `ScrapRouteWaypointStatus.json` with the dashboard in the game directory.

The **IN GAME** button requests the selected waypoint. Optimizing a route, skipping a stop, or undoing a skip also enables waypoint synchronization when the bridge is ready. Merely opening the dashboard does not send a waypoint.

## Controls

| Interface label | Action |
| --- | --- |
| **Scrap round** | Route through remaining loose scrap pickups. |
| **Scavenging round** | Independent route through active scavenging locations. |
| **Custom destination** | Navigate to a selected POI or custom map point. |
| **Optimize route** | Explicitly optimize the active round using the road network. |
| **UNDO SKIP** | Undo the latest skip in the active round. |
| **SKIP** | Skip the selected stop without marking it collected in the game. |
| **IN GAME** | Send the selected destination to the native GPS bridge. |
| **FOLLOW** | Resume following with the player's heading pointing up. |
| **MAP** | Return to a north-up overview. |

Tap the destination heading to expand or collapse its details. Touch panning pauses following; pinch and wheel gestures control zoom.

## State and limitations

- The save is read, not edited. Route order and skip history are stored in separate local JSON files.
- The ordinary scavenging markers and scavenging round use live eligibility from the game's complete map registry. **Inactive is not a proven per-location completion flag.** Legend supplies an aggregate completed count, not the IDs of completed locations.
- Optional **Extra** location layers are static source data. Their completion status is unknown, and they may overlap ordinary map icons.
- When the live scavenging source is unavailable, scavenging navigation waits and ordinary scavenging markers are hidden with a status message; the stored itinerary is not erased.
- Route optimization uses a road-network nearest-neighbor / 2-opt heuristic. It is not a proof of the globally shortest tour. Unreachable stops are retained rather than silently discarded.
- The optional `build_gps_textures.py` tool generates magenta GPS texture overrides from the installed game. It changes game files under `dropzone`, checks the source texture versions, and requires a game restart. This is separate from the magenta route drawn by the web UI.

Personal saves, local tokens, route histories, extracted game assets, compiled DLLs, and backups are excluded by `.gitignore`.

## Development

Run the focused regression checks:

```sh
python3 -m unittest -v test_live_map_visibility test_route_order
```

Useful entry points:

| File | Purpose |
| --- | --- |
| `scrap_dashboard.py` | HTTP server, browser interface, and persistent rounds. |
| `scrap_route.py` | Save parsing, archive / ADF helpers, and standalone scrap CSV export. |
| `road_navigation.py` | Native road graph and route calculations. |
| `live_position.py` / `live_map_visibility.py` | Guarded, read-only runtime sampling. |
| `map_pois.py` / `legend_progress.py` | POI catalog and Legend progress. |
| `gps_input.c` / `native_waypoint.py` | Native GPS bridge and host-side requests. |
| `build_*.py` / `extract_map.py` | Build and asset-conversion helpers. |

MinHook is vendored with its [license](vendor/minhook/LICENSE.txt). Mad Max and its game artwork belong to their respective owners; this project is not affiliated with them. The screenshot demonstrates the companion interface, not a redistribution of the game's asset files.
