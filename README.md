# hackathon_repo
Entry for competitions
# KeyForge

A simple, dark-themed key remapper for Windows. Remap any key, swap keys, disable keys,
map to media keys, manage profiles, and identify the keyboards connected to your PC.

## Features
- Visual keyboard (main block, navigation keys, numpad). Click a key, then press its new function
- Press-to-detect for keys not on the map (F13-F24, media keys, etc.)
- Swap, disable, reset; map to media and special keys
- **Tap / Hold**: one key, two jobs (e.g. tap Caps Lock = Esc, hold = Ctrl). Adjustable threshold; pressing another key while holding also counts as a hold
- **Macros**: a small script per key, optionally repeating while the key is held
- **Macro recorder**: click Record, type your keys, click Stop and the script is written for you
- **Layers**: hold a layer key (e.g. Caps Lock) to turn on up to 3 extra layers of remaps, with an optional tap action
- Left/right modifiers and numpad Enter are treated as separate keys
- Keyboard detection: name, manufacturer, VID:PID, connection type, layout
- Key inspector (scan code, extended flag, virtual-key)
- Profiles with import/export (stored in `%APPDATA%\KeyForge`)
- Start with Windows, optional system-tray mode, admin relaunch
- Built-in **Tutorial** tab (opens on first launch) covering every feature
- Panic hotkey: **Ctrl+Alt+Shift+F12** pauses all remapping

## Macro syntax
One command per line:
```
key ctrl+shift+t     press a key or combination
type Hello world     type text (any character, incl. emoji)
wait 250             pause in milliseconds (0-10000)
click left           mouse click: left / right / middle
# note               comment
```
Limits: 200 steps per macro, 500 characters per `type`. Key names are things like `ctrl`, `shift`, `alt`,
`win`, `enter`, `esc`, `tab`, `f1`-`f24`, `up`, `pgdn`, `a`-`z`, `volume up`, `play pause`.
Macros stop immediately if you press the panic hotkey. Importing a profile that contains macros asks for confirmation.

## Layers
1. Pick the **Base** tab, select a key (say Caps Lock), click **Layer key...**, choose Layer 1 and optionally a tap action (e.g. Esc).
2. Switch to the **Layer 1** tab and remap keys as usual, e.g. I/J/K/L to the arrow keys.
3. Hold Caps Lock and press I/J/K/L to get the arrows; a quick tap of Caps Lock still gives Esc.

Keys you don't set in a layer behave as they do on the base layer. Layer keys can only live on the Base layer.

## Recording a macro
Open **Macro...**, click **Record keys**, type what you want, then click **Stop**. While recording, keys are captured but
*not* sent to other apps. Plain typing becomes a `type` line, shortcuts become `key` lines, and pauses become `wait` lines
(untick *Include pauses* to skip them). Review and edit the script before saving. Mouse clicks aren't recorded; add
`click left` lines by hand.

## Run from source
```
pip install -r requirements.txt
python keyforge.py
```

## Build the .exe
```
pip install pyinstaller
pyinstaller --noconsole --onefile --name KeyForge --collect-all customtkinter keyforge.py
```
Pushing a version tag (e.g. `v1.0.0`) builds the exe on GitHub Actions and attaches it to a Release.

## Limitations
- Ctrl+Alt+Del and Win+L can't be remapped (handled by Windows)
- Laptop Fn keys and firmware layers are usually invisible to Windows
- To affect apps running as administrator, run KeyForge as administrator too
- Some anti-cheat systems block or flag software that injects keys
- Unsigned exes can trigger SmartScreen / antivirus false positives

## How it works
A global low-level keyboard hook (`WH_KEYBOARD_LL`) intercepts keys by scan code, swallows the
original, and injects the replacement with `SendInput`. Injected events are tagged so they are never
remapped twice. No data leaves your PC.

## Tests
The key-handling logic is tested with the Windows APIs stubbed out, so it runs anywhere:
```
python tests/test_logic.py
```

## Roadmap
Per-app profiles, per-device remaps, toggle/one-shot layers, mouse recording in macros, installer.

## License
MIT