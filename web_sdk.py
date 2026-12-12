#!/usr/bin/env python3
"""
Toy Camera Studio — Local Web UI for the JT5295 / AX3295B Custom Firmware SDK.

Zero external dependencies (uses Python stdlib http.server + sdk/).
Run:
  py web_sdk.py
Then open http://127.0.0.1:8765 in your browser.
"""
import base64
import json
import os
import struct
import tempfile
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sdk.filters import (
    DEFAULT_SELECTION,
    load_filter_catalog,
    make_test_scene_nv12,
    nv12_to_rgb,
    write_png,
)
from sdk.firmware import (
    extract_resource_blob,
    extract_timestamp,
    inspect_firmware,
    list_jpeg_resources,
    set_timestamp,
)
from sdk.or1k import simulate_or1k
from sdk.patcher import ENGINE_ADDR, MAX_FILTERS, assemble_engine, build_custom_firmware

HOST = "127.0.0.1"
PORT = 8765
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT_DIR, "web")
OUT_DIR = os.path.join(ROOT_DIR, "out")
CUSTOM_RES_DIR = os.path.join(ROOT_DIR, "custom_resources")
CUSTOM_JSON = os.path.join(ROOT_DIR, "filters_custom.json")

# Cache rendered single-filter PNG thumbnails in memory for snappy UI
_THUMB_CACHE = {}
_BASE_SCENE = None


def _get_base_scene(uv_swap=False):
    global _BASE_SCENE
    if _BASE_SCENE is None:
        _BASE_SCENE = make_test_scene_nv12(96, 64, uv_swap=False)
    if uv_swap:
        return make_test_scene_nv12(96, 64, uv_swap=True)
    return _BASE_SCENE


def render_single_filter_png_bytes(f: dict, uv_swap: bool = False) -> bytes:
    key = (json.dumps(f, sort_keys=True), uv_swap)
    if key in _THUMB_CACHE:
        return _THUMB_CACHE[key]
    engine = assemble_engine([f], uv_swap=uv_swap, aspect="original", osd_banner=False)
    by, buv = _get_base_scene(uv_swap)
    yb, uvb = bytearray(by), bytearray(buv)
    simulate_or1k(engine, ENGINE_ADDR, yb, uvb, 96, 64, 0)
    rgb = nv12_to_rgb(yb, uvb, 96, 64, uv_swap=uv_swap)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        write_png(tmp_path, 96, 64, rgb)
        data = open(tmp_path, "rb").read()
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    _THUMB_CACHE[key] = data
    return data


def render_original_png_bytes() -> bytes:
    if ("__orig__", False) in _THUMB_CACHE:
        return _THUMB_CACHE[("__orig__", False)]
    by, buv = _get_base_scene(False)
    rgb = nv12_to_rgb(by, buv, 96, 64, uv_swap=False)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        write_png(tmp_path, 96, 64, rgb)
        data = open(tmp_path, "rb").read()
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    _THUMB_CACHE[("__orig__", False)] = data
    return data


def load_staged_resource_overrides() -> dict:
    overrides = {}
    if not os.path.isdir(CUSTOM_RES_DIR):
        return overrides
    for fn in os.listdir(CUSTOM_RES_DIR):
        if fn.startswith("res_") and fn.endswith(".jpg"):
            try:
                idx = int(fn[4:-4])
                overrides[idx] = open(os.path.join(CUSTOM_RES_DIR, fn), "rb").read()
            except ValueError:
                pass
    return overrides


def list_workspace_bins():
    bins = []
    for folder in [ROOT_DIR, OUT_DIR]:
        if not os.path.isdir(folder):
            continue
        for fn in sorted(os.listdir(folder)):
            if fn.lower().endswith(".bin"):
                full = os.path.join(folder, fn)
                if os.path.isfile(full) and os.path.getsize(full) == 2 * 1024 * 1024:
                    rel = os.path.relpath(full, ROOT_DIR).replace("\\", "/")
                    bins.append(rel)
    return bins


