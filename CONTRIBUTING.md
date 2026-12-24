# Contributing

Use Linux with a Hyprland Lua session and the dependencies in the [installation guide](README.md#install). Run Orbit directly from the checkout with `./start.sh`. Quit any installed instance from the tray first. A second launch toggles the existing pet.

On Windows, install the packages in the [Windows guide](README.md#windows) and run `python orbit.pyw` from the MSYS2 UCRT64 shell in the checkout. Output appears in that shell instead of `orbit.log`.

## Checks

```sh
python3 install.py --check
python3 -m unittest discover -s tests -p '*_test.py'
python3 tests/ui/notes_gtk.py
python3 tests/ui/usage_gtk.py
dbus-run-session -- python3 tests/ui/music_gtk.py
git diff --check
```

On Windows, also run `python install.py --check` with MSYS2 UCRT64 Python. The unit tests simulate the Windows branches, so they also run on Linux.

The installer tests run in temporary homes with a simulated compositor. The UI tests need a GTK display. For manual checks, verify click-through transparency, toolbar visibility, pinned panels while dragging, usage selection, notes, settings and terminal session continuity. On Windows, also check that Orbit has no taskbar button and doesn't take focus from other apps, and test the tray menu, Win + Y on each monitor, the Music panel and the Terminal button.

Keep personal data, credentials, logs, installation manifests and the original sprite download out of commits. Keep upstream licenses and attribution with bundled assets. See [sprite sources](assets/library/SOURCES.md) for the optional artwork tools.

Describe the change and its verification in your pull request.
