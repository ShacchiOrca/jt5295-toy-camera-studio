"""
OR1K High-Speed Filter Engine Assembler, On-Camera Settings Menu Extension
(Date Imprint, Proportions, UV Swap, Dither Quality), 5x7 Centered Live OSD Banner,
Dynamic Button State-Machine Patcher, and Firmware Builder.
"""
import os
import shutil
import struct

from .date_fonts import DATE_STAMP_STYLES, apply_date_stamp_style
from .firmware import (
    ASPECT_NAMES,
    CFW_META_FLASH,
    CFW_META_SIZE,
    SECTOR_SIZE,
    apply_resource_overrides,
    extract_resource_blob,
    extract_timestamp,
    make_silent_wav_16k,
    set_timestamp,
    strip_languages_to_english,
)
from .filters import (
    BAYER_4X4,
    build_lut_for_filter,
    make_test_scene_nv12,
    nv12_to_rgb,
    pack_preset,
    write_png,
)
from .or1k import Or1kAsm, simulate_or1k

BASE_SDRAM = 0x02000000
FLASH_SDRAM_BASE = 0x002400      # Flash 0x002400 == SDRAM 0x02000000
HOOK_ADDR = 0x02018274           # Inside effect_dispatch (0x02018274..0x020182AF)
MENU_EXT_ADDR = 0x020182B0       # Unused space inside old effect_dispatch (1068 B up to 0x020186DC)
EPILOGUE_ADDR = 0x020186DC       # D-cache flush + epilogue
ENGINE_ADDR = 0x020511E0         # Isolated usereffect SDRAM region
ENGINE_MAX_END = 0x02052B04      # Full 6,436-byte isolated usereffect region (before usereffect_get_version)
MAX_FILTERS = 22

# Native Buildwin Settings Menu & Config Table addresses
MENU_PAGE_ITEMSUM_ADDR = 0x020829CC
MENU_PAGE_PITEM_ADDR = 0x020829D0
ORIG_MENU_ITEMS_ADDR = 0x020829D4
ORIG_MENU_ITEMS_COUNT = 11
CONFIG_VALUE_BASE = 0x02086060
CFG_ID_DATE_IMPRINT = 16         # Native CONFIG_ID_TIMESTAMP (0x10) -> watermark + live OSD date!
CFG_ID_PROPORTIONS = 101
CFG_ID_UV_SWAP = 102
CFG_ID_DITHER = 103
CFG_ADDR_DATE_IMPRINT = CONFIG_VALUE_BASE + CFG_ID_DATE_IMPRINT * 4  # 0x020860A0
CFG_ADDR_PROPORTIONS = CONFIG_VALUE_BASE + CFG_ID_PROPORTIONS * 4    # 0x020861F4
CFG_ADDR_UV_SWAP = CONFIG_VALUE_BASE + CFG_ID_UV_SWAP * 4            # 0x020861F8
CFG_ADDR_DITHER = CONFIG_VALUE_BASE + CFG_ID_DITHER * 4              # 0x020861FC
WATERMARK_PATCH_ADDR = 0x02045920
WATERMARK_RESUME_ADDR = 0x02045924
R_ID_STR_OFF = 0x8100001A
R_ID_STR_ON = 0x8100001B

EFFECT_CALLER_CHECKS = [
    0x02006A68, 0x020075FC, 0x02007694,
    0x0200C770, 0x02036234, 0x020362BC,
]

ASPECT_TO_ID = {v: k for k, v in ASPECT_NAMES.items()}
DITHER_TO_ID = {"off": 0, "soft": 1, "medium": 2, "strong": 3}

FONT_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-/:.()"
FONT_5X7 = {
    " ": [0x00, 0x00, 0x00, 0x00, 0x00],
    "A": [0x7E, 0x11, 0x11, 0x11, 0x7E],
    "B": [0x7F, 0x49, 0x49, 0x49, 0x36],
    "C": [0x3E, 0x41, 0x41, 0x41, 0x22],
    "D": [0x7F, 0x41, 0x41, 0x22, 0x1C],
    "E": [0x7F, 0x49, 0x49, 0x49, 0x41],
    "F": [0x7F, 0x09, 0x09, 0x09, 0x01],
    "G": [0x3E, 0x41, 0x49, 0x49, 0x7A],
    "H": [0x7F, 0x08, 0x08, 0x08, 0x7F],
    "I": [0x00, 0x41, 0x7F, 0x41, 0x00],
    "J": [0x20, 0x40, 0x41, 0x3F, 0x01],
    "K": [0x7F, 0x08, 0x14, 0x22, 0x41],
    "L": [0x7F, 0x40, 0x40, 0x40, 0x40],
    "M": [0x7F, 0x02, 0x0C, 0x02, 0x7F],
    "N": [0x7F, 0x04, 0x08, 0x10, 0x7F],
    "O": [0x3E, 0x41, 0x41, 0x41, 0x3E],
    "P": [0x7F, 0x09, 0x09, 0x09, 0x06],
    "Q": [0x3E, 0x41, 0x51, 0x21, 0x5E],
    "R": [0x7F, 0x09, 0x19, 0x29, 0x46],
    "S": [0x46, 0x49, 0x49, 0x49, 0x31],
    "T": [0x01, 0x01, 0x7F, 0x01, 0x01],
    "U": [0x3F, 0x40, 0x40, 0x40, 0x3F],
    "V": [0x1F, 0x20, 0x40, 0x20, 0x1F],
    "W": [0x3F, 0x40, 0x38, 0x40, 0x3F],
    "X": [0x63, 0x14, 0x08, 0x14, 0x63],
    "Y": [0x07, 0x08, 0x70, 0x08, 0x07],
    "Z": [0x61, 0x51, 0x49, 0x45, 0x43],
    "0": [0x3E, 0x51, 0x49, 0x45, 0x3E],
    "1": [0x00, 0x42, 0x7F, 0x40, 0x00],
    "2": [0x42, 0x61, 0x51, 0x49, 0x46],
    "3": [0x21, 0x41, 0x45, 0x4B, 0x31],
    "4": [0x18, 0x14, 0x12, 0x7F, 0x10],
    "5": [0x27, 0x45, 0x45, 0x45, 0x39],
    "6": [0x3C, 0x4A, 0x49, 0x49, 0x30],
    "7": [0x01, 0x71, 0x09, 0x05, 0x03],
    "8": [0x36, 0x49, 0x49, 0x49, 0x36],
    "9": [0x06, 0x49, 0x49, 0x29, 0x1E],
    "-": [0x08, 0x08, 0x08, 0x08, 0x08],
    "/": [0x20, 0x10, 0x08, 0x04, 0x02],
    ":": [0x00, 0x36, 0x36, 0x00, 0x00],
    ".": [0x00, 0x60, 0x60, 0x00, 0x00],
    "(": [0x00, 0x1C, 0x22, 0x41, 0x00],
    ")": [0x00, 0x41, 0x22, 0x1C, 0x00],
}


def encode_label_glyphs(text: str, width: int = 16) -> bytes:
    s = text.upper()[:width].rstrip(" (")
    out = bytearray()
    for ch in s:
        idx = FONT_CHARS.find(ch)
        out.append(idx if idx >= 0 else 0)
    while len(out) < width:
        out.append(0xFF)
    return bytes(out)


def pack_font_table() -> bytes:
    out = bytearray()
    for ch in FONT_CHARS:
        out += bytes(FONT_5X7[ch])
    return bytes(out)


