# Controller Overlay

A Windows overlay that shows input from a connected game controller while you
play. It displays button presses, trigger movement, and stick direction.

**This release focuses mainly on PS5.** PS4 and Xbox layouts are available, but
their artwork and customization are less complete.

## Requirements

- Windows
- Python 3.11 or newer
- A connected controller

## Run it

Install the required packages:

```powershell
py -m pip install -r requirements.txt
```

Then double-click `run_overlay.bat`, or launch the app from PowerShell:

```powershell
pyw overlay.py
```

Use Borderless or Windowed mode in your game so the overlay can stay visible.

## Controls and settings

- Right-click the overlay to open its menu.
- Drag it to move; use the scroll wheel to resize.
- Choose a controller layout and design in the menu.
- **Original controller colors** shows the artwork without custom shell tints.
  Turn it off to choose primary and secondary colors.
- Adjust opacity and button-feedback strength in the menu.
- Settings are saved to `%LOCALAPPDATA%\ControllerOverlay\settings.json`.

To start in click-through mode:

```powershell
py overlay.py --lock
```

When using click-through mode, stop the app with `Ctrl+C` in the terminal.

## Controller artwork

The PS5 controller is assembled from separate body, stick, trigger, and button
assets. The stick caps move with the analog sticks, and button feedback is
drawn separately from shell colors. The PS5 designs include the original
controller and a custom nameplate.

If you change controller artwork or layout, rebuild the generated assets with:

```powershell
py tools/build_controller_parts.py
```

To rebuild PS5 assets only:

```powershell
py tools/build_controller_parts.py --model ps5
```
