![Ultimate Ninja Explorer](docs/banner.png)

# Ultimate Ninja Explorer

Opens the ISO of the Naruto *Ultimate Ninja* games of PS2 and PSP: models, animations, cutscenes, textures and sounds.
It can also change files and write a new ISO.

| Game | Files | Read | Save |
|---|---|---|---|
| Ultimate Ninja 1 (PS2) | `.BIN` + `BINLIST.TXT` | yes | yes |
| Ultimate Ninja 2, 3, 4, 5 and Accel (PS2) | `.CVM` (CRI ROFS) + `GZLIST.TXT` | yes | yes |
| Ultimate Ninja Heroes 1 and 2 (PSP) | encrypted `naruto.dat` | yes | yes |
| Ultimate Ninja Heroes 3 (PSP) | `data.cpk` | yes | yes |
| Ultimate Ninja Impact, Legends: Akatsuki Rising (PSP) | `0000.BIN`... | yes | no |

Tested with Ultimate Ninja 1 (USA), 5 (Europe), Accel 2 (Japan), Heroes 2 and 3 (USA), Impact and Akatsuki Rising.
Ultimate Ninja 2, 3, 4 and Heroes 1 should use the same formats, but no image of them was available to try. The new images
were checked by opening them again and comparing the files, not by running them in an emulator.

## Use

Run `run.bat` (Python 3.10 or newer; numpy and pillow are installed the first time) and open an ISO. A loose `.CVM`, `.DAT`,
`.CPK` or `.AFS` also works. No other program is needed: all the sounds and movies are decoded by this one.

* **CCS files** are shown with the other files that they need: a cutscene opens with its characters and effects.
  *Game camera* follows the camera of the scene, in the shape of the screen of the console (4:3 on PS2, 16:9 on PSP, known by
  the serial of the disc); the list next to it changes it to 4:3, 16:9 or the whole window. *Opponent* is who gets hit: at first
  the *Dummy*, a body of blocks that is the same in all the games (`une/dummy.py`, the simplest shadow of a person that they
  have, made as long as each bone), or any character.
  An attack with camera plays whole: the character, the one that is hit, the effects and the camera, whichever part is chosen.
  In Ultimate Ninja 5 (Europe) and Accel 2 (Japan), and only in them, the scripts of `STRMCMN.CCS` are followed: the extra
  files, the palettes, the textures that change and the objects in negative of each ultimate attack, and the things that hang
  from an opponent (the gourd of Gaara, swords, wings...). The Dummy has none of these. Not applied: the
  scenes that the game uses in place of others against some characters.
  Each ultimate attack also has two scripts of its own, that are followed too. `BIN_damoffs` moves the opponent in each part of
  the scene as its size needs (not the Dummy, that has no place in the list). `BIN_strfilter` is what the game draws over the
  picture: flashes, borders and fades, glow, change of tone, and the fog. They are seen with the game camera, and
  *Screen effects* turns them off. They are not in the exported files.
  *Colors* changes the costume, also in the ultimate attacks of those two games. *Cel shade* and *Outline* draw the models as the game does: the shadow ramp, its strength, the
  light and the width of the line come from the scene, and out of a scene they are the ones of the fights of Ultimate Ninja 5,
  with a light that follows the camera. While an animation is chosen, only the objects that it uses are shown; the others are
  gray in the list of meshes, and a click there brings them back. A stage opens without animation, complete. Right click, *Show raw data*, lists what is inside.
* **Export**: GLB with animations, PNG, WAV or the original files.
* **Change**: right click a file, a texture inside a CCS file or a voice (AHX, ADX, AT3), also inside an `.AFS`, or a sound of
  `SNDDATA.BIN`, and choose *Replace*, or use *Import WAV...* in the page of the sound.
  A WAV is converted to the format, rate and channels of the sound that it replaces. A music that repeats uses the loop marks of the
  WAV (`smpl` chunk), or repeats all of it. In the games with `.CVM` files can also
  be added and removed. *Save ISO as...* writes a new image, the open one is never touched.
