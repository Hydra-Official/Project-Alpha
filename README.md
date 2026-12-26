# Orbit · Project-Alpha

**Orbit** is a native GTK 4 desktop companion for coding agents on Linux, macOS and Windows. Pick Hornet, the Knight, Beatrice or the built-in robot, or import your own sprite animations. The pet reflects activity from Claude Code, Codex CLI, Codex Desktop and AGY CLI. Click it for notes, usage meters, messages and task cards.

![Orbit’s Animations tab showing the Knight sprint preview and speed controls for four running clips](docs/screenshots/orbit-animations.png)

## Screenshots

<p align="center">
  <a href="docs/screenshots/tasks.png"><img src="docs/screenshots/tasks.png" width="32%" alt="Hornet checking a map above three agent tasks marked Working, Waiting and Done"></a>
  <a href="docs/screenshots/notes.png"><img src="docs/screenshots/notes.png" width="32%" alt="Hornet above a release checklist in Quick Notes Markdown preview"></a>
  <a href="docs/screenshots/usage.png"><img src="docs/screenshots/usage.png" width="32%" alt="Hornet playing the Needolin above remaining limits and reset times for Codex, Claude and Antigravity"></a>
</p>

The tasks, notes and usage limits are examples. Select a screenshot to enlarge it.

<details>
<summary>Hornet animations and toolbar settings</summary>

Choose which clips can play and set a separate speed for each running animation.

![Hornet sprint preview with separate speed sliders for Sprint, Quick run and Measured stride](docs/screenshots/animations.png)

Reorder the toolbar buttons, choose which ones appear and resize the docked Kitty terminal.

![Toolbar button order, visibility switches and terminal width and height controls](docs/screenshots/toolbar.png)

</details>

## Install

Choose a graphical desktop with Python 3.11+, GTK 4.14+, PyGObject, Pycairo and markdown-it-py. Orbit installs for the current user. Run the installer as yourself. Only the Linux system package commands need administrator privileges.

| Desktop | How Orbit appears | Launch and login |
| --- | --- | --- |
| Linux on X11 or Wayland, including GNOME and KDE | Resizable window with a Settings button | Applications menu and XDG autostart on desktops that honor it |
| Hyprland with Lua and GTK4 Layer Shell | Transparent, click-through overlay with **Win + Y**, tray controls and optional Kitty docking | Applications menu and Hyprland startup hook |
| macOS with GTK 4 | Resizable window with a Settings button | `~/Applications/Orbit.app` and a per-user LaunchAgent |

Windowed mode keeps the pet, animations, toolbar and panels inside one window. Music controls and the notification inbox depend on Linux desktop services. The macOS installer and window are experimental. The bundle and login files have been tested in a simulated installation, and native Mac testing is still needed.

### 1. Install dependencies

