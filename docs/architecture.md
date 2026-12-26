# Architecture

Orbit uses a regular GTK 4 window on Linux and macOS. In Hyprland mode the launcher preloads layer-shell before Wayland initializes. On Windows, Orbit always uses a topmost overlay window (see [Windows](#windows)). GTK registers `foundation.orbit.AgentPet` when a session bus is available. A second launch presents the regular window or toggles the overlay.

## Application

- `src/orbit/app.py` handles application actions, the tray and the local summon socket. `window.py` places the pet and panels on a GTK canvas or a transparent Wayland layer. Only the layer restricts its input region to visible controls and artwork.
- `sprite.py` renders the active clip and handles drag direction and travel speed. `settings.py` resolves the bundled sprite manifest in `assets/library/pets.json`. `settings_window.py` provides the preferences UI.
- `activity.py`, `store.py` and `notifications.py` track agent sessions and task cards. `tasks.py`, `desktop_ipc.py` and `scripts/threads.py` handle conversation discovery and messages.
- `usage.py` collects quota readings. `usage_panel.py` displays available limits and manages the collapsed meter selection.
- `notes.py` and the `note_*` modules handle the local notebook, Markdown previews and image attachments. `terminal.py` docks a persistent Kitty session per monitor.
- `paths.py` keeps personal data under the XDG state directory, separate from the installed application.

## Installation

The root Python commands invoke the corresponding scripts in `scripts/`. The installer checks the Python imports, GTK libraries, sprite files and, in overlay mode, the Hyprland Lua API. `deploy.py` stages a copy under the XDG data directory, installs the command, Linux desktop entry or macOS app bundle, and optional login entry, and keeps the previous copy until configuration reload succeeds. `integration.py` manages the Lua block and optional agent hooks.

The installed copy includes the application, runtime assets, helper scripts and uninstaller. The checkout, sprite source pack and maintainer tooling are unnecessary at runtime. Uninstall preserves user state and backups.

## Windows

`orbit.pyw` starts the same application under `pythonw.exe` from MSYS2 UCRT64. It has no console, so output goes to `orbit.log` in the state folder. `host.py` holds what both builds share: the state folder (`%LOCALAPPDATA%\Orbit\state` on Windows), hidden console windows for helper processes, and agent CLI lookup. npm installs agent CLIs as `.cmd` files, and cmd.exe would parse a prompt passed to one, so Orbit runs the script behind it directly.

- `overlay_windows.py` replaces the layer surface with a topmost window over the monitor's work area. Windows can't pass clicks through part of a window to another app, so Orbit turns click-through on whenever the cursor leaves the pet and its controls.
- `shell_windows.py` provides the single-instance mutex, the tray icon and the Win + Y hotkey. A second launch reaches the running copy over a loopback connection whose port and token are in `control.json`.
- `music_windows.py` reads Windows media sessions through `media.ps1`, a PowerShell helper that exits when Orbit closes its input.
- `terminal_windows.py` opens Windows Terminal beside the toolbar.
- `scripts/install_windows.py` stages the copy in `%LOCALAPPDATA%\Orbit\app` and creates the Start menu and Startup shortcuts in the folders the shell reports. It writes them with the shell's link object, because WScript.Shell can't save names outside the ANSI code page. It starts Orbit through the Start menu shortcut, so Orbit doesn't inherit the MSYS2 shell's trimmed PATH. Windows can't replace a folder that is in use, so the installer refuses to run while Orbit is open.
