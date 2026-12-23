# Bundled sprite attribution

Beatrice by legeling, from https://github.com/legeling/awesome-codex-pet/tree/main/pets/beatrice--legeling. MIT license retained in `../beatrice-legeling/original/LICENSE`. Animation strips are cropped from the original sheet.

Hornet is from Hollow Knight: Silksong by Team Cherry, via the [Ilves15 sprite pack](https://ilves15.itch.io/hollow-knight-silksong-sprites). Team Cherry owns the art. The assets are included for fan use and have no open license.

The [flea marker](../flea/) uses Team Cherry’s Hollow Knight: Silksong artwork. The existing animation was extracted using [Yuki’s Caravan Troupe Flea animation metadata](https://drive.google.com/file/d/17NqXVzjUELwQXbRyLZlMVIPH67dDnW0Z/view). Orbit includes the ready-to-use WebP and a static PNG fallback.

Other personal pets with unspecified licenses are not bundled. Upload your own sheets in Settings.

## Rebuilding The Knight

Team Cherry owns the Hollow Knight artwork. The supplied `The Knight (Ghost)` playable character archive contains the original transparent frames under `the_knight/`. Keep the source ZIP local. Orbit only needs the eight packed sheets in `assets/knight/`.

With Pillow installed, run the following from the project root to rebuild the sheets and named clips in `pets.json`. The builder retains the shared frame origin so the cloak, nail and wings can move independently of the feet.

```sh
python3 scripts/build-knight.py "PC _ Computer - Hollow Knight - Playable Characters - The Knight (Ghost).zip"
```

## Rebuilding Hornet

Orbit ships the eight ready-to-use sheets. The full source archive stays local and is excluded from Git and the installer. To rebuild, extract `DefaultHornetAtlases/` from Ilves15’s `Sprite.zip` (itch.io upload 16624152) under `assets/hornet/original/`, dropping the outer `Sprite/` folder.

Archive SHA-256 is `12b37eb03ceaa33af9dd1e755b85159d18da9b04c2ffbd62216b302055f368b6`.

All eight sheets use Hornet poses from `Knight/atlas0.png` through `atlas3.png`. Each cell measures 512 × 280 pixels. [Yuki’s Silksong GODump](https://drive.google.com/file/d/1nWx-9GXGDHMk6VeMG6zVbGdv0_d6oCbv/view) provides frame coordinates and ordering in `Knight/0.Atlases/SpriteInfo.json`. Extract that file from `Knight.zip` to rebuild the sheets. [hornet-effects.cjs](../../scripts/hornet-effects.cjs) draws the waiting dots, warning symbol and sleep indicator directly onto the generated cells.

The script packs each distinct pose once per sheet and writes the named clips to [pets.json](pets.json). Each clip lists zero-based cell indices in playback order. Repeating an index holds a pose for another tick. Edit the sequences in [build-hornet.cjs](../../scripts/build-hornet.cjs) and regenerate the PNGs and manifest together.

From the repository root, run the following commands with the path to the extracted JSON. Only the optional build script needs `pngjs` and `@napi-rs/canvas`. Orbit loads the generated sheets directly.

```sh
deps=$(mktemp -d)
npm install --prefix "$deps" pngjs@7 @napi-rs/canvas@1.2.1
NODE_PATH="$deps/node_modules" node scripts/build-hornet.cjs /path/to/SpriteInfo.json
```
