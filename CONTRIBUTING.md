# Contributing

Use Linux with a Hyprland Lua session and the dependencies in the [installation guide](README.md#install). Run Orbit directly from the checkout with `./start.sh`. Quit any installed instance from the tray first. A second launch toggles the existing pet.

## Checks

```sh
python3 install.py --check
python3 -m unittest discover -s tests -p '*_test.py'
python3 tests/ui/notes_gtk.py
python3 tests/ui/usage_gtk.py
dbus-run-session -- python3 tests/ui/music_gtk.py
git diff --check
```

The installer tests run in temporary homes with a simulated compositor. The UI tests need a GTK display. For manual checks, verify click-through transparency, toolbar visibility, pinned panels while dragging, usage selection, notes, settings and terminal session continuity.

Keep personal data, credentials, logs, installation manifests and the original sprite download out of commits. Keep upstream licenses and attribution with bundled assets. See [sprite sources](assets/library/SOURCES.md) for the optional artwork tools.

Describe the change and its verification in your pull request.
