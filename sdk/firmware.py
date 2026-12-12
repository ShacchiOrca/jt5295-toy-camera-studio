"""
Firmware inspection, timestamp extraction/bumping, unpacking, and repacking
for JT5295 / AX3295B 25Q16 (2 MiB) SPI flash images.
"""
import datetime
import hashlib
import json
import os
import re
import struct

FLASH_SIZE = 2 * 1024 * 1024
SECTOR_SIZE = 512

# Exact flash offsets verified in charmera2.Bin
TIMESTAMP_TIME_OFF = 0x08C218   # 8 bytes: "HH:MM:SS" + NUL
TIMESTAMP_DATE_OFF = 0x08C22C   # 11 bytes: "Mmm DD YYYY" + NUL
DATE_IMPRINT_SDRAM = 0x02045920 # l.andi r4, r5, 0xFF in watermark_enable(w,h,en)
DATE_IMPRINT_FLASH = (DATE_IMPRINT_SDRAM - 0x02000000) + 0x2400
CFW_META_FLASH = 0x1FFE00       # Last flash sector: never loaded into SDRAM, outside the resource pack
CFW_META_OLD_FLASH = 0x08C240   # v3 location (inside the loaded .data image -> unsafe, read-only fallback)
CFW_META_SIZE = 384
CFW_META_LEGACY_FLASH = (0x02052A3C - 0x02000000) + 0x2400  # 0x054E3C (v1/v2 legacy location)
CFW_META_LEGACY_SIZE = 200

ASPECT_NAMES = {0: "original", 1: "16:9", 2: "4:3", 3: "3:2", 4: "square"}
DATE_IMPRINT_MODES = {0xA48500FF: "stock", 0x9C800000: "off", 0x9C800001: "on"}


def read_cstr(buf: bytes, off: int, maxlen: int = 32) -> str:
    chunk = buf[off : off + maxlen]
    nul = chunk.find(b"\x00")
    if nul != -1:
        chunk = chunk[:nul]
    return chunk.decode("ascii", errors="replace")


def extract_timestamp(raw: bytes) -> dict:
    t_str = read_cstr(raw, TIMESTAMP_TIME_OFF, 16)
    d_str = read_cstr(raw, TIMESTAMP_DATE_OFF, 16)
    return {
        "time": t_str,
        "date": d_str,
        "time_offset": f"0x{TIMESTAMP_TIME_OFF:06X}",
        "date_offset": f"0x{TIMESTAMP_DATE_OFF:06X}",
    }


def set_timestamp(raw: bytearray, time_str: str = None, date_str: str = None, avoid_same_as: dict = None) -> dict:
    """
    Updates the build timestamp at 0x08C218 ("HH:MM:SS") and 0x08C22C ("Mmm DD YYYY")
    so the camera's DestBin.bin SD-card auto-updater detects a newer/different build.
    """
    now = datetime.datetime.now()
    if time_str is None:
        time_str = now.strftime("%H:%M:%S")
    if date_str is None:
        date_str = now.strftime("%b %d %Y")
    # Ensure it strictly differs from the existing timestamp so DestBin.bin triggers!
    if avoid_same_as and time_str == avoid_same_as.get("time") and date_str == avoid_same_as.get("date"):
        now += datetime.timedelta(seconds=1)
        time_str = now.strftime("%H:%M:%S")
        date_str = now.strftime("%b %d %Y")

    tb = time_str.encode("ascii")[:8].ljust(9, b"\x00")
    db = date_str.encode("ascii")[:11].ljust(12, b"\x00")
    raw[TIMESTAMP_TIME_OFF : TIMESTAMP_TIME_OFF + len(tb)] = tb
    raw[TIMESTAMP_DATE_OFF : TIMESTAMP_DATE_OFF + len(db)] = db
    return {"time": time_str[:8], "date": date_str[:11]}


def read_cfw_metadata(raw: bytes):
    """Reads optional CFW1/CFW2 metadata tag embedded by this SDK."""
    hdr = raw[CFW_META_FLASH : CFW_META_FLASH + CFW_META_SIZE]
    if hdr[:4] not in (b"CFW1", b"CFW2"):
        hdr = raw[CFW_META_OLD_FLASH : CFW_META_OLD_FLASH + CFW_META_SIZE]
    if hdr[:4] not in (b"CFW1", b"CFW2"):
        hdr = raw[CFW_META_LEGACY_FLASH : CFW_META_LEGACY_FLASH + CFW_META_LEGACY_SIZE]
        if hdr[:4] not in (b"CFW1", b"CFW2"):
            return None
    count = hdr[4]
    uv_swap = bool(hdr[5])
    aspect_id = hdr[6] if hdr[:4] == b"CFW2" else 0
    osd_on = bool(hdr[7]) if hdr[:4] == b"CFW2" else False
    ids_raw = hdr[8:].split(b"\x00")[0].decode("ascii", errors="replace")
    filter_ids = [x for x in ids_raw.split(",") if x]
    return {
        "magic": hdr[:4].decode("ascii"),
        "filter_count": count,
        "uv_swap": uv_swap,
        "aspect": ASPECT_NAMES.get(aspect_id, "original"),
        "osd_banner": osd_on,
        "filters": filter_ids,
    }