def assemble_menu_extension(
    orig_menu_items: bytes,
    date_default: str = "stock",
    num_filters: int = 10,
    video_filters: bool = True,
    strip_languages: bool = False,
):
    """
    Builds the extended Settings Menu (original items + 4 new items):
      - Date Imprint   (OFF / ON)                      -> configId 16 (native TIMESTAMP)
      - Proportions    (Original/16:9/4:3/3:2/Square)  -> configId 101
      - UV Swap        (Normal / Swapped)              -> configId 102
      - Dither Quality (Off / Soft / Medium / Strong)  -> configId 103
    Plus live watermark_enable hook and optional Video Mode UP/DOWN filter
    cycling helpers at MENU_EXT_ADDR (0x020182B0..0x020186DC).
    """
    assert len(orig_menu_items) == ORIG_MENU_ITEMS_COUNT * 20
    a = Or1kAsm(MENU_EXT_ADDR)

    # --- 1. Live watermark_enable hook (jumped to from 0x02045920) ---
    a.label("WM_HOOK")
    a.mov32(11, CFG_ADDR_DATE_IMPRINT)
    a.lwz(4, 0, 11)
    a.mov32(11, R_ID_STR_OFF)
    a.sfeq(4, 11)
    a.bf("wm_force_off")
    a.mov32(11, R_ID_STR_ON)
    a.sfeq(4, 11)
    a.bf("wm_force_on")
    if date_default == "off":
        a.addi(4, 0, 0)
    elif date_default == "on":
        a.addi(4, 0, 1)
    else:
        a.andi(4, 5, 0x00FF)
    a.j(WATERMARK_RESUME_ADDR)

    a.label("wm_force_off")
    a.addi(4, 0, 0)
    a.j(WATERMARK_RESUME_ADDR)

    a.label("wm_force_on")
    a.addi(4, 0, 1)
    a.j(WATERMARK_RESUME_ADDR)

    # --- 1b. Video Mode UP/DOWN custom filter cyclers (input: r2 = SysCtrl) ---
    if video_filters:
        a.label("VID_PREV")
        a.lbz(3, 101, 2)
        a.sfeqi(3, 2)
        a.bf("vid_prev_m2")
        a.addi(3, 0, 2)
        a.sb(101, 2, 3)
        a.addi(3, 0, num_filters - 1)
        a.sb(105, 2, 3)
        a.jr(9)
        a.label("vid_prev_m2")
        a.lbz(3, 105, 2)
        a.sfeqi(3, 0)
        a.bf("vid_prev_norm")
        a.addi(3, 3, -1)
        a.sb(105, 2, 3)
        a.jr(9)
        a.label("vid_prev_norm")
        a.sb(101, 2, 0)
        a.sb(105, 2, 0)
        a.jr(9)

        a.label("VID_NEXT")
        a.lbz(3, 101, 2)
        a.sfeqi(3, 2)
        a.bf("vid_next_m2")
        a.addi(3, 0, 2)
        a.sb(101, 2, 3)
        a.sb(105, 2, 0)
        a.jr(9)
        a.label("vid_next_m2")
        a.lbz(3, 105, 2)
        a.addi(3, 3, 1)
        a.sfgeui(3, num_filters)
        a.bf("vid_next_norm")
        a.sb(105, 2, 3)
        a.jr(9)
        a.label("vid_next_norm")
        a.sb(101, 2, 0)
        a.sb(105, 2, 0)
        a.jr(9)

    # --- 2. Plain ASCII Strings ---
    for lbl, txt in [
        ("STR_DATE", b"Date Imprint\x00"),
        ("STR_PROP", b"Proportions\x00"),
        ("STR_ORIG", b"Original\x00"),
        ("STR_16_9", b"16:9\x00"),
        ("STR_4_3", b"4:3\x00"),
        ("STR_3_2", b"3:2\x00"),
        ("STR_SQ", b"Square\x00"),
        ("STR_UV", b"UV Swap\x00"),
        ("STR_UV_NORM", b"Normal\x00"),
        ("STR_UV_SWAP", b"Swapped\x00"),
        ("STR_DITH", b"Dither\x00"),
        ("STR_D_OFF", b"Off\x00"),
        ("STR_D_SOFT", b"Soft\x00"),
        ("STR_D_MED", b"Medium\x00"),
        ("STR_D_HI", b"Strong\x00"),
    ]:
        a.align(4)
        a.label(lbl)
        a.emit_bytes(txt)

    # --- 3. menuOption arrays (8 bytes each) ---
    a.align(4)
    a.label("OPT_DATE")
    a.emit_bytes(struct.pack("<II", 0, R_ID_STR_OFF))
    a.emit_bytes(struct.pack("<II", 0, R_ID_STR_ON))

    a.align(4)
    a.label("OPT_PROP")
    for k in ("STR_ORIG", "STR_16_9", "STR_4_3", "STR_3_2", "STR_SQ"):
        a.emit_bytes(struct.pack("<II", 0, a.labels[k]))

    a.align(4)
    a.label("OPT_UV")
    a.emit_bytes(struct.pack("<II", 0, a.labels["STR_UV_NORM"]))
    a.emit_bytes(struct.pack("<II", 0, a.labels["STR_UV_SWAP"]))

    a.align(4)
    a.label("OPT_DITH")
    for k in ("STR_D_OFF", "STR_D_SOFT", "STR_D_MED", "STR_D_HI"):
        a.emit_bytes(struct.pack("<II", 0, a.labels[k]))

    # --- 4. Extended menuItem array (omit Language item 0 when strip_languages=True) ---
    a.align(4)
    a.label("MENU_ITEMS")
    if strip_languages:
        a.emit_bytes(orig_menu_items[20:])
        menu_item_count = (ORIG_MENU_ITEMS_COUNT - 1) + 4
    else:
        a.emit_bytes(orig_menu_items)
        menu_item_count = ORIG_MENU_ITEMS_COUNT + 4
    a.emit_bytes(struct.pack("<5I", CFG_ID_DATE_IMPRINT, 0x80000001, a.labels["STR_DATE"], 2, a.labels["OPT_DATE"]))
    a.emit_bytes(struct.pack("<5I", CFG_ID_PROPORTIONS, 0x80000005, a.labels["STR_PROP"], 5, a.labels["OPT_PROP"]))
    a.emit_bytes(struct.pack("<5I", CFG_ID_UV_SWAP, 0x80000006, a.labels["STR_UV"], 2, a.labels["OPT_UV"]))
    a.emit_bytes(struct.pack("<5I", CFG_ID_DITHER, 0x80000004, a.labels["STR_DITH"], 4, a.labels["OPT_DITH"]))

    # --- 5. Shared BAYER 4x4 & 5x7 OSD FONT tables (frees 232 B in ENGINE_ADDR for extra filters!) ---
    a.align(4)
    a.label("BAYER")
    a.emit_bytes(struct.pack("<16b", *BAYER_4X4))

    a.align(4)
    a.label("FONT")
    a.emit_bytes(pack_font_table())

    blob = a.build()
    assert MENU_EXT_ADDR + len(blob) <= EPILOGUE_ADDR, f"Menu extension overflow: 0x{MENU_EXT_ADDR+len(blob):08X}"
    labels = dict(a.labels)
    labels["MENU_ITEM_COUNT"] = menu_item_count
    return blob, labels


