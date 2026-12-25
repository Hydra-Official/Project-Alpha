# Project-Alpha

**Orbit** is a native GTK 4 desktop companion for coding agents on Linux with Hyprland, and on Windows. One pet shows Claude Code, Codex CLI, Codex Desktop and AGY CLI activity. Customize its toolbar with Quick notes, music controls, a Kitty terminal, messages, usage meters and task cards.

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

Run the installer from your own Hyprland session. It needs Hyprland’s Lua API, a Lua configuration file, Python 3.11 or later, PyGObject, Pycairo, GTK 4, gtk4-layer-shell and markdown-it-py. On Arch Linux, install the dependencies with the system package manager.

```sh
sudo pacman -S --needed git python python-gobject python-cairo gtk4 gtk4-layer-shell python-markdown-it-py
git clone https://github.com/Hydra-Official/Project-Alpha.git
cd Project-Alpha
python3 install.py
```

Run only the package manager with sudo. The installer checks dependencies, backs up changed configuration files, registers **Win + Y**, enables autostart and launches Orbit. It installs a private copy in `$XDG_DATA_HOME/orbit/app` (default `~/.local/share/orbit/app`). You can move or remove the checkout after installation.

Open **Orbit** in your application menu or run `orbit` to launch it or toggle its visibility. If `~/.local/bin` is outside your PATH, use `~/.local/bin/orbit`. Use `orbit --check` to verify the installed copy.

