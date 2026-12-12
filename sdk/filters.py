"""
Film, CCD, and Retro filter library, tone-curve generator, JSON loader, and PNG previewer.
"""
import json
import math
import os
import struct
import zlib

BAYER_4X4 = [
    -30,   2, -22,  10,
     18, -14,  26,  -6,
    -18,  14, -26,   6,
     30,  -2,  22, -10,
]


def make_s_curve(black_lift=0, white_clip=255, contrast=1.0, gamma=1.0, shoulder=0.0) -> bytes:
    lut = bytearray(256)
    for i in range(256):
        x = i / 255.0
        x = math.pow(max(0.0, min(1.0, x)), gamma)
        if contrast != 1.0:
            if x < 0.5:
                x = 0.5 * math.pow(2.0 * x, contrast)
            else:
                x = 1.0 - 0.5 * math.pow(2.0 * (1.0 - x), contrast)
        if shoulder > 0.0 and x > 0.7:
            t = (x - 0.7) / 0.3
            x = 0.7 + 0.3 * (t - shoulder * t * t * (1.0 - t * 0.35))
        y = black_lift + x * (white_clip - black_lift)
        lut[i] = max(0, min(255, int(round(y))))
    return bytes(lut)


def make_gb_lut(levels=(32, 92, 168, 224)) -> bytes:
    lut = bytearray(256)
    for i in range(256):
        if i < 64:
            lut[i] = levels[0]
        elif i < 128:
            lut[i] = levels[1]
        elif i < 192:
            lut[i] = levels[2]
        else:
            lut[i] = levels[3]
    return bytes(lut)


def build_lut_for_filter(f: dict) -> bytes:
    curve = f.get("curve", {})
    if curve.get("type") == "gb4":
        return make_gb_lut(tuple(curve.get("levels", [32, 92, 168, 224])))
    if curve.get("type") == "quant":
        steps = max(2, int(curve.get("steps", 8)))
        lo = int(curve.get("lo", 8))
        hi = int(curve.get("hi", 248))
        return bytes([lo + int(round((int(i * steps / 256) / (steps - 1)) * (hi - lo))) for i in range(256)])
    if curve.get("type") == "bin2":
        th = curve.get("threshold", 128)
        lo, hi = curve.get("lo", 8), curve.get("hi", 252)
        return bytes([lo if i < th else hi for i in range(256)])
    return make_s_curve(
        black_lift=curve.get("black_lift", 0),
        white_clip=curve.get("white_clip", 255),
        contrast=curve.get("contrast", 1.0),
        gamma=curve.get("gamma", 1.0),
        shoulder=curve.get("shoulder", 0.0),
    )