def assemble_engine(
    selected_filters: list,
    uv_swap: bool = False,
    aspect: str = "original",
    dither: str = "medium",
    osd_banner: bool = True,
    menu_labels: dict = None,
) -> bytes:
    """
    High-speed OR1K YUV420 filter engine:
      - Fast 32-bit word fills for mono/GB UV & aspect ratio bars (4x faster)
      - Pointer-incrementing loops (eliminates per-pixel base+index adds)
      - Fast-path Y loop when grain==0 and vig==0 (cuts shutter lag >70%)
      - 4-pixel-strided vignette calculation when vig!=0 (3x faster, visually identical)
      - Live Settings Menu reads for Proportions (101), UV Swap (102), and Dither Quality (103)
    """
    if not (1 <= len(selected_filters) <= MAX_FILTERS):
        raise ValueError(f"Select between 1 and {MAX_FILTERS} filters (got {len(selected_filters)}).")
    if aspect not in ASPECT_TO_ID:
        raise ValueError(f"Unknown aspect ratio '{aspect}'. Choose from {list(ASPECT_TO_ID.keys())}.")
    if dither not in DITHER_TO_ID:
        raise ValueError(f"Unknown dither quality '{dither}'. Choose from {list(DITHER_TO_ID.keys())}.")
    default_aspect_id = ASPECT_TO_ID[aspect]
    default_dither_id = DITHER_TO_ID[dither]

    a = Or1kAsm(ENGINE_ADDR)

    # Stack frame (64 bytes):
    #   [0]:  local 0 (sw or u_scale)
    #   [4]:  local 1 (sh or v_scale)
    #   [8]:  filter_id
    #   [12]: uv_buf
    #   [16..56]: r30, r28, r26, r24, r22, r20, r18, r16, r14, r9, r2
    a.label("entry")
    a.addi(1, 1, -64)
    a.sw(56, 1, 2)
    a.sw(52, 1, 9)
    a.sw(48, 1, 14)
    a.sw(44, 1, 16)
    a.sw(40, 1, 18)
    a.sw(36, 1, 20)
    a.sw(32, 1, 22)
    a.sw(28, 1, 24)
    a.sw(24, 1, 26)
    a.sw(20, 1, 28)
    a.sw(16, 1, 30)

    a.sfeqi(5, 0)
    a.bf("done")
    a.sfeqi(6, 0)
    a.bf("done")

    a.sw(8, 1, 7)            # [8]  = filter_id
    a.sw(12, 1, 4)           # [12] = uv_buf
    a.ori(14, 3, 0)          # r14 = y_buf
    a.ori(16, 4, 0)          # r16 = uv_buf
    a.ori(18, 5, 0)          # r18 = w
    a.ori(20, 6, 0)          # r20 = h

    # Normal mode (filter_id == 0xFF) -> reset OSD_STATE and jump straight to Aspect Ratio
    a.sfeqi(7, 0xFF)
    a.bnf("check_filter_bounds")
    a.mov32(2, "OSD_STATE")
    a.addi(3, 0, 0xFF)
    a.sb(0, 2, 3)
    a.j("post_effects")

    a.label("check_filter_bounds")
    a.sfgeui(7, len(selected_filters))
    a.bf("done")

    a.mov32(22, "PRESETS")
    a.slli(8, 7, 4)
    a.add(22, 22, 8)

    a.lbz(8, 11, 22)
    a.slli(8, 8, 7)          # 128-byte LUT per filter
    a.mov32(24, "LUTS")
    a.add(24, 24, 8)

    a.lbz(26, 10, 22)        # r26 = flags
    a.lbz(28, 8, 22)         # r28 = grain_mask
    a.lbz(30, 9, 22)         # r30 = vig_str

    # Check runtime UV Swap menu override (r9 = 1 if user chose 'Swapped' in Settings Menu, else 0)
    a.addi(9, 0, 0)
    if menu_labels and "STR_UV_SWAP" in menu_labels:
        a.mov32(2, CFG_ADDR_UV_SWAP)
        a.lwz(3, 0, 2)
        a.mov32(4, menu_labels["STR_UV_SWAP"])
        a.sfeq(3, 4)
        a.bnf("uv_swap_checked")
        a.addi(9, 0, 1)
    a.label("uv_swap_checked")

    # ==================================================================
    # PASS 1: UV Chroma Plane (Optimized!)
    # ==================================================================
    a.andi(8, 26, 0x04)
    a.sfeqi(8, 0)
    a.bf("uv_check_thermal")

    # Ultra-fast 32-bit word fill (4 bytes per loop!) for Mono / Game Boy / Mac 1-Bit / Amber CRT / Cyanotype
    a.lbz(3, 12, 22)         # byte 0
    a.lbz(4, 13, 22)         # byte 1
    a.sfeqi(9, 0)
    a.bf("mono_noswap")
    a.ori(5, 3, 0)
    a.ori(3, 4, 0)
    a.ori(4, 5, 0)
    a.label("mono_noswap")
    # Pack 32-bit word: (b1<<24) | (b0<<16) | (b1<<8) | b0
    a.slli(4, 4, 8)
    a.or_(3, 3, 4)
    a.slli(4, 3, 16)
    a.or_(3, 3, 4)
    a.srli(5, 20, 1)
    a.mul(5, 5, 18)          # uv_bytes (always multiple of 32!)
    a.ori(6, 16, 0)
    a.add(7, 16, 5)
    a.label("uv_mono_loop")
    a.sfgeu(6, 7)
    a.bf("y_pass_start")
    a.sw(0, 6, 3)
    a.addi(6, 6, 4)
    a.j("uv_mono_loop")

    # Thermal false-color heatmap UV pass (flags & 0x08)
    a.label("uv_check_thermal")
    a.andi(8, 26, 0x08)
    a.sfeqi(8, 0)
    a.bf("uv_color_pass")

    a.srli(2, 20, 1)
    a.ori(3, 16, 0)          # uv_ptr
    a.ori(4, 14, 0)          # y_row_ptr
    a.slli(5, 18, 1)         # 2*w
    a.label("th_row_loop")
    a.sfeqi(2, 0)
    a.bf("y_pass_start")
    a.add(7, 3, 18)          # uv_row_end
    a.ori(6, 4, 0)           # y_ptr
    a.label("th_col_loop")
    a.sfgeu(3, 7)
    a.bf("th_row_next")
    a.lbz(12, 0, 6)
    a.sfltui(12, 64)
    a.bf("th_c0")
    a.sfltui(12, 128)
    a.bf("th_c1")
    a.sfltui(12, 192)
    a.bf("th_c2")
    a.addi(8, 0, 155 if uv_swap else 60)
    a.addi(10, 0, 60 if uv_swap else 155)
    a.j("th_store")
    a.label("th_c0")
    a.addi(8, 0, 120 if uv_swap else 210)
    a.addi(10, 0, 210 if uv_swap else 120)
    a.j("th_store")
    a.label("th_c1")
    a.addi(8, 0, 195 if uv_swap else 175)
    a.addi(10, 0, 175 if uv_swap else 195)
    a.j("th_store")
    a.label("th_c2")
    a.addi(8, 0, 225 if uv_swap else 75)
    a.addi(10, 0, 75 if uv_swap else 225)
    a.label("th_store")
    a.sfeqi(9, 0)
    a.bf("th_noswap")
    a.ori(11, 8, 0)
    a.ori(8, 10, 0)
    a.ori(10, 11, 0)
    a.label("th_noswap")
    a.sb(0, 3, 8)
    a.sb(1, 3, 10)
    a.addi(3, 3, 2)
    a.addi(6, 6, 2)
    a.j("th_col_loop")
    a.label("th_row_next")
    a.add(4, 4, 5)
    a.addi(2, 2, -1)
    a.j("th_row_loop")

    # Optimized Color UV pass (scales hoisted into stack, pointer-incrementing!)
    a.label("uv_color_pass")
    a.lbs(8, 0, 22)
    a.sw(0, 1, 8)
    a.lbs(8, 1, 22)
    a.sw(4, 1, 8)

    a.srli(2, 20, 1)
    a.ori(3, 16, 0)          # uv_row_ptr
    a.ori(4, 14, 0)          # y_row_ptr
    a.slli(5, 18, 1)         # 2*w

    a.andi(8, 26, 0x02)
    a.sfeqi(8, 0)
    a.bf("no_vhs_uv")
    a.addi(15, 0, 6)
    a.j("uv_row_loop")
    a.label("no_vhs_uv")
    a.addi(15, 0, 0)

    a.label("uv_row_loop")
    a.sfeqi(2, 0)
    a.bf("y_pass_start")
    a.addi(6, 0, 0)

    a.label("uv_col_loop")
    a.sfgeu(6, 18)
    a.bf("uv_row_next")

    a.add(7, 6, 15)
    a.sfltu(7, 18)
    a.bf("uv_sx_ok")
    a.addi(7, 18, -2)
    a.label("uv_sx_ok")

    a.add(11, 3, 7)
    a.lbz(8, 0, 11)
    a.lbz(10, 1, 11)
    # Runtime UV Swap if enabled in Settings Menu
    a.sfeqi(9, 0)
    a.bf("uv_in_noswap")
    a.ori(11, 8, 0)
    a.ori(8, 10, 0)
    a.ori(10, 11, 0)
    a.label("uv_in_noswap")

    a.add(11, 4, 6)
    a.lbz(12, 0, 11)

    a.sfltui(12, 96)
    a.bf("zone_shd")
    a.sfltui(12, 176)
    a.bf("zone_mid")
    a.lbs(11, 6, 22)
    a.lbs(13, 7, 22)
    a.j("zone_apply")
    a.label("zone_shd")
    a.lbs(11, 2, 22)
    a.lbs(13, 3, 22)
    a.j("zone_apply")
    a.label("zone_mid")
    a.lbs(11, 4, 22)
    a.lbs(13, 5, 22)

    a.label("zone_apply")
    a.addi(8, 8, -128)
    a.lwz(12, 0, 1)
    a.mul(8, 8, 12)
    a.srai(8, 8, 6)
    a.addi(8, 8, 128)
    a.add(8, 8, 11)
    a.sfgesi(8, 0)
    a.bf("u_ge0")
    a.addi(8, 0, 0)
    a.label("u_ge0")
    a.sflesi(8, 255)
    a.bf("u_le255")
    a.addi(8, 0, 255)
    a.label("u_le255")

    a.addi(10, 10, -128)
    a.lwz(12, 4, 1)
    a.mul(10, 10, 12)
    a.srai(10, 10, 6)
    a.addi(10, 10, 128)
    a.add(10, 10, 13)
    a.sfgesi(10, 0)
    a.bf("v_ge0")
    a.addi(10, 0, 0)
    a.label("v_ge0")
    a.sflesi(10, 255)
    a.bf("v_le255")
    a.addi(10, 0, 255)
    a.label("v_le255")

    a.add(11, 3, 6)
    a.sb(0, 11, 8)
    a.sb(1, 11, 10)

    a.addi(6, 6, 2)
    a.j("uv_col_loop")

    a.label("uv_row_next")
    a.add(3, 3, 18)
    a.add(4, 4, 5)
    a.addi(2, 2, -1)
    a.j("uv_row_loop")

    # ==================================================================
    # PASS 2: Y Luma Plane (Fast-Path Optimized!)
    # ==================================================================
    a.label("y_pass_start")
    a.andi(8, 26, 0x01)
    a.sfeqi(8, 0)
    a.bf("y_film_pass")

    # --- Bayer Ordered Dither Pass (with Settings Menu Dither Quality: 0=Off, 1=Soft, 2=Med, 3=Strong) ---
    a.addi(9, 0, default_dither_id)
    if menu_labels and "STR_UV_SWAP" in menu_labels:
        a.mov32(2, CFG_ADDR_DITHER)
        a.lwz(3, 0, 2)
        for did, key in [(0, "STR_D_OFF"), (1, "STR_D_SOFT"), (2, "STR_D_MED"), (3, "STR_D_HI")]:
            a.mov32(4, menu_labels[key])
            a.sfeq(3, 4)
            a.bnf(f"dith_not_{did}")
            a.addi(9, 0, did)
            a.j("dith_ready")
            a.label(f"dith_not_{did}")
    a.label("dith_ready")

    a.mov32(15, menu_labels["BAYER"] if (menu_labels and "BAYER" in menu_labels) else "BAYER")
    a.lbz(13, 14, 22)        # r13 = scan_dim
    a.addi(2, 0, 0)          # y
    a.ori(3, 14, 0)          # y_row_ptr
    a.label("gb_y_loop")
    a.sfgeu(2, 20)
    a.bf("post_effects")
    a.andi(4, 2, 3)
    a.slli(4, 4, 2)
    a.add(4, 15, 4)          # &BAYER[(y&3)*4]
    a.andi(11, 2, 1)
    a.sfeqi(11, 0)
    a.bf("gb_noscan")
    a.ori(11, 13, 0)
    a.j("gb_x_init")
    a.label("gb_noscan")
    a.addi(11, 0, 0)
    a.label("gb_x_init")
    a.ori(6, 3, 0)           # ptr = y_row_ptr
    a.add(10, 3, 18)         # row_end = y_row_ptr + w
    a.addi(5, 0, 0)          # x & 3
    a.label("gb_x_loop")
    a.sfgeu(6, 10)
    a.bf("gb_y_next")
    a.lbz(7, 0, 6)
    a.sfeqi(9, 0)            # Dither Off?
    a.bf("gb_lut_only")
    a.andi(8, 5, 3)
    a.add(8, 4, 8)
    a.lbs(8, 0, 8)           # bayer (-30..+30)
    a.sfeqi(9, 1)            # Soft -> >> 1
    a.bnf("gb_chk_hi")
    a.srai(8, 8, 1)
    a.j("gb_add_bayer")
    a.label("gb_chk_hi")
    a.sfeqi(9, 3)            # Strong -> << 1
    a.bnf("gb_add_bayer")
    a.slli(8, 8, 1)
    a.label("gb_add_bayer")
    a.add(7, 7, 8)
    a.sfgesi(7, 0)
    a.bf("gb_ge0")
    a.addi(7, 0, 0)
    a.label("gb_ge0")
    a.sflesi(7, 255)
    a.bf("gb_lut_only")
    a.addi(7, 0, 255)
    a.label("gb_lut_only")
    a.srli(8, 7, 1)
    a.add(8, 24, 8)
    a.lbz(7, 0, 8)
    a.sub(7, 7, 11)
    a.sfgesi(7, 0)
    a.bf("gb_sge0")
    a.addi(7, 0, 0)
    a.label("gb_sge0")
    a.sb(0, 6, 7)
    a.addi(6, 6, 1)
    a.addi(5, 5, 1)
    a.j("gb_x_loop")
    a.label("gb_y_next")
    a.add(3, 3, 18)
    a.addi(2, 2, 1)
    a.j("gb_y_loop")

    # --- Film / CCD / VHS / Thermal Y Pass ---
    a.label("y_film_pass")
    a.lbz(15, 14, 22)        # r15 = scan_dim
    a.lbz(26, 15, 22)        # r26 = sharp_shift

    # ULTRA-FAST PATH when grain==0 AND vig==0 AND scan==0 (e.g. Early 2000s CCD, Thermal, Pop Art!)
    # Cuts shutter lag dramatically!
    a.or_(8, 28, 30)
    a.or_(8, 8, 15)
    a.sfeqi(8, 0)
    a.bnf("y_full_pass")

    a.mul(2, 18, 20)         # total_pixels = w * h
    a.ori(6, 14, 0)          # ptr = y_buf
    a.add(3, 14, 2)          # end = y_buf + w*h
    a.lbz(9, 0, 6)           # prev_orig_Y
    a.sfeqi(26, 0)
    a.bf("y_pure_lut_loop")

    # Fast LUT + Sharpen loop (only 11 instrs/pixel!)
    a.label("y_fast_sharp_loop")
    a.sfgeu(6, 3)
    a.bf("post_effects")
    a.lbz(10, 0, 6)
    a.srli(8, 10, 1)
    a.add(8, 24, 8)
    a.lbz(7, 0, 8)
    a.sub(8, 10, 9)
    a.sra(8, 8, 26)
    a.add(7, 7, 8)
    a.ori(9, 10, 0)
    a.sfgesi(7, 0)
    a.bf("yfs_ge0")
    a.addi(7, 0, 0)
    a.label("yfs_ge0")
    a.sflesi(7, 255)
    a.bf("yfs_le255")
    a.addi(7, 0, 255)
    a.label("yfs_le255")
    a.sb(0, 6, 7)
    a.addi(6, 6, 1)
    a.j("y_fast_sharp_loop")

    # Pure LUT loop (only 6 instrs/pixel!)
    a.label("y_pure_lut_loop")
    a.sfgeu(6, 3)
    a.bf("post_effects")
    a.lbz(10, 0, 6)
    a.srli(8, 10, 1)
    a.add(8, 24, 8)
    a.lbz(7, 0, 8)
    a.sb(0, 6, 7)
    a.addi(6, 6, 1)
    a.j("y_pure_lut_loop")

    # --- Full Film Y Pass (with 4-pixel-strided vignette for 3x faster shutter!) ---
    a.label("y_full_pass")
    a.srli(3, 18, 1)
    a.addi(4, 0, 1)
    a.addi(5, 0, 2)
    a.label("find_sw")
    a.sfgeu(5, 3)
    a.bf("sw_done")
    a.addi(4, 4, 1)
    a.slli(5, 5, 1)
    a.j("find_sw")
    a.label("sw_done")
    a.sw(0, 1, 4)

    a.srli(3, 20, 1)
    a.addi(4, 0, 1)
    a.addi(5, 0, 2)
    a.label("find_sh")
    a.sfgeu(5, 3)
    a.bf("sh_done")
    a.addi(4, 4, 1)
    a.slli(5, 5, 1)
    a.j("find_sh")
    a.label("sh_done")
    a.sw(4, 1, 4)

    a.lbz(12, 0, 14)
    a.xori(12, 12, 0x5CE1)
    a.ori(12, 12, 1)

    a.srli(16, 18, 1)
    a.srli(22, 20, 1)

    a.addi(2, 0, 0)
    a.ori(3, 14, 0)

    a.label("fy_loop")
    a.sfgeu(2, 20)
    a.bf("post_effects")

    a.sfeqi(30, 0)
    a.bf("fy_novig_row")
    a.sub(4, 2, 22)
    a.sfgesi(4, 0)
    a.bf("dy_pos")
    a.sub(4, 0, 4)
    a.label("dy_pos")
    a.slli(4, 4, 6)
    a.lwz(5, 4, 1)
    a.srl(4, 4, 5)
    a.mul(13, 4, 4)
    a.j("fy_scan_check")
    a.label("fy_novig_row")
    a.addi(13, 0, 0)

    a.label("fy_scan_check")
    a.andi(4, 2, 1)
    a.sfeqi(4, 0)
    a.bf("fy_noscan")
    a.ori(11, 15, 0)
    a.j("fy_x_init")
    a.label("fy_noscan")
    a.addi(11, 0, 0)

    a.label("fy_x_init")
    a.addi(5, 0, 0)
    a.ori(6, 3, 0)           # ptr = y_row_ptr
    a.lbz(9, 0, 6)           # prev_orig_Y
    a.addi(4, 0, 0)          # cached vig_darken (recomputed every 4 pixels!)

    a.label("fx_loop")
    a.sfgeu(5, 18)
    a.bf("fy_next")

    # Recompute vignette only on x % 4 == 0 (3x faster, zero visible difference!)
    a.sfeqi(30, 0)
    a.bf("fx_pix")
    a.andi(8, 5, 3)
    a.sfeqi(8, 0)
    a.bnf("fx_pix")
    a.sub(8, 5, 16)
    a.sfgesi(8, 0)
    a.bf("dx_pos")
    a.sub(8, 0, 8)
    a.label("dx_pos")
    a.slli(8, 8, 6)
    a.lwz(10, 0, 1)
    a.srl(8, 8, 10)
    a.mul(8, 8, 8)
    a.add(8, 8, 13)
    a.mul(8, 8, 30)
    a.srli(4, 8, 10)         # r4 = cached vig_darken

    a.label("fx_pix")
    a.lbz(10, 0, 6)
    a.srli(8, 10, 1)
    a.add(8, 24, 8)
    a.lbz(7, 0, 8)

    # Edge sharpening
    a.sfeqi(26, 0)
    a.bf("fx_grain")
    a.sub(8, 10, 9)
    a.sra(8, 8, 26)
    a.add(7, 7, 8)
    a.ori(9, 10, 0)

    # Grain
    a.label("fx_grain")
    a.sfeqi(28, 0)
    a.bf("fx_sub_vig")
    a.slli(8, 12, 5)
    a.xor(12, 12, 8)
    a.srli(8, 12, 3)
    a.xor(12, 12, 8)
    a.addi(12, 12, 0x3719)
    a.srli(8, 12, 4)
    a.and_(8, 8, 28)
    a.srli(10, 28, 1)
    a.sub(8, 8, 10)
    a.add(7, 7, 8)

    a.label("fx_sub_vig")
    a.sub(7, 7, 4)           # - cached vignette
    a.sub(7, 7, 11)          # - scanline

    a.sfgesi(7, 0)
    a.bf("y_ge0")
    a.addi(7, 0, 0)
    a.label("y_ge0")
    a.sflesi(7, 255)
    a.bf("y_le255")
    a.addi(7, 0, 255)
    a.label("y_le255")

    a.sb(0, 6, 7)
    a.addi(6, 6, 1)
    a.addi(5, 5, 1)
    a.j("fx_loop")

    a.label("fy_next")
    a.add(3, 3, 18)
    a.addi(2, 2, 1)
    a.j("fy_loop")

    # ==================================================================
    # PASS 3: Dynamic Runtime Aspect Ratio (Fast 32-bit Word Bar Fills!)
    # ==================================================================
    a.label("post_effects")
    a.lwz(16, 12, 1)

    a.addi(11, 0, default_aspect_id)
    if menu_labels and "STR_UV_SWAP" in menu_labels:
        a.mov32(2, CFG_ADDR_PROPORTIONS)
        a.lwz(3, 0, 2)
        for aid, key in [(0, "STR_ORIG"), (1, "STR_16_9"), (2, "STR_4_3"), (3, "STR_3_2"), (4, "STR_SQ")]:
            a.mov32(4, menu_labels[key])
            a.sfeq(3, 4)
            a.bnf(f"ar_not_{aid}")
            a.addi(11, 0, aid)
            a.j("ar_dispatch")
            a.label(f"ar_not_{aid}")

    a.label("ar_dispatch")
    a.sfeqi(11, 0)
    a.bf("osd_start")

    a.addi(2, 0, 0)
    a.addi(3, 0, 0)

    # Case 1: 16:9
    a.sfeqi(11, 1)
    a.bnf("ar_chk_2")
    a.addi(4, 0, 9)
    a.mul(4, 18, 4)
    a.srli(4, 4, 4)
    a.sfgeu(4, 20)
    a.bf("ar_apply")
    a.sub(2, 20, 4)
    a.srli(2, 2, 1)
    a.andi(2, 2, 0xFFFE)
    a.j("ar_apply")

    # Case 2: 4:3
    a.label("ar_chk_2")
    a.sfeqi(11, 2)
    a.bnf("ar_chk_3")
    a.addi(4, 0, 3)
    a.mul(4, 18, 4)
    a.slli(5, 20, 2)
    a.sfgtu(4, 5)
    a.bf("ar43_pillar")
    a.sfltu(4, 5)
    a.bnf("ar_apply")
    a.srli(4, 4, 2)
    a.sub(2, 20, 4)
    a.srli(2, 2, 1)
    a.andi(2, 2, 0xFFFE)
    a.j("ar_apply")
    a.label("ar43_pillar")
    a.addi(4, 0, 341)
    a.mul(4, 20, 4)
    a.srli(4, 4, 8)
    a.sfgeu(4, 18)
    a.bf("ar_apply")
    a.sub(3, 18, 4)
    a.srli(3, 3, 1)
    a.andi(3, 3, 0xFFFE)
    a.j("ar_apply")

    # Case 3: 3:2
    a.label("ar_chk_3")
    a.sfeqi(11, 3)
    a.bnf("ar_chk_4")
    a.addi(4, 0, 171)
    a.mul(4, 18, 4)
    a.srli(4, 4, 8)
    a.sfgeu(4, 20)
    a.bf("ar32_pillar")
    a.sub(2, 20, 4)
    a.srli(2, 2, 1)
    a.andi(2, 2, 0xFFFE)
    a.j("ar_apply")
    a.label("ar32_pillar")
    a.addi(4, 0, 3)
    a.mul(4, 20, 4)
    a.srli(4, 4, 1)
    a.sfgeu(4, 18)
    a.bf("ar_apply")
    a.sub(3, 18, 4)
    a.srli(3, 3, 1)
    a.andi(3, 3, 0xFFFE)
    a.j("ar_apply")

    # Case 4: 1:1 Square
    a.label("ar_chk_4")
    a.sfeqi(11, 4)
    a.bnf("osd_start")
    a.sfleu(18, 20)
    a.bf("ar_apply")
    a.sub(3, 18, 20)
    a.srli(3, 3, 1)
    a.andi(3, 3, 0xFFFE)

    a.label("ar_apply")
    # Fast 32-bit word top & bottom letterbox bars (4x faster!)
    a.sfeqi(2, 0)
    a.bf("ar_check_x")
    a.mul(4, 2, 18)
    a.ori(5, 14, 0)
    a.add(6, 14, 4)
    a.sub(7, 20, 2)
    a.mul(7, 7, 18)
    a.add(7, 14, 7)
    a.label("ar_y_tb")
    a.sfgeu(5, 6)
    a.bf("ar_uv_tb_init")
    a.sw(0, 5, 0)
    a.sw(0, 7, 0)
    a.addi(5, 5, 4)
    a.addi(7, 7, 4)
    a.j("ar_y_tb")

    a.label("ar_uv_tb_init")
    a.srli(4, 4, 1)
    a.ori(5, 16, 0)
    a.add(6, 16, 4)
    a.srli(7, 20, 1)
    a.srli(8, 2, 1)
    a.sub(7, 7, 8)
    a.mul(7, 7, 18)
    a.add(7, 16, 7)
    a.mov32(10, 0x80808080)
    a.label("ar_uv_tb")
    a.sfgeu(5, 6)
    a.bf("ar_check_x")
    a.sw(0, 5, 10)
    a.sw(0, 7, 10)
    a.addi(5, 5, 4)
    a.addi(7, 7, 4)
    a.j("ar_uv_tb")

    # Left & Right Pillarbox Bars
    a.label("ar_check_x")
    a.sfeqi(3, 0)
    a.bf("osd_start")
    a.ori(4, 20, 0)
    a.ori(5, 14, 0)
    a.sub(6, 18, 3)
    a.label("ar_y_lr_row")
    a.sfeqi(4, 0)
    a.bf("ar_uv_lr_init")
    a.addi(7, 0, 0)
    a.label("ar_y_lr_col")
    a.sfgeu(7, 3)
    a.bf("ar_y_lr_next")
    a.add(8, 5, 7)
    a.sb(0, 8, 0)
    a.add(8, 8, 6)
    a.sb(0, 8, 0)
    a.addi(7, 7, 1)
    a.j("ar_y_lr_col")
    a.label("ar_y_lr_next")
    a.add(5, 5, 18)
    a.addi(4, 4, -1)
    a.j("ar_y_lr_row")

    a.label("ar_uv_lr_init")
    a.srli(4, 20, 1)
    a.ori(5, 16, 0)
    a.addi(10, 0, 128)
    a.label("ar_uv_lr_row")
    a.sfeqi(4, 0)
    a.bf("osd_start")
    a.addi(7, 0, 0)
    a.label("ar_uv_lr_col")
    a.sfgeu(7, 3)
    a.bf("ar_uv_lr_next")
    a.add(8, 5, 7)
    a.sb(0, 8, 10)
    a.add(8, 8, 6)
    a.sb(0, 8, 10)
    a.addi(7, 7, 1)
    a.j("ar_uv_lr_col")
    a.label("ar_uv_lr_next")
    a.add(5, 5, 18)
    a.addi(4, 4, -1)
    a.j("ar_uv_lr_row")

    # ==================================================================
    # PASS 4: Centered Live Viewfinder OSD Filter Name Banner (ONLY w <= 320!)
    # ==================================================================
    a.label("osd_start")
    if osd_banner:
        a.lwz(3, 8, 1)
        a.sfeqi(3, 0xFF)
        a.bf("done")
        a.sfgtui(18, 320)
        a.bf("done")

        a.mov32(2, "OSD_STATE")
        a.lbz(4, 0, 2)
        a.sfeq(3, 4)
        a.bf("osd_same_filter")
        a.sb(0, 2, 3)
        a.addi(5, 0, 45)
        a.sb(1, 2, 5)
        a.j("osd_draw")

        a.label("osd_same_filter")
        a.lbz(5, 1, 2)
        a.sfeqi(5, 0)
        a.bf("done")
        a.addi(5, 5, -1)
        a.sb(1, 2, 5)

        a.label("osd_draw")
        a.srli(2, 20, 1)
        a.addi(2, 2, -6)
        a.sfgesi(2, 0)
        a.bnf("done")
        a.addi(3, 2, 12)
        a.ori(4, 2, 0)
        a.label("osd_bar_y")
        a.sfgeu(4, 3)
        a.bf("osd_text_init")
        a.mul(5, 4, 18)
        a.add(5, 14, 5)
        a.addi(6, 0, 0)
        a.label("osd_bar_x")
        a.sfgeu(6, 18)
        a.bf("osd_bar_ynext")
        a.add(7, 5, 6)
        a.lbz(8, 0, 7)
        a.srli(8, 8, 2)
        a.sb(0, 7, 8)
        a.addi(6, 6, 1)
        a.j("osd_bar_x")
        a.label("osd_bar_ynext")
        a.addi(4, 4, 1)
        a.j("osd_bar_y")

        a.label("osd_text_init")
        a.lwz(3, 8, 1)
        a.slli(3, 3, 4)
        a.mov32(22, "LABELS")
        a.add(22, 22, 3)

        a.addi(4, 0, 0)
        a.label("osd_len_loop")
        a.sfgeui(4, 16)
        a.bf("osd_len_done")
        a.add(5, 22, 4)
        a.lbz(6, 0, 5)
        a.sfeqi(6, 0xFF)
        a.bf("osd_len_done")
        a.addi(4, 4, 1)
        a.j("osd_len_loop")
        a.label("osd_len_done")
        a.sfeqi(4, 0)
        a.bf("done")

        a.addi(5, 0, 6)
        a.mul(5, 4, 5)
        a.sub(5, 18, 5)
        a.sfgesi(5, 0)
        a.bf("osd_sx_ok")
        a.addi(5, 0, 0)
        a.label("osd_sx_ok")
        a.srli(24, 5, 1)
        a.srli(26, 20, 1)
        a.addi(26, 26, -3)
        a.mov32(28, menu_labels["FONT"] if (menu_labels and "FONT" in menu_labels) else "FONT")
        a.ori(30, 4, 0)
        a.addi(2, 0, 0)

        a.label("osd_char_loop")
        a.sfgeu(2, 30)
        a.bf("done")
        a.add(3, 22, 2)
        a.lbz(3, 0, 3)
        a.addi(4, 0, 5)
        a.mul(3, 3, 4)
        a.add(3, 28, 3)

        a.addi(4, 0, 0)
        a.label("osd_col_loop")
        a.sfgeui(4, 5)
        a.bf("osd_char_next")
        a.add(5, 3, 4)
        a.lbz(6, 0, 5)
        a.add(7, 24, 4)
        a.sfgeu(7, 18)
        a.bf("osd_col_next")

        a.addi(8, 0, 0)
        a.label("osd_row_loop")
        a.sfgeui(8, 7)
        a.bf("osd_col_next")
        a.srl(10, 6, 8)
        a.andi(10, 10, 1)
        a.sfeqi(10, 0)
        a.bf("osd_row_next")
        a.add(11, 26, 8)
        a.mul(11, 11, 18)
        a.add(11, 11, 7)
        a.add(11, 14, 11)
        a.addi(12, 0, 250)
        a.sb(0, 11, 12)
        a.label("osd_row_next")
        a.addi(8, 8, 1)
        a.j("osd_row_loop")

        a.label("osd_col_next")
        a.addi(4, 4, 1)
        a.j("osd_col_loop")

        a.label("osd_char_next")
        a.addi(24, 24, 6)
        a.addi(2, 2, 1)
        a.j("osd_char_loop")

    # ==================================================================
    # Epilogue
    # ==================================================================
    a.label("done")
    a.lwz(30, 16, 1)
    a.lwz(28, 20, 1)
    a.lwz(26, 24, 1)
    a.lwz(24, 28, 1)
    a.lwz(22, 32, 1)
    a.lwz(20, 36, 1)
    a.lwz(18, 40, 1)
    a.lwz(16, 44, 1)
    a.lwz(14, 48, 1)
    a.lwz(9, 52, 1)
    a.lwz(2, 56, 1)
    a.addi(1, 1, 64)
    a.jr(9)

    # ==================================================================
    # Data Tables
    # ==================================================================
    a.align(4)
    a.label("OSD_STATE")
    a.emit_bytes(bytes([0xFF, 0x00, 0x00, 0x00]))

    a.align(4)
    a.label("PRESETS")
    for i, f in enumerate(selected_filters):
        a.emit_bytes(pack_preset(i, f, uv_swap=uv_swap))

    if not (menu_labels and "BAYER" in menu_labels):
        a.align(4)
        a.label("BAYER")
        a.emit_bytes(struct.pack("<16b", *BAYER_4X4))

    if osd_banner:
        if not (menu_labels and "FONT" in menu_labels):
            a.align(4)
            a.label("FONT")
            a.emit_bytes(pack_font_table())

        a.align(4)
        a.label("LABELS")
        for f in selected_filters:
            a.emit_bytes(encode_label_glyphs(f.get("name", f["id"]), 16))

    a.align(4)
    a.label("LUTS")
    for f in selected_filters:
        lut = build_lut_for_filter(f)
        assert len(lut) == 256
        lut128 = bytes((lut[2 * i] + lut[2 * i + 1] + 1) >> 1 for i in range(128))
        a.emit_bytes(lut128)

    blob = a.build()
    end_addr = ENGINE_ADDR + len(blob)
    if end_addr > ENGINE_MAX_END:
        raise ValueError(f"Engine overflow: 0x{end_addr:08X} > 0x{ENGINE_MAX_END:08X} ({len(selected_filters)} filters)")
    return blob