If the installer reports a missing `libgtk4-layer-shell.so.0` or `Gtk4LayerShell` namespace on Arch, run `sudo pacman -S gtk4-layer-shell` even if the package is already installed. [Arch’s gtk4-layer-shell package](https://archlinux.org/packages/extra/x86_64/gtk4-layer-shell/files/) provides both the shared library and the Python introspection data. Retry `python3 install.py --check` and then `python3 install.py` as your normal user.

| Installer option | Effect |
| --- | --- |
| `--check` | Verify dependencies and Hyprland without installing. |
| `--config /path/to/hyprland.lua` | Select a Lua file other than `$XDG_CONFIG_HOME/hypr/hyprland.lua`. |
| `--no-autostart` | Skip startup at login. Use `--autostart` to enable it again. |
| `--no-start` | Install without launching the pet now. |
| `--hooks` | Enable optional passive Claude Code and AGY hooks. |

For the Terminal button and reopening Codex CLI conversations, install Kitty with [Quick Access Terminal](https://sw.kovidgoyal.net/kitty/kittens/quick-access-terminal/) support. On Arch, run `sudo pacman -S --needed kitty`. Put your signed-in `codex`, `claude` or `agy` CLI on PATH for the integrations you use. The Codex Desktop bridge is experimental and version dependent.

### Update

From the checkout, pull the latest changes and rerun the installer. If you removed the checkout, repeat the clone and install steps above. The installer also upgrades checkout-based installations. It keeps the existing configuration path, hooks, settings and notes. Quit any running copy from the tray before updating, or restart it afterwards.

```sh
git pull --ff-only
python3 install.py
```

### Agent integrations

Codex activity is read from local session logs. To install passive Claude and AGY task hooks, run `python3 install.py --hooks`, then restart those agents. Hooks are merged with existing configuration and backed up. AGY hook support depends on the CLI version; its terminal message delivery remains experimental. Missing executables and unsupported Desktop versions report errors.

Orbit refreshes usage at startup, when you open the panel and every five minutes. Codex uses its installed app-server account API. Antigravity uses the AGY CLI `/usage` command. Claude reads subscription quota using the existing Claude Code sign-in (`CLAUDE_CONFIG_DIR` is supported). Claude requests are cached for one minute and respect rate-limit cooldowns. Authentication must already be configured in each agent.

The **Usage** button stays on the toolbar while enabled. If a refresh fails, Orbit keeps the last reading and its meter until the limit resets or the reading reaches 30 minutes old, whichever comes first. Providers without usable readings stay hidden. You can refresh the panel even when it is empty.

Set `ORBIT_CODEX_DESKTOP` to your Desktop executable path if it is neither `codex-desktop` nor `chatgpt`. These must also be present in the Hyprland login environment for autostart.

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
- Settings, notes and hook events are stored in `%LOCALAPPDATA%\Orbit\state\agent-pet`. Errors are written to `orbit.log` in the same folder.

## Use

- Click the pet to toggle the toolbar. Dragging the pet keeps the toolbar open or collapsed as you left it.
- Open a panel to reveal the small pin at the left end of the toolbar. Click it to keep the panel open when you drag the pet or use **Win + Y**. The pin turns mint and the panel follows the pet. One pin setting covers Quick notes, Usage, Music, Terminal, Message and task notifications. Orbit remembers it across restarts. Click the pin again to unpin.
- Right-click the pet and choose **Settings → Toolbar**. Use the switches to show or hide buttons and the arrows to change their order. To replace **Quick notes**, turn on **Message** and turn off **Quick notes**. Message opens the conversation picker and composer. Your notes stay saved.
- Click **Music** to see the track and artist, skip tracks, or play and pause an MPRIS-compatible desktop player or browser. Orbit follows a playing source automatically. If you customized the toolbar, enable **Music** under **Settings → Toolbar**.
- **Settings → General → Music seek bar** lets you choose **Music first**, **Usage first**, or **Off**. Click or drag the collapsed line to seek. Orbit shows progress only for tracks with a known duration. Players without seeking support show a read-only line. **Preferred music player** prioritizes one app when multiple apps are playing. Open your player before opening Settings to see it in the list.
- While media plays, an idle pet dances even with the panel closed. Agent activity, walking and dragging take priority. Turn off **Settings → General → Dance to music** to keep other animations running.
- Click **Terminal** to open Kitty above or below the toolbar. Orbit applies its colors, padding and rounded background only to the docked terminal. Click inside to type. Clicking **Terminal** again or switching panels hides Kitty while commands keep running. Reopen it on the same monitor to resume that shell. Each monitor has its own session. Run `exit` in the shell to end it.
- Zoom with **Ctrl+Shift+=** or **Ctrl+Shift+−** in the docked terminal. New Orbit sessions on any monitor remember the last font size you chose. **Ctrl+Shift+Backspace** restores your Kitty default. If the shell was running during an update, finish your work and run `exit` once, then reopen **Terminal** to start remembering zoom.
- Adjust **Width** and **Height** under **Settings → Toolbar → Terminal size**. Kitty fits the available space above or below the pet. **Reset size** restores 640 × 350 px. New sessions follow the pet live using a local Kitty socket limited to resizing. Sessions started before this feature move once you stop dragging.
- Click **Quick notes** and start typing. Use **+** to create another note. Click the pencil or press **F2** to rename a note. Press **Enter** to save or **Esc** to cancel. Titles stay separate from the Markdown. Click the title to switch notes. Use the trash button and confirm **Delete** to remove the current note.
- Drop image files into a note, paste a clipboard image with **Ctrl+V**, or use the image button. **Edit** shows the Markdown references. **Preview** displays the images and appends new ones at the end of the note.
- Switch between **Edit** and **Preview** to see formatted Markdown, including headings, checklists, links, quotes and code blocks. Write `- [ ] Task` or `- [x] Done` in **Edit**, then click the checkboxes in **Preview** to toggle them. Orbit updates the Markdown, autosaves your notes and remembers the last one you opened.
- Open **Usage remaining** for current limits and reset times. Claude uses orange, Codex white and Antigravity green. Hover over a countdown for the exact reset time. Hover over a limit or tab to the eye before its percentage. Click the eye to show that limit on the collapsed bar. The selected eye stays visible until you click it again or choose another limit.
- A random flea appears about every **8–15 minutes** while the pet is visible and not being used. It skips spawning during dragging, open panels, or an existing collection.
- The flea animation ships with Orbit. A static PNG is included for systems without WebP support. Your own `flea-animated.webp` or `Flea.png` in `$XDG_STATE_HOME/agent-pet/sprites/flea/` takes precedence.
- **Win + Y** drops a flea at the captured cursor position. The pet runs to collect queued fleas in order and stays at the last location when the queue is empty. The pet resumes its current activity immediately on arrival. Dragging, hiding, or resetting the pet clears pending fleas.
- Click a task card to open Project-Alpha’s composer with its harness and exact session selected. Completed/error cards are dismissed after that session loads. The × button dismisses any card. Notification clicks do not focus another application.
- Completions and errors expire after 10 minutes by default (Settings → General → Keep recent tasks for). Running/waiting cards disappear after 15 minutes without updates; idle/stale cards are cleared. Dismissal follows that task run, so a later run with the same title can notify again. Hovering the pet does not take keyboard focus.
- Right-click the pet for **Hide**, **Settings** or **Quit Orbit**. To reset its position, open **Settings → General → Reset position**. Click the tray icon or run `orbit` again to toggle visibility.
- The notification button opens a collapsed stack; scroll over it to cycle cards, or choose **Show all**.
- Win + Y on another monitor moves the pet's overlay to that monitor.
- **Settings → Appearance** lets you choose a sprite pet or customize the robot. Open **Animations → Sprite sheet** to upload a sheet for the selected state and set its frame count and facing.
- In **Settings → Appearance → Sprite pet**, choose **Delete pet** and confirm to remove the selected pet and its settings. Image files stay on disk. **Restore built-in pets** brings back removed presets with their default settings. Deleting the last pet switches to the robot.
- **Settings → Animations** lets you check the clips to use for each state. Orbit picks one checked clip when a state starts. Leave one checked to always use that clip. The play buttons preview clips without changing your choices. Changes save automatically.
- Choose **The Knight** in **Settings → Appearance** for Hollow Knight’s little wanderer. The Knight charts caverns while working, checks the map while waiting and celebrates with a nail attack or a burst of Soul.
- Hornet relaxes when idle, plays the Needolin while working and checks a map or waits for a reply when input is needed. Ongoing states loop. Done plays one 1.5-second flourish at the default speed, then returns to idle.
- **Settings → General → Movement speed** sets the base travel speed from 150–1800 px/s (default 700). In **Animations → Running**, each slider adjusts one clip from 0.10× to 2.00× the base speed. Changes save automatically and apply on the next run. **Reset speeds** restores Hornet’s defaults of 0.40× for Measured stride, 0.80× for Quick run and 1.20× for Sprint. It keeps your checkboxes and playback FPS unchanged.
- Walking follows your drag direction, while transparent empty space passes clicks through.

The built-in robot needs no assets. Beatrice uses the upstream MIT license. Team Cherry owns the artwork for Hornet and the Knight. See [sprite sources and rebuild instructions](assets/library/SOURCES.md).

## Data and privacy

Quick notes, settings, uploaded sprites and hook events stay in `$XDG_STATE_HOME/agent-pet` (default `~/.local/state/agent-pet`, or `%LOCALAPPDATA%\Orbit\state\agent-pet` on Windows). Orbit reads local agent metadata and session logs. Hooks retain task labels and short prompt snippets, which can contain private information. Quota and message operations invoke your authenticated local agent tools; those tools may contact their services. Orbit exposes no remote server.

Orbit stores the notebook in `quick-notes.json` in that directory. Older notes keep their previous display names when upgraded. Their contents are preserved. On first use, Orbit imports the old `quick-notes.txt` scratchpad and leaves the original file as a backup. Once a notebook has been saved, the backup is ignored even if you delete every note. Preview renders Markdown locally. HTML stays literal and links display their destination.

Imported images are saved as still PNGs in `images/` beside the notebook. Identical copies share a file, so deleting a note leaves the image files in place. Back up both the notebook and this folder. Preview shows alt text for external images and never fetches URLs.

## Uninstall

Quit Orbit from its tray and run `orbit --uninstall`. You can also run `python3 uninstall.py` from the checkout. This removes Orbit’s installed files, launcher, Hyprland block and hooks. Settings, quick notes, sprites, task history and configuration backups stay on disk.

## Development

```sh
python3 -m unittest discover -s tests -p '*_test.py'
python3 tests/ui/notes_gtk.py  # needs a GTK display
python3 tests/ui/usage_gtk.py  # needs a GTK display
```

This is an experimental Hyprland application, tested on Arch Linux. The installer was also tested with Hyprland 0.57.2. Other Linux distributions and multi-monitor layouts still need broader testing. The Windows version is new and still needs testing on real Windows systems. macOS, legacy Hyprland and other compositors are not supported.

## Repository layout

See [Architecture](docs/architecture.md) and [Contributing](CONTRIBUTING.md) for source layout and development checks.
