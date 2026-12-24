# Architecture

Orbit runs as one GTK 4 application on Hyprland. The launcher preloads the layer-shell library before Wayland initializes. GTK registers the application as `foundation.orbit.AgentPet` on the session bus. Launching it again toggles the existing window.

## Application

- `src/orbit/app.py` handles application actions, the tray and the local summon socket. `window.py` places the pet and panels on a transparent Wayland surface. Its input region only includes visible controls and artwork.
- `sprite.py` renders the active clip and handles drag direction and travel speed. `settings.py` resolves the bundled sprite manifest in `assets/library/pets.json`. `settings_window.py` provides the preferences UI.
- `activity.py`, `store.py` and `notifications.py` track agent sessions and task cards. `tasks.py`, `desktop_ipc.py` and `scripts/threads.py` handle conversation discovery and messages.
- `usage.py` collects quota readings. `usage_panel.py` displays available limits and manages the collapsed meter selection.
- `notes.py` and the `note_*` modules handle the local notebook, Markdown previews and image attachments. `terminal.py` docks a persistent Kitty session per monitor.
- `paths.py` keeps personal data under the XDG state directory, separate from the installed application.

## Installation

The root Python commands invoke the corresponding scripts in `scripts/`. The installer checks the Python imports, GTK libraries, sprite files and the Hyprland Lua API. `deploy.py` stages a copy under the XDG data directory, installs the command and desktop entry, and keeps the previous copy until configuration reload succeeds. `integration.py` manages the Lua block and optional agent hooks.

The installed copy includes the application, runtime assets, helper scripts and uninstaller. The checkout, sprite source pack and maintainer tooling are unnecessary at runtime. Uninstall preserves user state and backups.