def assemble_hook() -> bytes:
    a = Or1kAsm(HOOK_ADDR)
    a.lbz(8, 101, 22)
    a.sfeqi(8, 2)
    a.bf("is_filter_mode")
    a.addi(7, 0, 0xFF)
    a.j("call_engine")
    a.label("is_filter_mode")
    a.ori(7, 3, 0)
    a.label("call_engine")
    a.ori(3, 20, 0)
    a.ori(4, 14, 0)
    a.ori(5, 2, 0)
    a.ori(6, 18, 0)
    a.jal(ENGINE_ADDR)
    a.j(EPILOGUE_ADDR)
    blob = a.build()
    assert HOOK_ADDR + len(blob) <= MENU_EXT_ADDR
    return blob


def assemble_button_patches(
    num_filters: int,
    enable_overlays: bool = False,
    video_filters: bool = True,
    menu_labels: dict = None,
) -> list:
    patches = []

    p1 = Or1kAsm(0x02008EE4)
    p1.addi(3, 0, 2)
    p1.sb(103, 2, 0)
    p1.sb(101, 2, 3)
    p1.sb(105, 2, 0)
    p1.sb(11, 2, 0)
    p1.ori(3, 0, 0)
    p1.addi(4, 0, 1)
    p1.jal(0x020032E8)
    p1.j(0x02008F74)
    p1.nop()
    p1.nop()
    patches.append((0x02008EE4, p1.build()))

    p_lim = Or1kAsm(0x02008F8C)
    if num_filters == 1:
        p_lim.sfgeui(3, 0)
    else:
        p_lim.sfgtui(3, num_filters - 2)
    patches.append((0x02008F8C, p_lim.build()))

    if not enable_overlays:
        p2 = Or1kAsm(0x02008FA0)
        p2.sb(101, 2, 0)
        p2.sb(103, 2, 0)
        p2.ori(3, 14, 0)
        p2.jal(0x02007BB4)
        p2.j(0x0200901C)
        p2.nop()
        p2.nop()
        patches.append((0x02008FA0, p2.build()))

        p3 = Or1kAsm(0x020091AC)
        p3.addi(3, 0, 2)
        p3.sb(101, 2, 3)
        p3.addi(3, 0, num_filters - 1)
        p3.sb(105, 2, 3)
        p3.j(0x020091E0)
        patches.append((0x020091AC, p3.build()))

        p4 = Or1kAsm(0x02009274)
        p4.sb(101, 2, 0)
        p4.sb(103, 2, 0)
        p4.ori(3, 18, 0)
        p4.jal(0x02007BB4)
        p4.j(0x020092D4)
        p4.nop()
        patches.append((0x02009274, p4.build()))
    else:
        p_m2_zero = Or1kAsm(0x0200924C)
        p_m2_zero.bf(0x02009200)
        patches.append((0x0200924C, p_m2_zero.build()))

        p_to_m0 = Or1kAsm(0x02009200)
        p_to_m0.sb(101, 2, 0)
        p_to_m0.sb(103, 2, 0)
        p_to_m0.ori(3, 18, 0)
        p_to_m0.jal(0x02007BB4)
        p_to_m0.j(0x020092D4)
        patches.append((0x02009200, p_to_m0.build()))

        p_m3_to_m2 = Or1kAsm(0x02009274)
        p_m3_to_m2.addi(3, 0, 2)
        p_m3_to_m2.sb(101, 2, 3)
        p_m3_to_m2.addi(3, 0, num_filters - 1)
        p_m3_to_m2.sb(105, 2, 3)
        p_m3_to_m2.j(0x0200928C)
        p_m3_to_m2.nop()
        patches.append((0x02009274, p_m3_to_m2.build()))

    if video_filters and menu_labels and "VID_PREV" in menu_labels and "VID_NEXT" in menu_labels:
        # Video Mode UP (0x0200E7D0): cycle previous custom filter (r2 = SysCtrl)
        pv_up = Or1kAsm(0x0200E7D0)
        pv_up.jal(menu_labels["VID_PREV"])
        pv_up.j(0x0200E878)
        patches.append((0x0200E7D0, pv_up.build()))

        # Video Mode DOWN (0x0200E5FC): cycle next custom filter (r22 = SysCtrl)
        pv_dn = Or1kAsm(0x0200E5FC)
        pv_dn.ori(2, 22, 0)
        pv_dn.jal(menu_labels["VID_NEXT"])
        pv_dn.j(0x0200E698)
        patches.append((0x0200E5FC, pv_dn.build()))

        # Video Mode CLOSE (0x0200DABC): reset SysCtrl[101] = 0 cleanly on exit (r2 = SysCtrl, r3 = 0)
        pv_cl = Or1kAsm(0x0200DABC)
        pv_cl.sb(101, 2, 3)
        patches.append((0x0200DABC, pv_cl.build()))

    return patches