def read_date_imprint_mode(raw: bytes) -> str:
    w = struct.unpack_from("<I", raw, DATE_IMPRINT_FLASH)[0]
    if (w >> 26) == 0x00:
        return "settings-menu"
    return DATE_IMPRINT_MODES.get(w, f"custom(0x{w:08X})")


def inspect_firmware(bin_path: str) -> dict:
    raw = open(bin_path, "rb").read()
    if len(raw) < 0x90000 or raw[4:8] != b"BLDR":
        raise ValueError(f"{bin_path} is not a valid JT5295/AX3295B BLDR firmware image.")

    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]
    load_addr = struct.unpack_from("<I", raw, 0x20)[0]
    res_base = res_start_sec * SECTOR_SIZE
    first_off = struct.unpack_from("<I", raw, res_base)[0]
    res_count = first_off // 8

    ts = extract_timestamp(raw)
    cfw = read_cfw_metadata(raw)

    # Identify key strings
    soc_id = ""
    for m in re.finditer(rb"Ax3295[A-Za-z0-9._-]+", raw):
        soc_id = m.group(0).decode("ascii")
        break
    fw_id = ""
    for m in re.finditer(rb"JT5295[A-Za-z0-9._-]+", raw):
        fw_id = m.group(0).decode("ascii")
        break
    lcd_id = ""
    for m in re.finditer(rb"st77\w+|ili9\w+|nv30\w+", raw, re.IGNORECASE):
        lcd_id = m.group(0).decode("ascii")
        break

    # Quick JPEG integrity check for SPI read glitches in resources
    bad_jpegs = []
    for i in range(res_count):
        rel, sz = struct.unpack_from("<II", raw, res_base + i * 8)
        blob = raw[res_base + rel : res_base + rel + sz]
        if blob.startswith(b"\xff\xd8\xff") and not blob.rstrip(b"\x00\xff").endswith(b"\xff\xd9"):
            bad_jpegs.append(i)

    return {
        "file": bin_path,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest()[:16],
        "soc": soc_id or "JT5295 / AX3295B",
        "fw_id": fw_id or "unknown",
        "lcd": lcd_id or "unknown",
        "load_addr": f"0x{load_addr:08X}",
        "res_base": f"0x{res_base:06X}",
        "res_count": res_count,
        "timestamp": ts,
        "date_imprint": read_date_imprint_mode(raw),
        "cfw": cfw,
        "bad_jpegs": bad_jpegs,
    }


