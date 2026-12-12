"""
Retro Date Stamp Font & Color Patcher for JT5295 / AX3295B.

Patches the camera's built-in hardware MJPEG OSD watermark font bitmaps:
  - Large font (font_id=3, HD photos/video >640px): pointer table @ 0x02085A94 (25x64 digits, 13x64/15x64 punct)
  - Small font (font_id=0, VGA <=640px):            pointer table @ 0x02085D84 (6x12 glyphs)
And the hardware MJPEG OSD Y/U/V color initialization @ 0x02032E04..0x02032E28.
"""
import struct

BASE_SDRAM = 0x02000000
FLASH_SDRAM_BASE = 0x002400

LARGE_FONT_TABLE_SDRAM = 0x02085A94
SMALL_FONT_TABLE_SDRAM = 0x02085D84
WM_COLOR_Y_SDRAM = 0x02032E04
WM_COLOR_U_SDRAM = 0x02032E14
WM_COLOR_V_SDRAM = 0x02032E20

DATE_STAMP_STYLES = {
    "stock": {
        "name": "Stock (Default White)",
        "desc": "Factory white sans-serif date imprint",
        "font": None,
        "yuv": None,
    },
    "film90s": {
        "name": "90s Film Quartz (Red-Orange LED)",
        "desc": "Classic Olympus Mju / Yashica T4 glowing orange-red 7-segment quartz date",
        "font": "seven_seg",
        "yuv": (148, 66, 228),
    },
    "vhs": {
        "name": "VHS / Hi8 Camcorder (Blocky VCR)",
        "desc": "1980s/90s Sony Handycam / Panasonic VHS blocky VCR monospace OSD",
        "font": "vhs_vcr",
        "yuv": (248, 128, 128),
    },
    "amber_quartz": {
        "name": "80s Amber Quartz (Warm Gold LED)",
        "desc": "Vintage 1980s amber-gold 7-segment LED quartz date imprint",
        "font": "seven_seg",
        "yuv": (186, 46, 168),
    },
}

# 7-segment bitmask: bit0=A(top), bit1=B(top-right), bit2=C(bot-right),
# bit3=D(bottom), bit4=E(bot-left), bit5=F(top-left), bit6=G(middle)
SEG7_MAP = {
    "0": 0b0111111,
    "1": 0b0000110,
    "2": 0b1011011,
    "3": 0b1001111,
    "4": 0b1100110,
    "5": 0b1101101,
    "6": 0b1111101,
    "7": 0b0000111,
    "8": 0b1111111,
    "9": 0b1101111,
}