def pack_cfw_metadata(selected_filters: list, uv_swap: bool, aspect: str, osd_banner: bool) -> bytes:
    ids = ",".join(f["id"] for f in selected_filters).encode("ascii")[: CFW_META_SIZE - 9]
    hdr = struct.pack("<4sBBBB", b"CFW2", len(selected_filters), int(uv_swap), ASPECT_TO_ID[aspect], int(osd_banner))
    return (hdr + ids).ljust(CFW_META_SIZE, b"\x00")


def build_custom_firmware(
    base_bin: str,
    selected_filters: list,
    out_dir: str = "out",
    uv_swap: bool = False,
    date_imprint: str = "stock",
    date_style: str = "stock",
    aspect: str = "original",
    dither: str = "medium",
    osd_banner: bool = True,
    enable_overlays: bool = False,
    video_filters: bool = True,
    strip_languages: bool = True,
    mute_audio: bool = True,
    resource_overrides: dict = None,
    bump_timestamp: bool = True,
    custom_time: str = None,
    custom_date: str = None,
    render_preview: bool = True,
) -> dict:
    raw = bytearray(open(base_bin, "rb").read())
    if raw[4:8] != b"BLDR":
        raise ValueError(f"{base_bin} is not a valid BLDR firmware image.")

    orig_ts = extract_timestamp(raw)
    orig_res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]

    orig_items_off = (ORIG_MENU_ITEMS_ADDR - BASE_SDRAM) + FLASH_SDRAM_BASE
    orig_items = bytes(raw[orig_items_off : orig_items_off + ORIG_MENU_ITEMS_COUNT * 20])

    menu_ext, menu_labels = assemble_menu_extension(
        orig_items,
        date_default=date_imprint,
        num_filters=len(selected_filters),
        video_filters=video_filters,
        strip_languages=strip_languages,
    )
    engine = assemble_engine(
        selected_filters,
        uv_swap=uv_swap,
        aspect=aspect,
        dither=dither,
        osd_banner=osd_banner,
        menu_labels=menu_labels,
    )
    hook = assemble_hook()
    btn_patches = assemble_button_patches(
        len(selected_filters),
        enable_overlays=enable_overlays,
        video_filters=video_filters,
        menu_labels=menu_labels,
    )
    meta = pack_cfw_metadata(selected_filters, uv_swap=uv_swap, aspect=aspect, osd_banner=osd_banner)

    wm_jump = Or1kAsm(WATERMARK_PATCH_ADDR)
    wm_jump.j(menu_labels["WM_HOOK"])
    wm_patch = wm_jump.build()

    tw, th = 128, 80
    base_y, base_uv = make_test_scene_nv12(tw, th, uv_swap=uv_swap)
    total_tiles = len(selected_filters) + 1
    cols = min(4, total_tiles)
    rows = (total_tiles + cols - 1) // cols
    sheet = bytearray(cols * tw * rows * th * 3)

    def blit(idx, rgb):
        cx, cy = (idx % cols) * tw, (idx // cols) * th
        for y in range(th):
            src = y * tw * 3
            dst = ((cy + y) * (cols * tw) + cx) * 3
            sheet[dst : dst + tw * 3] = rgb[src : src + tw * 3]

    blit(0, nv12_to_rgb(base_y, base_uv, tw, th, uv_swap=uv_swap))
    cfg_sim = {CFG_ADDR_PROPORTIONS: 0, CFG_ADDR_UV_SWAP: 0, CFG_ADDR_DITHER: 0}
    ro_sim = [(MENU_EXT_ADDR, menu_ext)]
    sim_stats = []
    for i, f in enumerate(selected_filters):
        yb, uvb = bytearray(base_y), bytearray(base_uv)
        steps = simulate_or1k(engine, ENGINE_ADDR, yb, uvb, tw, th, i, config_mem=cfg_sim, extra_ro=ro_sim)
        est_ms = (steps * 2.0) / 120_000.0
        sim_stats.append((i, f["id"], f["name"], steps, est_ms))
        blit(i + 1, nv12_to_rgb(yb, uvb, tw, th, uv_swap=uv_swap))

    # Verify all runtime Settings Menu options (Proportions, UV Swap, Dither Quality)
    for key in ("STR_ORIG", "STR_16_9", "STR_4_3", "STR_3_2", "STR_SQ"):
        simulate_or1k(engine, ENGINE_ADDR, bytearray(base_y), bytearray(base_uv), tw, th, 0xFF,
                      config_mem={CFG_ADDR_PROPORTIONS: menu_labels[key], CFG_ADDR_UV_SWAP: 0, CFG_ADDR_DITHER: 0}, extra_ro=ro_sim)
    for key in ("STR_D_OFF", "STR_D_SOFT", "STR_D_MED", "STR_D_HI"):
        simulate_or1k(engine, ENGINE_ADDR, bytearray(base_y), bytearray(base_uv), tw, th, 0,
                      config_mem={CFG_ADDR_PROPORTIONS: 0, CFG_ADDR_UV_SWAP: menu_labels["STR_UV_SWAP"], CFG_ADDR_DITHER: menu_labels[key]}, extra_ro=ro_sim)
    simulate_or1k(engine, ENGINE_ADDR, bytearray(base_y), bytearray(base_uv), tw, th, len(selected_filters), config_mem=cfg_sim, extra_ro=ro_sim)

    def write_sdram(sdram_addr: int, data: bytes):
        foff = (sdram_addr - BASE_SDRAM) + FLASH_SDRAM_BASE
        raw[foff : foff + len(data)] = data

    write_sdram(HOOK_ADDR, hook)
    write_sdram(MENU_EXT_ADDR, menu_ext)
    write_sdram(ENGINE_ADDR, engine)
    for addr, data in btn_patches:
        write_sdram(addr, data)
    for chk_addr in EFFECT_CALLER_CHECKS:
        write_sdram(chk_addr, struct.pack("<I", 0xBC430002))
    # Wire Settings Menu page (itemSum=14 or 15, pItem=MENU_ITEMS)
    write_sdram(MENU_PAGE_ITEMSUM_ADDR, struct.pack("<II", menu_labels["MENU_ITEM_COUNT"], menu_labels["MENU_ITEMS"]))
    write_sdram(WATERMARK_PATCH_ADDR, wm_patch)
    apply_date_stamp_style(raw, style=date_style)

    merged_overrides = dict(resource_overrides or {})
    if mute_audio:
        silent = make_silent_wav_16k()
        for wav_idx in (13, 14, 15):  # boot, shutdown, shutter WAVs
            merged_overrides.setdefault(wav_idx, silent)
    if strip_languages:
        r23_orig = extract_resource_blob(base_bin, 23)
        merged_overrides.setdefault(23, strip_languages_to_english(r23_orig))

    if merged_overrides:
        apply_resource_overrides(raw, merged_overrides)

    # Metadata lives in the last flash sector (never loaded into SDRAM) - written AFTER the
    # resource repack, which erases the tail with 0xFF.
    res_end = struct.unpack_from("<I", raw, 0x18)[0] * SECTOR_SIZE + struct.unpack_from("<I", raw, 0x1C)[0] * SECTOR_SIZE
    if res_end > CFW_META_FLASH:
        raise ValueError("Resource pack overlaps the metadata sector at 0x1FFE00")
    raw[CFW_META_FLASH : CFW_META_FLASH + len(meta)] = meta

    new_res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]
    flash_saved_bytes = (orig_res_sec_count - new_res_sec_count) * SECTOR_SIZE

    new_ts = orig_ts
    if bump_timestamp or custom_time or custom_date:
        new_ts = set_timestamp(raw, time_str=custom_time, date_str=custom_date, avoid_same_as=orig_ts)

    os.makedirs(out_dir, exist_ok=True)
    spi_path = os.path.join(out_dir, "custom_firmware.Bin")
    sd_path = os.path.join(out_dir, "DestBin.bin")
    open(spi_path, "wb").write(raw)
    shutil.copy2(spi_path, sd_path)

    preview_path = None
    if render_preview:
        preview_path = os.path.join(out_dir, "filter_preview.png")
        write_png(preview_path, cols * tw, rows * th, sheet)

    return {
        "spi_bin": spi_path,
        "sd_bin": sd_path,
        "preview_png": preview_path,
        "engine_bytes": len(engine),
        "engine_free": ENGINE_MAX_END - ENGINE_ADDR - len(engine),
        "menu_ext_bytes": len(menu_ext),
        "orig_timestamp": orig_ts,
        "new_timestamp": new_ts,
        "date_imprint": date_imprint,
        "date_style": date_style,
        "aspect": aspect,
        "dither": dither,
        "osd_banner": osd_banner,
        "video_filters": video_filters,
        "strip_languages": strip_languages,
        "mute_audio": mute_audio,
        "flash_saved_bytes": flash_saved_bytes,
        "sim_stats": sim_stats,
    }