def _detect_ext(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF"):
        return ".wav"
    return ".bin"


def unpack_firmware(bin_path: str, out_dir: str) -> dict:
    raw = open(bin_path, "rb").read()
    if raw[4:8] != b"BLDR":
        raise ValueError(f"Expected BLDR magic at 0x04, got {raw[4:8]!r}")

    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_sec_count = struct.unpack_from("<I", raw, 0x1C)[0]
    load_addr = struct.unpack_from("<I", raw, 0x20)[0]
    code_sec_count = struct.unpack_from("<I", raw, 0x28)[0]
    res_base = res_start_sec * SECTOR_SIZE

    os.makedirs(out_dir, exist_ok=True)
    res_dir = os.path.join(out_dir, "resources")
    os.makedirs(res_dir, exist_ok=True)

    bldr_name = "bootloader_0x00020000.bin"
    fw_name = f"firmware_or1k_0x{load_addr:08X}.bin"
    open(os.path.join(out_dir, bldr_name), "wb").write(raw[:SECTOR_SIZE])
    open(os.path.join(out_dir, fw_name), "wb").write(raw[SECTOR_SIZE:res_base])

    first_off = struct.unpack_from("<I", raw, res_base)[0]
    num_entries = first_off // 8
    entries = []
    for i in range(num_entries):
        rel_off, size = struct.unpack_from("<II", raw, res_base + i * 8)
        abs_off = res_base + rel_off
        blob = raw[abs_off : abs_off + size]
        fname = f"res_{i:02d}{_detect_ext(blob)}"
        open(os.path.join(res_dir, fname), "wb").write(blob)
        entries.append({
            "index": i,
            "file": fname,
            "orig_rel_offset": f"0x{rel_off:06X}",
            "orig_abs_offset": f"0x{abs_off:06X}",
            "size": size,
        })

    manifest = {
        "source": os.path.basename(bin_path),
        "flash_size": len(raw),
        "load_addr": f"0x{load_addr:08X}",
        "code_sec_count": code_sec_count,
        "res_start_sec": res_start_sec,
        "res_sec_count": res_sec_count,
        "timestamp": extract_timestamp(raw),
        "firmware_file": fw_name,
        "bootloader_file": bldr_name,
        "resources": entries,
    }
    open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8").write(json.dumps(manifest, indent=2))
    return manifest


def repack_firmware(in_dir: str, out_bin: str) -> int:
    manifest = json.load(open(os.path.join(in_dir, "manifest.json"), "r", encoding="utf-8"))
    bldr = bytearray(open(os.path.join(in_dir, manifest["bootloader_file"]), "rb").read())
    fw = open(os.path.join(in_dir, manifest["firmware_file"]), "rb").read()

    if len(bldr) != SECTOR_SIZE:
        raise ValueError("Bootloader must be exactly 512 bytes")
    if len(fw) % SECTOR_SIZE != 0:
        fw += b"\xff" * (SECTOR_SIZE - (len(fw) % SECTOR_SIZE))

    res_base = SECTOR_SIZE + len(fw)
    res_start_sec = res_base // SECTOR_SIZE

    entries = manifest["resources"]
    table = bytearray()
    payload = bytearray()
    cur_off = len(entries) * 8
    for e in entries:
        blob = open(os.path.join(in_dir, "resources", e["file"]), "rb").read()
        table += struct.pack("<II", cur_off, len(blob))
        payload += blob
        cur_off += len(blob)

    res_total = len(table) + len(payload)
    res_sec_count = (res_total + SECTOR_SIZE - 1) // SECTOR_SIZE

    struct.pack_into("<I", bldr, 0x18, res_start_sec)
    struct.pack_into("<I", bldr, 0x1C, res_sec_count)

    image = bytearray(bldr) + fw + table + payload
    flash_size = manifest.get("flash_size", FLASH_SIZE)
    if len(image) > flash_size:
        raise ValueError(f"Repacked image ({len(image)} B) exceeds flash size ({flash_size} B)")
    image += b"\xff" * (flash_size - len(image))

    os.makedirs(os.path.dirname(os.path.abspath(out_bin)), exist_ok=True)
    open(out_bin, "wb").write(image)
    return len(bldr) + len(fw) + res_total


def _jpeg_dims(blob: bytes):
    i = 2
    n = len(blob)
    while i < n - 9:
        if blob[i] != 0xFF:
            i += 1
            continue
        m = blob[i + 1]
        if m in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack_from(">HH", blob, i + 5)
            return w, h
        if m in (0xD9, 0xDA):
            break
        l = struct.unpack_from(">H", blob, i + 2)[0]
        i += 2 + l
    return 0, 0


RESOURCE_ROLES = {
    21: ("Boot Logo (Power-On)", "boot", 160, 80),
    20: ("Shutdown Logo (Power-Off)", "boot", 160, 80),
    24: ("Settings Menu Background", "screen", 320, 240),
    0: ("Photo Overlay #9 (res_00)", "overlay", 640, 480),
    1: ("Photo Overlay #8 (res_01)", "overlay", 640, 480),
    2: ("Photo Overlay #7 (res_02)", "overlay", 640, 480),
    3: ("Photo Overlay #6 (res_03)", "overlay", 640, 480),
    4: ("Photo Overlay #5 (res_04)", "overlay", 640, 480),
    5: ("Photo Overlay #4 (res_05)", "overlay", 640, 480),
    6: ("Photo Overlay #3 (res_06)", "overlay", 640, 480),
    7: ("Photo Overlay #2 (res_07)", "overlay", 640, 480),
    8: ("Photo Overlay #1 (res_08)", "overlay", 640, 480),
}


def list_jpeg_resources(bin_path: str) -> list:
    raw = open(bin_path, "rb").read()
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_base = res_start_sec * SECTOR_SIZE
    first_off = struct.unpack_from("<I", raw, res_base)[0]
    num_entries = first_off // 8
    out = []
    for i in range(num_entries):
        rel, sz = struct.unpack_from("<II", raw, res_base + i * 8)
        blob = raw[res_base + rel : res_base + rel + sz]
        if blob.startswith(b"\xff\xd8\xff"):
            w, h = _jpeg_dims(blob)
            role, cat, rw, rh = RESOURCE_ROLES.get(i, (f"UI Splash Screen (res_{i:02d})", "screen", w or 320, h or 240))
            out.append({
                "index": i,
                "name": role,
                "category": cat,
                "width": w,
                "height": h,
                "req_width": rw,
                "req_height": rh,
                "size": sz,
            })
    return out


def extract_resource_blob(bin_path: str, index: int) -> bytes:
    raw = open(bin_path, "rb").read()
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    res_base = res_start_sec * SECTOR_SIZE
    first_off = struct.unpack_from("<I", raw, res_base)[0]
    num_entries = first_off // 8
    if not (0 <= index < num_entries):
        raise IndexError(f"Resource index {index} out of range (0..{num_entries-1})")
    rel, sz = struct.unpack_from("<II", raw, res_base + index * 8)
    return raw[res_base + rel : res_base + rel + sz]


def apply_resource_overrides(raw: bytearray, overrides: dict) -> bytearray:
    """
    Replaces any resource indices present in `overrides` ({int_index: bytes_blob}).
    Uses safe IN-PLACE slot replacement whenever every override fits inside its
    original slot size, leaving BLDR (0x000..0x1FF), res_sec_count (0x1C), and
    NVRAM (0x189A00+) 100% untouched. Falls back to repacking only if an override
    exceeds its original slot, while still preserving NVRAM beyond res_end.
    """
    if not overrides:
        return raw
    res_start_sec = struct.unpack_from("<I", raw, 0x18)[0]
    orig_res_sec = struct.unpack_from("<I", raw, 0x1C)[0]
    res_base = res_start_sec * SECTOR_SIZE
    orig_res_end = res_base + orig_res_sec * SECTOR_SIZE
    first_off = struct.unpack_from("<I", raw, res_base)[0]
    num_entries = first_off // 8

    # Check if all overrides fit strictly in-place
    can_inplace = True
    for idx, blob in overrides.items():
        if not (0 <= idx < num_entries):
            continue
        _, orig_sz = struct.unpack_from("<II", raw, res_base + idx * 8)
        if len(blob) > orig_sz:
            can_inplace = False
            break

    if can_inplace:
        for idx, blob in overrides.items():
            if not (0 <= idx < num_entries):
                continue
            rel, orig_sz = struct.unpack_from("<II", raw, res_base + idx * 8)
            abs_off = res_base + rel
            raw[abs_off : abs_off + len(blob)] = blob
            if len(blob) < orig_sz:
                raw[abs_off + len(blob) : abs_off + orig_sz] = b"\xff" * (orig_sz - len(blob))
            struct.pack_into("<II", raw, res_base + idx * 8, rel, len(blob))
        return raw

    blobs = []
    for i in range(num_entries):
        if i in overrides:
            blobs.append(overrides[i])
        else:
            rel, sz = struct.unpack_from("<II", raw, res_base + i * 8)
            blobs.append(bytes(raw[res_base + rel : res_base + rel + sz]))

    table = bytearray()
    payload = bytearray()
    cur_off = num_entries * 8
    for b in blobs:
        table += struct.pack("<II", cur_off, len(b))
        payload += b
        cur_off += len(b)

    res_total = len(table) + len(payload)
    if res_base + res_total > len(raw):
        raise ValueError(
            f"Custom images exceed 2 MiB SPI flash by {(res_base + res_total) - len(raw)} bytes! "
            "Use slightly lower JPEG quality or smaller files."
        )

    res_sec_count = (res_total + SECTOR_SIZE - 1) // SECTOR_SIZE
    struct.pack_into("<I", raw, 0x1C, res_sec_count)
    raw[res_base : res_base + res_total] = table + payload
    # Only erase unused space up to orig_res_end so NVRAM beyond orig_res_end is preserved!
    if res_base + res_total < orig_res_end:
        raw[res_base + res_total : orig_res_end] = b"\xff" * (orig_res_end - (res_base + res_total))
    return raw


def make_silent_wav_16k() -> bytes:
    """Returns a valid DMA-safe silent 16 kHz 16-bit mono PCM WAV (4096 B silence = 0.128 s)."""
    pcm_len = 4096
    return (
        b"RIFF" + struct.pack("<I", 36 + pcm_len) + b"WAVE"
        + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
        + b"data" + struct.pack("<I", pcm_len) + (b"\x00" * pcm_len)
    )


def strip_languages_to_english(r23_blob: bytes) -> bytes:
    """
    Shrinks res_23.bin ('MX' 15-language string table) from ~93 KB to ~6 KB by
    keeping only English (lang[0]) and pointing all 15 language table entries
    to English (offset 0x200) so any previously saved NVRAM language still
    renders cleanly in English.
    """
    if len(r23_blob) < 0x200 or r23_blob[:2] != b"MX":
        return r23_blob
    n_lang = r23_blob[3]
    if n_lang < 2:
        return r23_blob
    _, eng_off = struct.unpack_from("<II", r23_blob, 8)
    _, next_off = struct.unpack_from("<II", r23_blob, 16)
    if eng_off != 0x200 or next_off <= eng_off or next_off > len(r23_blob):
        return r23_blob
    out = bytearray(r23_blob[:next_off])
    struct.pack_into("<I", out, 4, len(out))
    for i in range(n_lang):
        struct.pack_into("<I", out, 8 + i * 8 + 4, eng_off)
    return bytes(out)