def resolve_safe_path(rel_path: str) -> str:
    full = os.path.abspath(os.path.join(ROOT_DIR, rel_path))
    if not full.startswith(ROOT_DIR):
        raise ValueError("Invalid path outside workspace")
    if not os.path.isfile(full):
        raise FileNotFoundError(f"File not found: {rel_path}")
    return full


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Keep console clean

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, ctype: str, filename: str = None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n)
        return json.loads(raw.decode("utf-8")) if raw else {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/" or path == "/index.html":
                html = open(os.path.join(WEB_DIR, "index.html"), "rb").read()
                self._send_bytes(html, "text/html; charset=utf-8")
                return

            if path == "/api/workspace-bins":
                self._send_json({"bins": list_workspace_bins(), "max_filters": MAX_FILTERS, "default_selection": DEFAULT_SELECTION})
                return

            if path == "/api/filters":
                catalog = load_filter_catalog(CUSTOM_JSON)
                self._send_json({"filters": list(catalog.values()), "max_filters": MAX_FILTERS, "default_selection": DEFAULT_SELECTION})
                return

            if path == "/api/inspect":
                rel = qs.get("file", [""])[0]
                full = resolve_safe_path(rel)
                info = inspect_firmware(full)
                info["file"] = rel
                self._send_json(info)
                return

            if path == "/api/thumb":
                fid = qs.get("id", [""])[0]
                if fid == "__orig__":
                    self._send_bytes(render_original_png_bytes(), "image/png")
                    return
                catalog = load_filter_catalog(CUSTOM_JSON)
                if fid not in catalog:
                    self._send_json({"error": f"Unknown filter {fid}"}, 404)
                    return
                self._send_bytes(render_single_filter_png_bytes(catalog[fid]), "image/png")
                return

            if path == "/api/resources":
                rel = qs.get("file", [""])[0]
                full = resolve_safe_path(rel)
                items = list_jpeg_resources(full)
                overrides = load_staged_resource_overrides()
                for it in items:
                    it["overridden"] = it["index"] in overrides
                    if it["overridden"]:
                        it["size"] = len(overrides[it["index"]])
                self._send_json({"resources": items, "override_count": len(overrides)})
                return

            if path == "/api/resource-img":
                rel = qs.get("file", [""])[0]
                idx = int(qs.get("idx", ["-1"])[0])
                ov_path = os.path.join(CUSTOM_RES_DIR, f"res_{idx:02d}.jpg")
                if os.path.isfile(ov_path):
                    blob = open(ov_path, "rb").read()
                else:
                    full = resolve_safe_path(rel)
                    blob = extract_resource_blob(full, idx)
                self._send_bytes(blob, "image/jpeg")
                return

            if path.startswith("/api/download/"):
                fname = os.path.basename(path[len("/api/download/"):])
                full = resolve_safe_path(os.path.join("out", fname))
                ctype = "image/png" if fname.lower().endswith(".png") else "application/octet-stream"
                self._send_bytes(open(full, "rb").read(), ctype, filename=fname)
                return

            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/upload-bin":
                data = self._read_json()
                fname = os.path.basename(data.get("filename", "uploaded.Bin"))
                if not fname.lower().endswith(".bin"):
                    fname += ".Bin"
                raw = base64.b64decode(data["b64"])
                if len(raw) != 2 * 1024 * 1024 or raw[4:8] != b"BLDR":
                    self._send_json({"error": "Expected a valid 2 MiB JT5295/AX3295B BLDR .Bin dump"}, 400)
                    return
                dst = os.path.join(ROOT_DIR, fname)
                open(dst, "wb").write(raw)
                info = inspect_firmware(dst)
                info["file"] = fname
                self._send_json({"saved": fname, "info": info, "bins": list_workspace_bins()})
                return

            if path == "/api/bump-timestamp":
                data = self._read_json()
                full = resolve_safe_path(data["file"])
                raw = bytearray(open(full, "rb").read())
                old_ts = extract_timestamp(raw)
                new_ts = set_timestamp(
                    raw,
                    time_str=data.get("set_time") or None,
                    date_str=data.get("set_date") or None,
                    avoid_same_as=old_ts,
                )
                os.makedirs(OUT_DIR, exist_ok=True)
                out_path = os.path.join(OUT_DIR, "DestBin.bin")
                open(out_path, "wb").write(raw)
                self._send_json({
                    "old_timestamp": old_ts,
                    "new_timestamp": new_ts,
                    "download_url": "/api/download/DestBin.bin",
                })
                return

            if path == "/api/preview-custom":
                data = self._read_json()
                f = data["filter"]
                uv_swap = bool(data.get("uv_swap", False))
                png = render_single_filter_png_bytes(f, uv_swap=uv_swap)
                self._send_json({"png_b64": base64.b64encode(png).decode("ascii")})
                return

            if path == "/api/save-custom-filter":
                data = self._read_json()
                f = data["filter"]
                fid = f.get("id", "").strip()
                if not fid or not all(c.isalnum() or c in "_-" for c in fid):
                    self._send_json({"error": "Filter ID must be alphanumeric/underscore/hyphen"}, 400)
                    return
                existing = []
                if os.path.exists(CUSTOM_JSON):
                    existing = json.load(open(CUSTOM_JSON, "r", encoding="utf-8"))
                existing = [x for x in existing if x.get("id") != fid]
                existing.append(f)
                open(CUSTOM_JSON, "w", encoding="utf-8").write(json.dumps(existing, indent=2))
                _THUMB_CACHE.clear()
                catalog = load_filter_catalog(CUSTOM_JSON)
                self._send_json({"saved": fid, "filters": list(catalog.values())})
                return

            if path == "/api/upload-resource":
                data = self._read_json()
                idx = int(data["index"])
                raw = base64.b64decode(data["b64"])
                if not raw.startswith(b"\xff\xd8\xff"):
                    self._send_json({"error": "Expected a valid JPEG image"}, 400)
                    return
                os.makedirs(CUSTOM_RES_DIR, exist_ok=True)
                open(os.path.join(CUSTOM_RES_DIR, f"res_{idx:02d}.jpg"), "wb").write(raw)
                self._send_json({"saved": idx, "size": len(raw)})
                return

            if path == "/api/reset-resource":
                data = self._read_json()
                idx = int(data["index"])
                ov_path = os.path.join(CUSTOM_RES_DIR, f"res_{idx:02d}.jpg")
                if os.path.isfile(ov_path):
                    os.remove(ov_path)
                self._send_json({"reset": idx})
                return

            if path == "/api/build":
                data = self._read_json()
                full = resolve_safe_path(data["base"])
                filter_ids = data.get("filters", [])
                catalog = load_filter_catalog(CUSTOM_JSON)
                selected = []
                for fid in filter_ids:
                    if fid not in catalog:
                        self._send_json({"error": f"Unknown filter ID: {fid}"}, 400)
                        return
                    selected.append(catalog[fid])
                if not (1 <= len(selected) <= MAX_FILTERS):
                    self._send_json({"error": f"Select between 1 and {MAX_FILTERS} filters"}, 400)
                    return

                overrides = load_staged_resource_overrides()
                res = build_custom_firmware(
                    base_bin=full,
                    selected_filters=selected,
                    out_dir=OUT_DIR,
                    uv_swap=bool(data.get("uv_swap", False)),
                    date_imprint=data.get("date_imprint", "stock"),
                    date_style=data.get("date_style", "stock"),
                    aspect=data.get("aspect", "original"),
                    dither=data.get("dither", "medium"),
                    osd_banner=bool(data.get("osd_banner", True)),
                    enable_overlays=bool(data.get("enable_overlays", False)),
                    video_filters=bool(data.get("video_filters", True)),
                    strip_languages=bool(data.get("strip_languages", True)),
                    mute_audio=bool(data.get("mute_audio", True)),
                    resource_overrides=overrides if overrides else None,
                    bump_timestamp=bool(data.get("bump_timestamp", True)),
                    custom_time=data.get("set_time") or None,
                    custom_date=data.get("set_date") or None,
                    render_preview=True,
                )
                self._send_json({
                    "engine_bytes": res["engine_bytes"],
                    "engine_free": res["engine_free"],
                    "orig_timestamp": res["orig_timestamp"],
                    "new_timestamp": res["new_timestamp"],
                    "date_imprint": res["date_imprint"],
                    "date_style": res["date_style"],
                    "aspect": res["aspect"],
                    "dither": res["dither"],
                    "osd_banner": res["osd_banner"],
                    "video_filters": res["video_filters"],
                    "strip_languages": res["strip_languages"],
                    "mute_audio": res["mute_audio"],
                    "flash_saved_bytes": res["flash_saved_bytes"],
                    "custom_resources": len(overrides),
                    "sim_stats": [
                        {"slot": s[0], "id": s[1], "name": s[2], "steps": s[3], "est_ms": round(s[4], 1)}
                        for s in res["sim_stats"]
                    ],
                    "downloads": {
                        "sd_bin": "/api/download/DestBin.bin",
                        "spi_bin": "/api/download/custom_firmware.Bin",
                        "preview_png": "/api/download/filter_preview.png",
                    },
                    "bins": list_workspace_bins(),
                })
                return

            self._send_json({"error": "Not found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)


def main():
    url = f"http://{HOST}:{PORT}"
    srv = ThreadingHTTPServer((HOST, PORT), StudioHandler)
    print(f"Toy Camera Studio running at {url}")
    print("Press Ctrl+C to stop.")
    if os.environ.get("NO_BROWSER") != "1":
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
