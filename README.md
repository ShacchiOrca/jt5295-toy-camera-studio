# Toy Camera Studio — JT5295 / AX3295B (25Q16 2 MiB) Web SDK

Custom firmware builder, live filter studio, boot logo & overlay manager, and retro date-stamp font editor for JT5295 / AX3295B 2 MiB toy cameras.

## Quick Start
1. Install Python 3.9+ (standard library only — zero pip dependencies!).
2. Place your stock 2 MiB `.Bin` firmware dump in this folder.
3. Run `Launch_Toy_Camera_Studio.bat` (or `python web_sdk.py`).
4. Open http://127.0.0.1:8765 in your browser.
5. Select filters (Kodak Portra 400, Gold 200, Fuji Superia, 90s/2000s CCD, Game Boy Camera, Game Boy Color, PlayStation 1, VHS, Liminal, Vaporwave, Synthwave, Cyberpunk, etc.), customize boot logo/overlays/date font, and click **Build Firmware**.
6. Copy `out/DestBin.bin` to your MicroSD card root to flash!