* **Sound effects** (`SNDDATA.BIN`, PS2): every bank with its samples, and in Ultimate Ninja 1 the music, that is played with the
  instruments of its bank (without the reverb of the console). It is exported as WAV or MIDI, and a MIDI file can be imported.
* **Movies** (`.PSS` of PS2, `.PMF` of PSP): player with a time line, *Export MP4*, *Export WAV* and *Import video*, that converts
  any video (MP4, MKV, AVI...) to the size, frame rate and bit rate of the original, with black bands when the shape is not the same.
  The sound of the new video comes with it (with several languages, the first sound of the file goes to the first track, and so on);
  when it has none, the movie keeps the one that it had. *Import sound* changes only the sound, from a WAV, MP3, MP4, `.at3`...
  In the PMF that have two videos, each one with its sound, only the chosen one changes. H.264 is encoded with the encoder of Windows.
* **Decrypt executable**: right click `EBOOT.BIN`.

## What is updated when saving

* `GZLIST.TXT` / `BINLIST.TXT`, inside the `.CVM` or on the disc: sizes, positions and number of files.
* `.CVM`: header, table of contents and its encryption. Only the volume descriptor and the folders are encrypted, that is what
  the games decrypt; `cvm_tool` also scrambles the files that are between them.
* `SNDDATA.BIN`: the executable has a table with the position and the sizes of each sound bank, and it changes with the file.
  A bank can grow, but the ones that are used together share the 2 MB of sound memory of the console. The program knows which
  ones are loaded together in Ultimate Ninja 1 (USA), 5 (Europe) and Accel 2 (Japan), shows the memory of the worst case in the
  page of each bank, and warns when it does not fit. In the other games it cannot check it.
* `naruto.dat`: all the packs that have a copy of the file, the index and the copy of the index in the executable. The
  executable is written **without encryption**, so the new ISO needs an emulator or custom firmware.
* ISO 9660 and UDF tables of the disc.

## Code

`une/`: `iso`, `containers`, `codecs`, `lists` (containers), `encoders`, `soundbanks`, `soundmemory` (sound), `movies`, `player` (movies), `psp` (executables), `game` (changes and saving), `ccs`, `scene`, `ultimate`
(CyberConnect2 files), `tree`, `app` (window). `impact/` comes from Naruto Impact Explorer. `native/` has the C code of
`codecs.dll`; without it everything still works, only slower, and Heroes 3 files are saved without compression.
`atrac3p.dll` is the ATRAC3+ encoder (`native/atrac3p.c`, LGPL 2.1 or later: its tables come from the decoder of FFmpeg).
`une/ffmpeg/` has FFmpeg 7.1 (LGPL 2.1, not changed, from [ffmpeg-msvc-prebuilt](https://github.com/System233/ffmpeg-msvc-prebuilt))
and `movie.dll`, made from `native/movie.c`.

Tests, all with the path of an ISO: `check_containers.py`, `check_codecs.py`, `check_scenes.py`, `ui_smoke.py`, `ui_commands.py`, `ui_voices.py`, `check_encoders.py`, `check_soundbanks.py`, `ui_sounds.py`, `check_movies.py`, `ui_movies.py`, `check_at3.py`, `ui_at3.py`, `check_opponents.py`, `check_ultimates.py`, `check_effects.py`, `ui_effects.py`.

## Thanks

CCSFileExplorerWV (zeroKilo), cvm_tool (JayFoxRox), CriPakTools (esperknight), Puyo Tools (nickworonekin), SCEIVag-Pack (MiguelQueiroz010), VGMTrans, pl_mpeg (phoboslab), FFmpeg, PPSSPP and the people who studied these formats.
License: GPL-3.0. No files of the games are included. The body of the *Dummy* is a simplified shape taken from Ultimate Ninja 5,
and the drawing of Naruto in the icon and the banner is not covered by the license: Naruto belongs to its owners.
This is a fan project, not related to Bandai Namco or CyberConnect2.