# Classic chunky 5x7 VHS / Hi8 VCR monospace font
VHS_5X7 = {
    "0": ["01110", "11011", "11011", "11011", "11011", "11011", "01110"],
    "1": ["00110", "01110", "00110", "00110", "00110", "00110", "11111"],
    "2": ["11110", "00011", "00011", "01110", "11000", "11000", "11111"],
    "3": ["11110", "00011", "00011", "01110", "00011", "00011", "11110"],
    "4": ["11011", "11011", "11011", "11111", "00011", "00011", "00011"],
    "5": ["11111", "11000", "11110", "00011", "00011", "00011", "11110"],
    "6": ["01111", "11000", "11110", "11011", "11011", "11011", "01110"],
    "7": ["11111", "00011", "00110", "00110", "01100", "01100", "01100"],
    "8": ["01110", "11011", "11011", "01110", "11011", "11011", "01110"],
    "9": ["01110", "11011", "11011", "01111", "00011", "00011", "11110"],
    "/": ["00001", "00011", "00110", "00110", "01100", "11000", "10000"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    ":": ["00000", "00110", "00110", "00000", "00110", "00110", "00000"],
    " ": ["00000", "00000", "00000", "00000", "00000", "00000", "00000"],
}

# Small 6x12 7-segment bitmaps (rows 2..9 used, matching stock baseline)
SEG7_SMALL = {
    "0": ["011100", "100010", "100010", "100010", "000000", "100010", "100010", "011100"],
    "1": ["000000", "000100", "000100", "000100", "000000", "000100", "000100", "000000"],
    "2": ["011100", "000010", "000010", "011100", "100000", "100000", "100000", "011100"],
    "3": ["011100", "000010", "000010", "011100", "000010", "000010", "000010", "011100"],
    "4": ["000000", "100010", "100010", "011100", "000010", "000010", "000010", "000000"],
    "5": ["011100", "100000", "100000", "011100", "000010", "000010", "000010", "011100"],
    "6": ["011100", "100000", "100000", "011100", "100010", "100010", "100010", "011100"],
    "7": ["011100", "000010", "000010", "000010", "000000", "000010", "000010", "000000"],
    "8": ["011100", "100010", "100010", "011100", "100010", "100010", "100010", "011100"],
    "9": ["011100", "100010", "100010", "011100", "000010", "000010", "000010", "011100"],
    "/": ["000010", "000100", "000100", "001000", "001000", "010000", "010000", "100000"],
    "-": ["000000", "000000", "000000", "011100", "000000", "000000", "000000", "000000"],
    ":": ["000000", "001000", "001000", "000000", "000000", "001000", "001000", "000000"],
    " ": ["000000"] * 8,
}


def _pack_1bit(grid, w, h) -> bytes:
    stride = (w + 7) // 8
    out = bytearray(stride * h)
    for y in range(h):
        row = grid[y]
        for x in range(w):
            if row[x]:
                out[y * stride + (x >> 3)] |= (0x80 >> (x & 7))
    return bytes(out)


def _render_7seg_large(ch: str, w: int, h: int) -> bytes:
    """Renders authentic 90s film camera 7-segment LED glyph at (w x h) = (25x64) or (13x64)."""
    g = [[0] * w for _ in range(h)]

    def fill_hseg(x0, x1, y0, thick):
        for dy in range(thick):
            inset = abs(dy - thick // 2)
            for x in range(max(0, x0 + inset), min(w, x1 - inset)):
                if 0 <= y0 + dy < h:
                    g[y0 + dy][x] = 1

    def fill_vseg(x0, y0, y1, thick):
        for dx in range(thick):
            inset = abs(dx - thick // 2)
            for y in range(max(0, y0 + inset), min(h, y1 - inset)):
                if 0 <= x0 + dx < w:
                    g[y][x0 + dx] = 1

    if ch in SEG7_MAP:
        mask = SEG7_MAP[ch]
        t = 4  # crisp LED bar thickness
        # Vertical span y=12..54 (matches stock 64px vertical alignment)
        y_top, y_mid, y_bot = 12, 31, 50
        x_l, x_r = 2, w - 2 - t
        if mask & 0b0000001: fill_hseg(x_l + 2, x_r + t - 2, y_top, t)
        if mask & 0b0000010: fill_vseg(x_r, y_top + 2, y_mid + 1, t)
        if mask & 0b0000100: fill_vseg(x_r, y_mid + t - 1, y_bot + t - 2, t)
        if mask & 0b0001000: fill_hseg(x_l + 2, x_r + t - 2, y_bot, t)
        if mask & 0b0010000: fill_vseg(x_l, y_mid + t - 1, y_bot + t - 2, t)
        if mask & 0b0100000: fill_vseg(x_l, y_top + 2, y_mid + 1, t)
        if mask & 0b1000000: fill_hseg(x_l + 2, x_r + t - 2, y_mid, t)
    elif ch == ":":
        cx = w // 2
        for cy in (23, 42):
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    if 0 <= cy + dy < h and 0 <= cx + dx < w:
                        g[cy + dy][cx + dx] = 1
    elif ch == "/":
        for y in range(14, 52):
            x = int(w - 3 - ((y - 14) / 38.0) * (w - 6))
            for dx in range(-1, 2):
                if 0 <= x + dx < w:
                    g[y][x + dx] = 1
    elif ch == "-":
        fill_hseg(2, w - 2, 31, 4)

    return _pack_1bit(g, w, h)


def _render_vhs_large(ch: str, w: int, h: int) -> bytes:
    """Renders chunky 1980s/90s VHS/Hi8 camcorder VCR OSD glyph at (w x h)."""
    g = [[0] * w for _ in range(h)]
    pat = VHS_5X7.get(ch)
    if not pat:
        return _pack_1bit(g, w, h)

    # Scale 5x7 cleanly into (w x 42) centered vertically at y=11..53
    # For 25x64 digits: sx=4, sy=6 (20x42 centered with x_off=2); subtle 1px VCR scanline gap every 6px!
    if w >= 20:
        sx, sy, x0, y0 = 4, 6, (w - 20) // 2, 11
    else:
        sx, sy, x0, y0 = 2, 6, max(1, (w - 10) // 2), 11

    for ry, row in enumerate(pat):
        for rx, bit in enumerate(row):
            if bit == "1":
                for dy in range(sy - 1):  # 5px tall block + 1px crisp VCR scan-gap
                    for dx in range(sx):
                        yy, xx = y0 + ry * sy + dy, x0 + rx * sx + dx
                        if 0 <= yy < h and 0 <= xx < w:
                            g[yy][xx] = 1
    return _pack_1bit(g, w, h)


def _render_small(ch: str, font_kind: str, w: int, h: int) -> bytes:
    g = [[0] * w for _ in range(h)]
    if font_kind == "seven_seg":
        rows = SEG7_SMALL.get(ch, ["000000"] * 8)
        for ry, row in enumerate(rows):
            yy = 2 + ry
            if 0 <= yy < h:
                for rx, bit in enumerate(row[:w]):
                    if bit == "1":
                        g[yy][rx] = 1
    else:
        pat = VHS_5X7.get(ch)
        if pat:
            for ry, row in enumerate(pat):
                yy = 2 + ry
                if 0 <= yy < h:
                    for rx, bit in enumerate(row[:w]):
                        if bit == "1":
                            g[yy][rx] = 1
    return _pack_1bit(g, w, h)


def apply_date_stamp_style(raw: bytearray, style: str = "stock") -> None:
    """
    Patches the hardware MJPEG date watermark font bitmaps and YUV color in-place.
    """
    if style not in DATE_STAMP_STYLES:
        raise ValueError(f"Unknown date stamp style '{style}'. Choose from {list(DATE_STAMP_STYLES.keys())}.")
    cfg = DATE_STAMP_STYLES[style]
    if cfg["font"] is None and cfg["yuv"] is None:
        return

    def sdram_to_flash(addr: int) -> int:
        return (addr - BASE_SDRAM) + FLASH_SDRAM_BASE

    # 1. Patch YUV color @ 0x02032E04..0x02032E28
    if cfg["yuv"] is not None:
        y_val, u_val, v_val = cfg["yuv"]
        struct.pack_into("<I", raw, sdram_to_flash(WM_COLOR_Y_SDRAM), 0x9C600000 | (y_val & 0xFF))  # l.addi r3, r0, Y
        struct.pack_into("<I", raw, sdram_to_flash(WM_COLOR_U_SDRAM), 0x9C400000 | (u_val & 0xFF))  # l.addi r2, r0, U
        # Replace 0x02032E20..28 (movhi r3,0x208; ori r3,r3,0xBB1C; sw 0(r3),r2) with:
        #   l.addi r2, r0, V
        #   l.addi r3, r3, -4   (0x0208BB20 - 4 == 0x0208BB1C!)
        #   l.sw   0(r3), r2
        v_off = sdram_to_flash(WM_COLOR_V_SDRAM)
        struct.pack_into("<III", raw, v_off, 0x9C400000 | (v_val & 0xFF), 0x9C63FFFC, 0xD4031000)

    # 2. Patch Large (font_id=3) & Small (font_id=0) glyph bitmaps in-place
    font_kind = cfg["font"]
    if font_kind:
        chars = "0123456789/-: "
        for ch in chars:
            c = ord(ch)
            idx = (c - 32) if c <= 33 else (c - 33)

            # Large font (25x64 / 13x64 / 15x64)
            lptr = struct.unpack_from("<I", raw, sdram_to_flash(LARGE_FONT_TABLE_SDRAM + idx * 4))[0]
            lfoff = sdram_to_flash(lptr)
            lw, lh = raw[lfoff], raw[lfoff + 1]
            lbits = _render_7seg_large(ch, lw, lh) if font_kind == "seven_seg" else _render_vhs_large(ch, lw, lh)
            raw[lfoff + 2 : lfoff + 2 + len(lbits)] = lbits

            # Small font (6x12)
            sptr = struct.unpack_from("<I", raw, sdram_to_flash(SMALL_FONT_TABLE_SDRAM + idx * 4))[0]
            sfoff = sdram_to_flash(sptr)
            sw, sh = raw[sfoff], raw[sfoff + 1]
            sbits = _render_small(ch, font_kind, sw, sh)
            raw[sfoff + 2 : sfoff + 2 + len(sbits)] = sbits