BUILTIN_FILTERS = [
    {
        "id": "portra400",
        "name": "Kodak Portra 400",
        "desc": "Crisp warm peach skin tones, gentle film curve, subtle acutance",
        "curve": {"black_lift": 8, "white_clip": 250, "contrast": 1.18, "gamma": 0.96, "shoulder": 0.14},
        "u_scale": 60, "v_scale": 62,
        "du_shd": -3, "dv_shd": 3, "du_mid": -6, "dv_mid": 7, "du_hi": -8, "dv_hi": 6,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 2,
    },
    {
        "id": "gold200",
        "name": "Kodak Gold 200",
        "desc": "Crisp sunny golden-yellow warmth, punchy midtone contrast",
        "curve": {"black_lift": 4, "white_clip": 252, "contrast": 1.28, "gamma": 0.94, "shoulder": 0.10},
        "u_scale": 72, "v_scale": 70,
        "du_shd": -7, "dv_shd": 5, "du_mid": -14, "dv_mid": 10, "du_hi": -16, "dv_hi": 9,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 2,
    },
    {
        "id": "ektar100",
        "name": "Kodak Ektar 100",
        "desc": "Ultra-sharp vivid landscape film, deep blues and rich reds",
        "curve": {"black_lift": 2, "white_clip": 255, "contrast": 1.36, "gamma": 0.96, "shoulder": 0.06},
        "u_scale": 82, "v_scale": 80,
        "du_shd": 4, "dv_shd": 4, "du_mid": -4, "dv_mid": 8, "du_hi": -6, "dv_hi": 6,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "superia400",
        "name": "Fujifilm Superia 400",
        "desc": "Crisp cool cyan-green shadows, vivid greens/blues, clean highlights",
        "curve": {"black_lift": 4, "white_clip": 250, "contrast": 1.26, "gamma": 0.98, "shoulder": 0.08},
        "u_scale": 69, "v_scale": 61,
        "du_shd": 5, "dv_shd": -9, "du_mid": -2, "dv_mid": -4, "du_hi": -3, "dv_hi": 2,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 2,
    },
    {
        "id": "velvia50",
        "name": "Fujifilm Velvia 50",
        "desc": "Razor-sharp high-contrast slide film with electric saturation",
        "curve": {"black_lift": 0, "white_clip": 255, "contrast": 1.46, "gamma": 0.98, "shoulder": 0.05},
        "u_scale": 86, "v_scale": 82,
        "du_shd": 6, "dv_shd": -4, "du_mid": -4, "dv_mid": 4, "du_hi": -4, "dv_hi": 6,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "classic_chrome",
        "name": "Fuji Classic Chrome",
        "desc": "Crisp muted documentary tones, deep shadows, warm highlights",
        "curve": {"black_lift": 6, "white_clip": 246, "contrast": 1.32, "gamma": 1.00, "shoulder": 0.14},
        "u_scale": 48, "v_scale": 50,
        "du_shd": 4, "dv_shd": -3, "du_mid": -3, "dv_mid": 2, "du_hi": -6, "dv_hi": 4,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 2,
    },
    {
        "id": "ccd2000",
        "name": "Early 2000s CCD",
        "desc": "Oversharpened 2000s digicam look, punchy blues/greens, crisp highlights",
        "curve": {"black_lift": 0, "white_clip": 255, "contrast": 1.40, "gamma": 0.92, "shoulder": 0.0},
        "u_scale": 78, "v_scale": 75,
        "du_shd": 6, "dv_shd": -5, "du_mid": 3, "dv_mid": 0, "du_hi": 2, "dv_hi": 2,
        "grain": 0, "vig": 0, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "ccd90s",
        "name": "90s CCD",
        "desc": "Crisp vintage digital contrast, warm-magenta cast, light sharpening",
        "curve": {"black_lift": 6, "white_clip": 246, "contrast": 1.18, "gamma": 1.00, "shoulder": 0.06},
        "u_scale": 62, "v_scale": 64,
        "du_shd": 4, "dv_shd": 6, "du_mid": -4, "dv_mid": 6, "du_hi": -6, "dv_hi": 5,
        "grain": 3, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 2,
    },
    {
        "id": "gbcam",
        "name": "Game Boy Camera",
        "desc": "4-level 4x4 Bayer ordered dither + DMG-01 olive-green palette",
        "curve": {"type": "gb4", "levels": [28, 92, 168, 232]},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 0, "flags": 0x05, "mono_u": 96, "mono_v": 112, "scan": 0, "sharp": 0,
    },
    {
        "id": "gbpocket",
        "name": "Game Boy Pocket",
        "desc": "4-level 4x4 Bayer ordered dither in crisp silver-gray monochrome",
        "curve": {"type": "gb4", "levels": [20, 94, 172, 240]},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 0, "flags": 0x05, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 0,
    },
    {
        "id": "mac1bit",
        "name": "1984 Mac 1-Bit",
        "desc": "Razor-sharp 2-level pure Black & White 4x4 Bayer ordered dither",
        "curve": {"type": "bin2", "threshold": 128, "lo": 8, "hi": 252},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 0, "flags": 0x05, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 0,
    },
    {
        "id": "amber_crt",
        "name": "Amber CRT 1985",
        "desc": "4-level Bayer dithered glowing amber terminal phosphor + scanlines",
        "curve": {"type": "gb4", "levels": [24, 90, 168, 236]},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 0, "flags": 0x07, "mono_u": 76, "mono_v": 166, "scan": 26, "sharp": 0,
    },
    {
        "id": "virtualboy",
        "name": "Virtual Boy Red",
        "desc": "4-level 4x4 Bayer ordered dither in deep glowing 1995 crimson red",
        "curve": {"type": "gb4", "levels": [12, 64, 124, 180]},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 0, "flags": 0x05, "mono_u": 84, "mono_v": 240, "scan": 0, "sharp": 0,
    },
    {
        "id": "thermal",
        "name": "Thermal Vision",
        "desc": "Crisp false-color Predator heat-map (indigo -> magenta -> orange -> yellow)",
        "curve": {"black_lift": 0, "white_clip": 255, "contrast": 1.30, "gamma": 1.00, "shoulder": 0.0},
        "u_scale": 64, "v_scale": 64,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 0, "flags": 0x08, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "poster_pop",
        "name": "Pop Art Poster",
        "desc": "Crisp 4-tone quantized luma with hyper-vivid comic-book colors",
        "curve": {"type": "gb4", "levels": [24, 96, 176, 244]},
        "u_scale": 96, "v_scale": 96,
        "du_shd": 4, "dv_shd": -4, "du_mid": 0, "dv_mid": 4, "du_hi": -4, "dv_hi": 4,
        "grain": 0, "vig": 0, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "cyanotype",
        "name": "Cyanotype Blue",
        "desc": "Crisp Prussian-blue & white photographic blueprint process",
        "curve": {"black_lift": 4, "white_clip": 252, "contrast": 1.40, "gamma": 0.96, "shoulder": 0.06},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 0, "vig": 2, "flags": 0x04, "mono_u": 168, "mono_v": 106, "scan": 0, "sharp": 1,
    },
    {
        "id": "vhs",
        "name": "VHS / Hi8",
        "desc": "Punchy CRT scanlines, +6px horizontal chroma bleed, crisp analog edge",
        "curve": {"black_lift": 6, "white_clip": 246, "contrast": 1.18, "gamma": 1.00, "shoulder": 0.08},
        "u_scale": 64, "v_scale": 66,
        "du_shd": 4, "dv_shd": -3, "du_mid": -6, "dv_mid": 5, "du_hi": -4, "dv_hi": 4,
        "grain": 7, "vig": 3, "flags": 0x02, "mono_u": 128, "mono_v": 128, "scan": 24, "sharp": 1,
    },
    {
        "id": "oldphone",
        "name": "Old Phone 2005",
        "desc": "Oversharpened flip-phone CMOS, green/purple cast, strong vignette",
        "curve": {"black_lift": 2, "white_clip": 254, "contrast": 1.46, "gamma": 1.04, "shoulder": 0.0},
        "u_scale": 56, "v_scale": 58,
        "du_shd": -5, "dv_shd": -7, "du_mid": -2, "dv_mid": -3, "du_hi": 5, "dv_hi": 5,
        "grain": 3, "vig": 9, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "hp5",
        "name": "Ilford HP5 400",
        "desc": "Crisp classic B&W film S-curve, silver-halide micro-contrast",
        "curve": {"black_lift": 6, "white_clip": 250, "contrast": 1.38, "gamma": 0.96, "shoulder": 0.10},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 3, "vig": 2, "flags": 0x04, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "trix400",
        "name": "Kodak Tri-X 400",
        "desc": "Punchy high-contrast street B&W with deep blacks and sharp grit",
        "curve": {"black_lift": 0, "white_clip": 255, "contrast": 1.58, "gamma": 1.00, "shoulder": 0.04},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 7, "vig": 3, "flags": 0x04, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
    {
        "id": "cinestill800t",
        "name": "CineStill 800T",
        "desc": "Crisp tungsten cyan-blue shadows, warm amber-red highlights",
        "curve": {"black_lift": 6, "white_clip": 252, "contrast": 1.32, "gamma": 0.96, "shoulder": 0.10},
        "u_scale": 72, "v_scale": 74,
        "du_shd": 14, "dv_shd": -10, "du_mid": 4, "dv_mid": -2, "du_hi": -10, "dv_hi": 14,
        "grain": 3, "vig": 3, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 2,
    },
    {
        "id": "sepia",
        "name": "Vintage Sepia",
        "desc": "Crisp warm antique monochrome print with soft vignette",
        "curve": {"black_lift": 8, "white_clip": 246, "contrast": 1.26, "gamma": 1.00, "shoulder": 0.12},
        "u_scale": 0, "v_scale": 0,
        "du_shd": 0, "dv_shd": 0, "du_mid": 0, "dv_mid": 0, "du_hi": 0, "dv_hi": 0,
        "grain": 3, "vig": 4, "flags": 0x04, "mono_u": 104, "mono_v": 146, "scan": 0, "sharp": 2,
    },
    {
        "id": "gbcolor",
        "name": "Game Boy Color",
        "desc": "4x4 Bayer ordered color dithering with punchy 1998 GBC LCD palette",
        "curve": {"type": "gb4", "levels": [22, 94, 170, 240]},
        "u_scale": 88, "v_scale": 86,
        "du_shd": -2, "dv_shd": 2, "du_mid": -4, "dv_mid": 4, "du_hi": -4, "dv_hi": 2,
        "grain": 0, "vig": 0, "flags": 0x01, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 0,
    },
    {
        "id": "ps1",
        "name": "PlayStation 1",
        "desc": "1995 PSX 15-bit stepped color quantization + 4x4 Bayer dither & CRT scanlines",
        "curve": {"type": "quant", "steps": 8, "lo": 12, "hi": 244},
        "u_scale": 62, "v_scale": 60,
        "du_shd": 4, "dv_shd": -3, "du_mid": 2, "dv_mid": 0, "du_hi": -2, "dv_hi": 2,
        "grain": 0, "vig": 2, "flags": 0x01, "mono_u": 128, "mono_v": 128, "scan": 1, "sharp": 1,
    },
    {
        "id": "liminal",
        "name": "Liminal Space",
        "desc": "Eerie backrooms fluorescent yellow-green shadows, washed-out haze & subtle grain",
        "curve": {"black_lift": 14, "white_clip": 236, "contrast": 1.08, "gamma": 1.04, "shoulder": 0.16},
        "u_scale": 50, "v_scale": 48,
        "du_shd": -8, "dv_shd": -10, "du_mid": -6, "dv_mid": -5, "du_hi": -3, "dv_hi": -2,
        "grain": 3, "vig": 4, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 0,
    },
    {
        "id": "vaporwave",
        "name": "Vaporwave",
        "desc": "Dreamy 90s aesthetic pastel pink/magenta highlights & cool cyan-teal shadows",
        "curve": {"black_lift": 12, "white_clip": 250, "contrast": 1.16, "gamma": 0.96, "shoulder": 0.12},
        "u_scale": 84, "v_scale": 88,
        "du_shd": 20, "dv_shd": -12, "du_mid": 14, "dv_mid": 18, "du_hi": 16, "dv_hi": 24,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 1, "sharp": 0,
    },
    {
        "id": "synthwave",
        "name": "Synthwave 84",
        "desc": "High-contrast midnight neon purple/magenta shadows, electric cyan highlights & scanlines",
        "curve": {"black_lift": 0, "white_clip": 255, "contrast": 1.44, "gamma": 1.02, "shoulder": 0.04},
        "u_scale": 92, "v_scale": 94,
        "du_shd": 28, "dv_shd": 16, "du_mid": 14, "dv_mid": 24, "du_hi": 18, "dv_hi": -12,
        "grain": 0, "vig": 3, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 2, "sharp": 1,
    },
    {
        "id": "cyberpunk",
        "name": "Cyberpunk 2077",
        "desc": "Punchy deep electric teal-cyan shadows with hot neon magenta-orange highlights",
        "curve": {"black_lift": 0, "white_clip": 255, "contrast": 1.48, "gamma": 0.96, "shoulder": 0.04},
        "u_scale": 90, "v_scale": 92,
        "du_shd": 20, "dv_shd": -26, "du_mid": 6, "dv_mid": 10, "du_hi": -16, "dv_hi": 28,
        "grain": 0, "vig": 2, "flags": 0x00, "mono_u": 128, "mono_v": 128, "scan": 0, "sharp": 1,
    },
]

DEFAULT_SELECTION = [
    "portra400", "gold200", "superia400", "ccd2000", "gbcam",
    "mac1bit", "amber_crt", "thermal", "vhs", "cinestill800t",
]


def load_filter_catalog(custom_json_path: str = "filters_custom.json") -> dict:
    catalog = {f["id"]: dict(f) for f in BUILTIN_FILTERS}
    if custom_json_path and os.path.exists(custom_json_path):
        custom = json.load(open(custom_json_path, "r", encoding="utf-8"))
        for f in custom:
            if "id" in f:
                catalog[f["id"]] = f
    return catalog


def pack_preset(idx: int, f: dict, uv_swap: bool = False) -> bytes:
    us, vs = f["u_scale"], f["v_scale"]
    dus, dvs = f["du_shd"], f["dv_shd"]
    dum, dvm = f["du_mid"], f["dv_mid"]
    duh, dvh = f["du_hi"], f["dv_hi"]
    mu, mv = f["mono_u"], f["mono_v"]
    if uv_swap:
        us, vs = vs, us
        dus, dvs = dvs, dus
        dum, dvm = dvm, dum
        duh, dvh = dvh, duh
        mu, mv = mv, mu
    return struct.pack(
        "<bbbbbbbbBBBBBBBB",
        us, vs, dus, dvs, dum, dvm, duh, dvh,
        f["grain"], f["vig"], f["flags"], idx, mu, mv, f["scan"], f.get("sharp", 0),
    )


def write_png(path: str, w: int, h: int, rgb_bytes: bytes) -> None:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw += rgb_bytes[y * stride : (y + 1) * stride]
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    png += chunk(b"IEND", b"")
    open(path, "wb").write(png)


def make_test_scene_nv12(w: int, h: int, uv_swap: bool = False):
    y_buf = bytearray(w * h)
    uv_buf = bytearray(w * (h // 2))
    rgb = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            if y < h // 2:
                t = y / (h / 2)
                r, g, b = int(50 + 185 * t), int(120 + 95 * t), int(225 - 75 * t)
            else:
                if y > h - 18:
                    v = int(255 * x / (w - 1))
                    r = g = b = v
                else:
                    r, g, b = 45, 130, 55
            dx, dy = x - w * 0.5, y - h * 0.52
            if dx * dx + dy * dy < (h * 0.22) ** 2:
                shade = max(0.35, 1.0 - (dx + dy * 0.5) / (h * 0.45))
                r = min(255, int(225 * shade))
                g = min(255, int(172 * shade))
                b = min(255, int(142 * shade))
            dx2, dy2 = x - w * 0.80, y - h * 0.60
            if dx2 * dx2 + dy2 * dy2 < (h * 0.11) ** 2:
                r, g, b = 220, 55, 50
            o = (y * w + x) * 3
            rgb[o] = r; rgb[o + 1] = g; rgb[o + 2] = b
            y_buf[y * w + x] = max(0, min(255, int(0.299 * r + 0.587 * g + 0.114 * b)))
    for ry in range(h // 2):
        for rx in range(0, w, 2):
            o = ((ry * 2) * w + rx) * 3
            r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
            u = max(0, min(255, int(-0.169 * r - 0.331 * g + 0.500 * b + 128)))
            v = max(0, min(255, int(0.500 * r - 0.419 * g - 0.081 * b + 128)))
            if uv_swap:
                u, v = v, u
            uv_buf[ry * w + rx] = u
            uv_buf[ry * w + rx + 1] = v
    return y_buf, uv_buf


def nv12_to_rgb(y_buf, uv_buf, w: int, h: int, uv_swap: bool = False) -> bytearray:
    rgb = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            Y = y_buf[y * w + x]
            uo = (y // 2) * w + (x & ~1)
            u, v = uv_buf[uo], uv_buf[uo + 1]
            if uv_swap:
                u, v = v, u
            cu, cv = u - 128, v - 128
            o = (y * w + x) * 3
            rgb[o] = max(0, min(255, int(Y + 1.402 * cv)))
            rgb[o + 1] = max(0, min(255, int(Y - 0.344 * cu - 0.714 * cv)))
            rgb[o + 2] = max(0, min(255, int(Y + 1.772 * cu)))
    return rgb