Choose one of the following options. The [PyGObject installation guide](https://pygobject.gnome.org/getting_started.html) covers additional package managers.

**Ubuntu 24.04+ or Debian 13+**

```sh
sudo apt update
sudo apt install git python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 python3-markdown-it librsvg2-common
```

**Fedora**

```sh
sudo dnf install git python3 python3-gobject python3-cairo gtk4 python3-markdown-it-py
```

**Arch Linux and derivatives**

```sh
sudo pacman -S --needed git python python-gobject python-cairo gtk4 python-markdown-it-py
# Optional Hyprland overlay and docked terminal
sudo pacman -S --needed gtk4-layer-shell kitty
```

**macOS with [Homebrew](https://brew.sh/)**

```sh
brew install git python gtk4 pygobject3 py3cairo librsvg adwaita-icon-theme
"$(brew --prefix)/bin/python3" -m venv --system-site-packages "$HOME/.local/share/orbit/venv"
source "$HOME/.local/share/orbit/venv/bin/activate"
python3 -m pip install markdown-it-py
```

Use the Homebrew Python that can import `gi` and `cairo`. Keep the virtual environment in place after installing. Orbit remembers its Python path for Finder and login launches.

**Other Linux distributions or older system packages**

If your system packages meet the version requirements, use them directly. Otherwise, install Git and [Conda](https://docs.conda.io/projects/conda/en/stable/user-guide/install/index.html). After cloning in step 2, run `conda env create -f environment.yml` and `conda activate orbit` before the Python commands. This environment targets windowed mode on platforms with compatible conda-forge builds. Keep the environment installed.

### 2. Get and install Orbit

```sh
git clone --branch main https://github.com/0xJeevs/Orbit.git
cd Orbit
python3 install.py --check
python3 install.py
```

On first install, Orbit selects the overlay when it detects a running Hyprland session, `hyprctl` and the default Lua configuration. Otherwise it uses windowed mode. If the Lua API or layer-shell library is missing, the first automatic install retries in windowed mode. Use `python3 install.py --hyprland` to require the overlay. A windowed installation needs no compositor configuration.

The installer copies the runtime into `$XDG_DATA_HOME/orbit/app` (default `~/.local/share/orbit/app`), enables login startup and launches Orbit. You can move or remove the checkout. Open Orbit from your applications menu, open `~/Applications/Orbit.app` on macOS, or run `~/.local/bin/orbit`. Use `orbit` if `~/.local/bin` is on your PATH.

| Installer option | Effect |
| --- | --- |
| `--check` | Verify the interpreter, GTK, assets and selected desktop integration without installing. |
| `--windowed` | Install or switch to the standard GTK window. |
| `--hyprland` | Install or switch to the Hyprland overlay. Requires a live Lua session and GTK4 Layer Shell. |
| `--config /path/to/hyprland.lua` | Select a Hyprland configuration other than `$XDG_CONFIG_HOME/hypr/hyprland.lua`. |
| `--no-autostart` | Disable startup at login. Use `--autostart` to enable it again. |
| `--no-start` | Install without opening Orbit now. |
| `--hooks` | Enable optional passive Claude Code and AGY hooks. |

### Update or troubleshoot

Quit Orbit and activate the Python environment you installed with. From your checkout, run the following commands.

```sh
git pull --ff-only
python3 install.py
~/.local/bin/orbit --check
```

Updates retain your selected mode, login preference, hooks, notes and pets. To change the mode, pass `--windowed` or `--hyprland` to the installer. To try a window for one launch, quit Orbit and run `~/.local/bin/orbit --windowed`. Window and overlay positions are saved separately.

If a Python or Homebrew update removes the saved interpreter, recreate the environment and rerun the installer. If GTK cannot open a display, launch from a graphical session. On Arch, `sudo pacman -S gtk4-layer-shell` provides both the overlay's shared library and introspection data.

### Agent integrations

Codex activity is read from local session logs. To install passive Claude and AGY task hooks, run `python3 install.py --hooks`, then restart those agents. Hooks are merged with existing configuration and backed up. AGY hook support depends on the CLI version; its terminal message delivery remains experimental. Missing executables and unsupported Desktop versions report errors.

Orbit refreshes usage at startup, when you open the panel and every five minutes. Codex uses its installed app-server account API. Antigravity uses the AGY CLI `/usage` command. Claude reads subscription quota using the existing Claude Code sign-in (`CLAUDE_CONFIG_DIR` is supported). Claude requests are cached for one minute and respect rate-limit cooldowns. Authentication must already be configured in each agent.

The **Usage** button stays on the toolbar while enabled. If a refresh fails, Orbit keeps the last reading and its meter until the limit resets or the reading reaches 30 minutes old, whichever comes first. Providers without usable readings stay hidden. You can refresh the panel even when it is empty.

Set `ORBIT_CODEX_DESKTOP` to your Desktop executable path if it is neither `codex-desktop` nor `chatgpt`. Make sure the selected CLI tools and environment variables are available to the desktop login session. The Desktop bridge is experimental and version dependent.

### Windows

Orbit also runs on Windows 10 and 11 with GTK 4 from [MSYS2](https://www.msys2.org/). Install MSYS2, open the **MSYS2 UCRT64** shell and run:

```sh
pacman -S --needed git mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-python-markdown-it-py mingw-w64-ucrt-x86_64-librsvg mingw-w64-ucrt-x86_64-webp-pixbuf-loader
git clone https://github.com/Hydra-Official/Project-Alpha.git
cd Project-Alpha
python install.py
```

The installer copies Orbit to `%LOCALAPPDATA%\Orbit\app`, adds **Orbit** to the Start menu and the Startup folder, and launches it. Open **Orbit** from the Start menu to launch it or toggle its visibility. The `--check`, `--no-autostart`, `--autostart`, `--no-start` and `--hooks` options work as on Linux. `--config` is Linux only.

Run the installer with MSYS2's Python. Other Windows Python builds can't load the GTK packages, so the installer stops and shows the `pacman` command to run. It asks Windows where the Start menu and Startup folders are, so redirected folders work.

Windows 11 puts new tray icons in the overflow menu behind the **^** arrow next to the clock. To keep Orbit's icon on the taskbar, drag it out of that menu, or turn it on under **Settings → Personalization → Taskbar → Other system tray icons**, where it's listed as **Python**.

To update, quit Orbit from its tray icon, then run `git pull --ff-only` and `python install.py` in the checkout. To uninstall, quit Orbit and run `python uninstall.py`. The installer won't replace or remove a running copy. Uninstalling keeps everything in `%LOCALAPPDATA%\Orbit\state`.

Some features work differently on Windows:

- **Terminal** opens Windows Terminal in its own window next to the toolbar, or PowerShell if Windows Terminal is missing. Later clicks add a tab to that window, wherever you moved it. Docking the terminal under the toolbar needs Kitty and only works on Linux.
- **Music** controls apps that appear in the Windows media controls. It uses a Windows PowerShell helper, which some work PCs block. The panel then shows **Media controls stopped**.
- **Win + Y** drops a flea at the cursor. If Windows has reserved that shortcut, Orbit uses **Ctrl + Alt + Y** instead and notes which one it got in `orbit.log`.
- Codex CLI conversations reopen in a new terminal window. Sending messages to Codex Desktop isn't supported on Windows yet.
- **Message inbox** and **Downloads** aren't available on Windows yet, so Orbit hides their buttons.
- Settings, notes and hook events are stored in `%LOCALAPPDATA%\Orbit\state\agent-pet`. Errors are written to `orbit.log` in the same folder.

## Use

In windowed mode, click **Settings** in the title bar or right-click the pet. Drag the pet inside the window and use the title bar to move the window. Closing the main window quits Orbit.

### Toolbar and panels

- Click the pet to toggle the toolbar. Dragging the pet keeps the toolbar open or collapsed as you left it.
- Open a panel to reveal the small pin at the left end of the toolbar. Click it to keep the panel open when you drag the pet or use **Win + Y**. The pin turns mint and the panel follows the pet. One pin setting covers Quick notes, Usage, Music, Terminal, Message and task notifications. Orbit remembers it across restarts. Click the pin again to unpin.
- Right-click the pet and choose **Settings → Toolbar**. Use the switches to show or hide buttons and the arrows to change their order. To replace **Quick notes**, turn on **Message** and turn off **Quick notes**. Message opens the conversation picker and composer. Your notes stay saved.
- On Linux, click the **Message inbox** envelope beside Music to see new Discord, WhatsApp and Gmail desktop notifications. Enable desktop notifications in each app or browser. Browser alerts must identify the site. Filter by service and click **Open** or a preview to visit its web app. The badge counts unseen alerts in Orbit. **Clear** removes previews from the current filter only and leaves your accounts unchanged.
- Orbit keeps up to 50 previews in memory while the button is enabled. Turning off **Message inbox** in **Settings → Toolbar** stops listening and clears the previews. Orbit needs permission to monitor the desktop notification calls on the session bus. It does not retrieve account history.
- On Linux, click **Music** to see the track and artist, skip tracks, or play and pause an MPRIS-compatible desktop player or browser. Orbit follows a playing source automatically. If you customized the toolbar, enable **Music** under **Settings → Toolbar**.
- **Settings → General → Music seek bar** lets you choose **Music first**, **Usage first**, or **Off**. Click or drag the collapsed line to seek. Orbit shows progress only for tracks with a known duration. Players without seeking support show a read-only line. **Preferred music player** prioritizes one app when multiple apps are playing. Open your player before opening Settings to see it in the list.
- While media plays, an idle pet dances even with the panel closed. Agent activity, walking and dragging take priority. Turn off **Settings → General → Dance to music** to keep other animations running.
- On Hyprland with [Kitty Quick Access Terminal](https://sw.kovidgoyal.net/kitty/kittens/quick-access-terminal/), click **Terminal** to open Kitty above or below the toolbar. Orbit applies its colors, padding and rounded background only to the docked terminal. Click inside to type. Clicking **Terminal** again or switching panels hides Kitty while commands keep running. Reopen it on the same monitor to resume that shell. Each monitor has its own session. Run `exit` in the shell to end it.
- Zoom with **Ctrl+Shift+=** or **Ctrl+Shift+−** in the docked terminal. New Orbit sessions on any monitor remember the last font size you chose. **Ctrl+Shift+Backspace** restores your Kitty default. If the shell was running during an update, finish your work and run `exit` once, then reopen **Terminal** to start remembering zoom.
- Adjust **Width** and **Height** under **Settings → Toolbar → Terminal size**. Kitty fits the available space above or below the pet. **Reset size** restores 640 × 350 px. New sessions follow the pet live using a local Kitty socket limited to resizing. Sessions started before this feature move once you stop dragging.
- Click **Quick notes** and start typing. Use **+** to create another note. Click the pencil or press **F2** to rename a note. Press **Enter** to save or **Esc** to cancel. Titles stay separate from the Markdown. Click the title to switch notes. Use the trash button and confirm **Delete** to remove the current note.
- Drop image files into a note, paste a clipboard image with **Ctrl+V**, or use the image button. **Edit** shows the Markdown references. **Preview** displays the images and appends new ones at the end of the note.
- Switch between **Edit** and **Preview** to see formatted Markdown, including headings, checklists, links, quotes and code blocks. Write `- [ ] Task` or `- [x] Done` in **Edit**, then click the checkboxes in **Preview** to toggle them. Orbit updates the Markdown, autosaves your notes and remembers the last one you opened.
- Open **Usage remaining** for current limits and reset times. Claude uses orange, Codex white and Antigravity green. Hover over a countdown for the exact reset time. Hover over a limit or tab to the eye before its percentage. Click the eye to show that limit on the collapsed bar. The selected eye stays visible until you click it again or choose another limit.
- A random flea appears about every **8–15 minutes** while the pet is visible and not being used. It skips spawning during dragging, open panels, or an existing collection.
- The flea animation ships with Orbit. A static PNG is included for systems without WebP support. Your own `flea-animated.webp` or `Flea.png` in `$XDG_STATE_HOME/agent-pet/sprites/flea/` takes precedence.
- On Hyprland, **Win + Y** drops a flea at the captured cursor position. The pet runs to collect queued fleas in order and stays at the last location when the queue is empty. The pet resumes its current activity immediately on arrival. Dragging, hiding, or resetting the pet clears pending fleas.
- Click a task card to open Project-Alpha’s composer with its harness and exact session selected. Completed/error cards are dismissed after that session loads. The × button dismisses any card. Notification clicks do not focus another application.
- Completions and errors expire after 10 minutes by default (Settings → General → Keep recent tasks for). Running/waiting cards disappear after 15 minutes without updates; idle/stale cards are cleared. Dismissal follows that task run, so a later run with the same title can notify again. Hovering the pet does not take keyboard focus.
- Right-click the pet for **Settings** or **Quit Orbit**. The Hyprland overlay also offers **Hide**. To reset its position, open **Settings → General → Reset position**. On Hyprland, click the tray icon or run `orbit` again to toggle visibility.
- The notification button opens a collapsed stack; scroll over it to cycle cards, or choose **Show all**.
- On Hyprland, **Win + Y** on another monitor moves the overlay to that monitor.

### Download notifications

Click **Downloads** beside the inbox to see transfers, speed, and the 20 most recent results. **Open** launches a finished file. **Folder** opens the system Downloads folder. **Clear** forgets the recent entries and leaves files alone. Turn **Settings → Toolbar → Downloads** off to stop monitoring and clear the list. Turn it on to start again.

![The Knight beneath the Downloads panel, with an active transfer and completed Telegram and torrent files](docs/screenshots/orbit-downloads.png)

*Sample transfers show the progress ring, estimated time remaining and completed files.*

- Orbit watches new files in the system Downloads folder and the Telegram and torrent locations below while running. It ignores existing files until a partial transfer changes. A partial file such as `.crdownload` or `.part` normally becomes **Complete** when renamed. If it disappears without a final file, Orbit shows **Interrupted**.
- Direct writes from `curl`, `wget` and other apps show **Saved** after four seconds without growth. This is an estimate. A paused write can appear saved, and ordinary copies into Downloads can also appear. Save files in Downloads to track them.
- The ring spins while a total is unknown. With reported totals it shows combined byte progress. The panel estimates remaining time while a transfer is moving. An idle pet works during transfers and celebrates successful saves. Agent activity and movement take priority.
- Alerts appear by the pet or in the open panel. On Linux, a hidden overlay or inactive regular window can also send desktop alerts. These may show filenames. Orbit keeps the list in memory and reads file metadata without opening file contents. The folder watcher can see files written by private browser windows too.

#### Telegram and torrents

- **Telegram** appears for files saved in `Downloads/Telegram Desktop` or `Downloads/Telegram`. If Telegram stores media only in its private cache, use **Save As** or enable a download folder in Telegram Desktop. Orbit does not read chats or cache contents.
- **Torrent** appears for files in `~/Torrents`, `Downloads/Torrents`, `Downloads/torrents` or `Downloads/Torrent`. Orbit also recognizes common partial names such as `.!qB` and `.!ut` in Downloads. Nested torrent directories are included up to 128 watched folders in total. When using WebTorrent CLI, set the output to a watched folder.
- **Settings → Toolbar → Download folders** lets you choose one extra local folder for each source. Use a dedicated folder since all new files there get that source label. **Reset** removes the extra location. The **Folder** action on a completed item opens its containing folder.
- For compatible Free Download Manager installations, Orbit reads local BitTorrent job IDs, save locations, titles and completion timestamps from the FDM database under the user data directory. This also tracks jobs outside Downloads, including transfers saved to Videos. Orbit never changes the FDM database. Turn off Downloads to stop both folder and FDM tracking.
- Telegram and torrent clients can reserve disk space before receiving data. The displayed file size and growth rate may differ from network progress. Without client confirmation, Orbit labels direct torrent writes **Saved** after 15 seconds of inactivity. Exact percentages and time estimates require a reported total.

#### Optional browser progress

For confirmed **Paused**, **Cancelled** and **Failed** states, percentages and time estimates, use the included local extension. A server may omit the total size. The extension requests downloads and native messaging permissions. It passes the filename, byte counts and status to a local helper, skips private browser items and omits URLs. Orbit displays only files in the watched folder. Browser setup is separate from installation.

1. Install or update Orbit. The default extension directory is `~/.local/share/orbit/app/browser`. If you set `XDG_DATA_HOME`, use `$XDG_DATA_HOME/orbit/app/browser`.
2. **Chrome, Chromium, Brave or Edge** — Open the browser's Extensions page, enable Developer mode, and choose **Load unpacked**. Select the extension directory and copy the displayed extension ID. Run `~/.local/bin/orbit --browser chrome EXTENSION_ID`, replacing `chrome` with `chromium`, `brave` or `edge` as appropriate. Reload the extension.
3. **Firefox** — Run `~/.local/bin/orbit --browser firefox`. In `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on** and select `browser/firefox/manifest.json` inside the installed app. Firefox removes temporary add-ons on restart.
4. To disconnect, remove the extension in the browser and run `~/.local/bin/orbit --browser chrome --remove` with your browser name. Orbit uninstall also removes managed native host registrations. Sandboxed browser builds may restrict native messaging.

### Pets and custom assets
- **Settings → Appearance** lets you choose a sprite pet or customize the robot. Open **Animations → Sprite sheet** to upload a sheet for the selected state and set its frame count and facing.
- Use **Settings → Appearance → Add assets** to choose a PNG, WebP or JPEG sheet, multiple same-size frames, or one ZIP. Pick an animation folder in the ZIP. Orbit sorts frames by number and previews the animation. For a sheet, set the frame count and columns. Adjust FPS and facing, then choose **Create pet** to use it as Idle. To add more states, select the pet under **Add to** and choose an animation. **Replace** overwrites that state's current clips. Orbit saves a local PNG copy and keeps your source files unchanged.
- In **Settings → Appearance → Sprite pet**, choose **Delete pet** and confirm to remove the selected pet and its settings. Image files stay on disk. **Restore built-in pets** brings back removed presets with their default settings. Deleting the last pet switches to the robot.
- **Settings → Animations** lets you check the clips to use for each state. Orbit picks one checked clip when a state starts. Leave one checked to always use that clip. The play buttons preview clips without changing your choices. Changes save automatically.
- Choose **The Knight** in **Settings → Appearance** for Hollow Knight’s little wanderer. The Knight charts caverns while working, checks the map while waiting and celebrates with a nail attack or a burst of Soul.
- Hornet relaxes when idle, plays the Needolin while working and checks a map or waits for a reply when input is needed. Ongoing states loop. Done plays one 1.5-second flourish at the default speed, then returns to idle.
- **Settings → General → Movement speed** sets the base travel speed from 150–1800 px/s (default 700). In **Animations → Running**, each slider adjusts one clip from 0.10× to 2.00× the base speed. Changes save automatically and apply on the next run. **Reset speeds** restores Hornet’s defaults of 0.40× for Measured stride, 0.80× for Quick run and 1.20× for Sprint. It keeps your checkboxes and playback FPS unchanged.
- Walking follows your drag direction. On the Hyprland overlay, clicks pass through transparent space.

The built-in robot needs no assets. Beatrice uses the upstream MIT license. Team Cherry owns the artwork for Hornet and the Knight. See [sprite sources and rebuild instructions](assets/library/SOURCES.md).

## Data and privacy

Quick notes, settings, uploaded sprites and hook events stay in `$XDG_STATE_HOME/agent-pet` (default `~/.local/state/agent-pet`, or `%LOCALAPPDATA%\Orbit\state\agent-pet` on Windows). Orbit reads local agent metadata and session logs. Hooks retain task labels and short prompt snippets, which can contain private information. Quota and message operations invoke your authenticated local agent tools; those tools may contact their services. Orbit exposes no remote server.

Orbit stores the notebook in `quick-notes.json` in that directory. Older notes keep their previous display names when upgraded. Their contents are preserved. On first use, Orbit imports the old `quick-notes.txt` scratchpad and leaves the original file as a backup. Once a notebook has been saved, the backup is ignored even if you delete every note. Preview renders Markdown locally. HTML stays literal and links display their destination.

Imported images are saved as still PNGs in `images/` beside the notebook. Identical copies share a file, so deleting a note leaves the image files in place. Back up both the notebook and this folder. Preview shows alt text for external images and never fetches URLs.

## Uninstall

Quit Orbit and run `~/.local/bin/orbit --uninstall`. You can also run `python3 uninstall.py` from the checkout. This removes Orbit’s installed files, launcher, managed login entry, Hyprland block and optional hooks where applicable. Settings, quick notes, sprites, task history and configuration backups stay on disk.

## Development

```sh
python3 -m unittest discover -s tests -p '*_test.py'
python3 tests/ui/windowed_gtk.py
python3 tests/ui/notes_gtk.py  # needs a GTK display
python3 tests/ui/usage_gtk.py  # needs a GTK display
```

The installer tests use temporary homes, a simulated Hyprland compositor and a macOS bundle fixture. The graphics tests need a desktop session. The Windows version is new and still needs testing on real Windows systems. See [Contributing](CONTRIBUTING.md) for additional checks.

## Repository layout

See [Architecture](docs/architecture.md) and [Contributing](CONTRIBUTING.md) for source layout and development checks.
