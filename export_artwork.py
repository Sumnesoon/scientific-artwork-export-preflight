#!/usr/bin/env python3
import argparse
import io
import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import unicodedata
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.colors import to_rgb
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.path import Path as MplPath
from matplotlib.text import Text
from matplotlib.transforms import Bbox
import numpy as np
from PIL import Image

try:
    import pymupdf as fitz
except Exception:
    try:
        import fitz
    except Exception:
        fitz = None
try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None
try:
    from fontTools.ttLib import TTFont
except Exception:
    TTFont = None

def clean(value):
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())

def lookup(mapping, *names, default=None):
    if not isinstance(mapping, dict):
        return default
    source = {clean(k): v for k, v in mapping.items()}
    for name in names:
        key = clean(name)
        if key in source and source[key] is not None:
            return source[key]
    return default

def has_key(mapping, *names):
    if not isinstance(mapping, dict):
        return False
    keys = {clean(k) for k in mapping}
    return any(clean(n) in keys for n in names)

def truth(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    s = clean(value)
    if s in {"true", "yes", "required", "on", "transparent", "embed", "embedded", "preserve", "allow", "enabled", "selectable"}:
        return True
    if s in {"false", "no", "opaque", "off", "none", "flatten", "white", "forbidden", "disabled", "notrequired"}:
        return False
    return default

def num(value, default=None):
    if value is None:
        return default
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(value))
    return float(m.group(0)) if m else default

def normalize_size(value, default_unit="mm"):
    if isinstance(value, dict):
        unit = lookup(value, "unit", "units", "length_unit", default=default_unit)
        w = lookup(value, "width", "w", "width_mm", "width_cm", "width_in", "width_inch", "width_px")
        h = lookup(value, "height", "h", "height_mm", "height_cm", "height_in", "height_inch", "height_px")
        for key, u in (("width_mm", "mm"), ("height_mm", "mm"), ("width_cm", "cm"), ("height_cm", "cm"), ("width_in", "inch"), ("width_inch", "inch"), ("height_in", "inch"), ("height_inch", "inch"), ("width_px", "px"), ("height_px", "px")):
            if has_key(value, key):
                unit = u
                break
        return (num(w, None), num(h, None), str(unit).lower())
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        nums = [num(v, None) for v in value[:2]]
        if all(v is not None for v in nums):
            unit = str(value[2]).lower() if len(value) > 2 else default_unit
            return (nums[0], nums[1], unit)
    if isinstance(value, str):
        m = re.search(r"([-+]?\d+(?:\.\d+)?)\s*(?:mm|cm|in|inch|px)?\s*[x×, ]\s*([-+]?\d+(?:\.\d+)?)\s*(mm|cm|in|inch|px)?", value, re.I)
        if m:
            unit = (m.group(3) or re.search(r"(mm|cm|in|inch|px)", value, re.I).group(1) if re.search(r"(mm|cm|in|inch|px)", value, re.I) else default_unit)
            return (float(m.group(1)), float(m.group(2)), str(unit).lower())
    return None

def size_to_mm(size_tuple, dpi):
    if not size_tuple:
        return None, None
    w, h, unit = size_tuple
    factor = {"mm": 1.0, "cm": 10.0, "in": 25.4, "inch": 25.4, "inches": 25.4, "px": 25.4 / dpi if dpi else None}.get(unit)
    if factor is None:
        factor = 1.0 if unit in (None, "", "none") else None
    if factor is None:
        return w, h
    return (w * factor if w is not None else None), (h * factor if h is not None else None)

SECTION_NAMES = ("dimensions", "physical_size", "size", "raster", "vector", "requirements", "export", "page", "output")
CAMERA_NAMES = ("camera_insert", "embedded_image", "raster_insert", "image_insert", "embedded_raster", "images")
METADATA_KEYS = set(map(clean, """
case_id caseid case_version caseversion description desc notes note title name task task_id taskid
output_contract outputcontract prompt instruction instructions author date created created_by metadata meta
language locale source topic category tags id version origin input output_dir outputdir template
""".split()))

ALIASES = {
    "file_name": ["filename", "output_filename", "file", "artwork"],
    "width_mm": ["width", "figure_width_mm", "physical_width_mm"],
    "height_mm": ["height", "figure_height_mm", "physical_height_mm"],
    "resolution_dpi": ["dpi", "resolution", "target_dpi", "raster_dpi"],
    "color_mode": ["mode", "color", "colour", "colour_mode"],
    "color_space": ["colour_space", "colorspace"],
    "compression": ["tiff_compression", "compress"],
    "transparent_background": ["transparent", "transparency", "transparency_background"],
    "file_bytes": ["file_size", "filesize", "size_bytes", "max_file_bytes", "file_size_bytes"],
    "size_mb": ["file_size_mb", "size_in_mb"],
    "minimum_font_pt": ["min_font_pt", "min_font", "minimum_print_pt", "font_min_pt", "min_font_size_pt", "minimum_font_size_pt"],
    "min_line_pt": ["min_line", "min_line_width_pt", "minimum_linewidth_pt", "minimum_line_pt"],
    "minimum_data_line_pt": ["min_data_line_pt", "minimum_data_linewidth_pt", "min_data_line_width_pt"],
    "embedded_fonts": ["font_embedding", "embed_fonts", "embedded_font", "fonts_embedded", "require_embedded_fonts"],
    "font_family": ["font", "fonts", "font_name"],
    "no_type3": ["no_type_3", "no_type3_fonts"],
    "vector_content": ["vector", "vectors", "require_vector", "preserve_vector", "keep_vectors", "vector_required"],
    "editable_data_paths": ["data_paths", "editable_paths"],
    "camera_width_px": ["image_width_px", "embedded_image_width_px", "width_px"],
    "camera_height_px": ["image_height_px", "embedded_image_height_px", "height_px"],
    "camera_effective_ppi": ["minimum_effective_ppi", "min_effective_ppi", "effective_ppi", "embedded_raster_resolution_dpi", "min_image_dpi", "min_raster_dpi"],
    "camera_orientation_and_detail": ["orientation_and_detail", "preserve_orientation", "image_orientation"],
    "layout_text_bounds": ["label_clearance", "text_within_page", "text_bounds", "clipping", "text_clipping"],
    "readable_nonblank": ["renderable_nonblank", "nonblank", "readable", "renderable"],
}
ALIAS_TO_CANONICAL = {}
for _canon, _alist in ALIASES.items():
    ALIAS_TO_CANONICAL[clean(_canon)] = _canon
    for _a in _alist:
        ALIAS_TO_CANONICAL[clean(_a)] = _canon

RECOGNIZED_KEYS = set()
for _canon, _alist in ALIASES.items():
    RECOGNIZED_KEYS.add(clean(_canon))
    RECOGNIZED_KEYS.update(clean(a) for a in _alist)
RECOGNIZED_KEYS.update(set(map(clean, """
format file_format file_name filename output_filename
size_mm dimensions_mm width_mm height_mm figure_width_mm figure_height_mm width_cm height_cm width_in width_inch height_in height_inch width_px height_px width height unit units
dpi resolution_dpi target_dpi raster_dpi resolution ppi
mode color_mode color_space colour_mode colour_space color colour_mode compression tiff_compression compress
transparent transparency transparent_background background background_color
font_family fonts font min_font_pt min_font_size_pt minimum_font_size_pt minimum_font_pt minimum_print_pt max_font_pt maximum_print_pt max_font_size_pt
min_line_pt min_line_width_pt min_linewidth_pt minimum_linewidth_pt minimum_data_line_pt min_data_line_pt min_data_line_width_pt
require_vector preserve_vector vector_required keep_vectors vector vectorial editable layout
pages page_count physical_size_tolerance_mm size_tolerance_mm tolerance_mm
max_file_bytes max_file_size_bytes max_bytes file_size_limit_bytes max_file_size_mb max_size_mb max_mb max_file_size_kb max_size_kb max_kb max_file_size max_size file_size_limit
no_type3 no_type_3 embed_fonts embedded_fonts fonts_embedded font_embedding require_embedded_fonts embedded_truetype_or_cid
text_selectable selectable_text selectable
keep_native_pixel_dimensions preserve_native_pixels native_pixels preserve_orientation keep_orientation minimum_effective_ppi min_effective_ppi minimum_ppi min_ppi min_dpi min_image_dpi min_effective_dpi min_raster_dpi
preflight_metrics report_metrics case_id output_contract description notes title case_version
camera_insert embedded_image raster_insert image_insert embedded_raster images
dimensions physical_size size raster vector requirements export page output
file_format output_filename filename
""".split())))
FONT_KEYS = set(map(clean, """
family font_family name font families embed embedded embed_fonts require_embedded embedded_fonts fonts_embedded font_embedding require_embedded_fonts
minimum_print_pt minimum_font_pt min_font_pt min_size_pt minimum_size_pt min_font_size_pt maximum_print_pt max_font_pt embedded_truetype_or_cid text_selectable selectable_text selectable no_type3 no_type_3
""".split()))
CAMERA_KEYS = set(map(clean, """
keep_native_pixel_dimensions preserve_native_pixels native_pixels preserve_orientation keep_orientation minimum_effective_ppi min_effective_ppi minimum_ppi min_ppi min_dpi min_image_dpi min_effective_dpi min_raster_dpi
""".split()))

def flatten_config(cfg):
    merged = dict(cfg)
    for group in SECTION_NAMES:
        sec = cfg.get(group)
        if isinstance(sec, dict):
            for k, v in sec.items():
                merged.setdefault(k, v)
    return merged

def parse_mode(raw):
    if raw is None:
        return "RGB", "RGB"
    s = clean(raw)
    if s in {"gray", "grey", "grayscale", "greyscale", "l"}:
        return "L", "L"
    if s in {"rgb", "rgb24", "truecolor", "truecolour"}:
        return "RGB", "RGB"
    if s in {"rgba", "rgb32"}:
        return "RGBA", "RGBA"
    if s in {"cmyk", "cmy"}:
        return "CMYK", "CMYK"
    if s in {"1", "binary", "bitmap", "bw", "mono", "monochrome"}:
        return "1", "1"
    return str(raw).upper(), str(raw).upper()

def normalize_compression(raw):
    if raw is None:
        return "lzw", "tiff_lzw"
    s = clean(raw)
    mapping = {
        "lzw": "tiff_lzw", "tifflzw": "tiff_lzw",
        "none": "raw", "raw": "raw", "uncompressed": "raw", "nocompression": "raw",
        "zip": "tiff_adobe_deflate", "deflate": "tiff_adobe_deflate", "adobe_deflate": "tiff_adobe_deflate",
        "tiffdeflate": "tiff_adobe_deflate", "tiffadobedeflate": "tiff_adobe_deflate",
        "packbits": "packbits", "tiffpackbits": "packbits",
        "group4": "group4", "ccittgroup4": "group4", "g4": "group4",
        "jpeg": "jpeg", "jpg": "jpeg", "tiffjpeg": "jpeg",
    }
    pil = mapping.get(s, str(raw).lower())
    return str(raw), pil

def parse_requirements(cfg):
    merged = flatten_config(cfg)
    dpi = num(lookup(merged, "dpi", "resolution_dpi", "target_dpi", "raster_dpi", "resolution", "ppi", default=300), 300)
    width_mm = height_mm = None
    for key in ("size_mm", "dimensions_mm", "physical_size", "size", "dimensions"):
        if has_key(merged, key):
            v = lookup(merged, key)
            if key in ("size_mm", "dimensions_mm") and isinstance(v, (list, tuple, str)):
                st = normalize_size(v, "mm")
            elif isinstance(v, dict):
                st = normalize_size(v, "mm")
            elif isinstance(v, str):
                st = normalize_size(v, "mm")
            else:
                st = None
            if st:
                w, h = size_to_mm(st, dpi)
                width_mm = width_mm if width_mm is not None else w
                height_mm = height_mm if height_mm is not None else h
    for wkey, hkey, unit in (
        (("width_mm", "figure_width_mm"), ("height_mm", "figure_height_mm"), "mm"),
        (("width_cm",), ("height_cm",), "cm"),
        (("width_in", "width_inch"), ("height_in", "height_inch"), "inch"),
        (("width_px",), ("height_px",), "px"),
    ):
        if width_mm is None and lookup(merged, *wkey) is not None:
            st = (num(lookup(merged, *wkey)), None, unit)
            width_mm = size_to_mm(st, dpi)[0]
        if height_mm is None and lookup(merged, *hkey) is not None:
            st = (None, num(lookup(merged, *hkey)), unit)
            height_mm = size_to_mm(st, dpi)[1]
    if width_mm is None or height_mm is None:
        unit = str(lookup(merged, "unit", "units", "length_unit", default="mm")).lower()
        wv = lookup(merged, "width")
        hv = lookup(merged, "height")
        if width_mm is None and wv is not None:
            width_mm = size_to_mm((num(wv), None, unit), dpi)[0]
        if height_mm is None and hv is not None:
            height_mm = size_to_mm((None, num(hv), unit), dpi)[1]

    name = lookup(merged, "file_name", "filename", "output_filename")
    if not isinstance(name, str) or Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("file_name must be a plain filename in the requirements JSON")
    fmt_raw = lookup(merged, "format", "file_format", default=Path(name).suffix[1:])
    fmt = str(fmt_raw).strip().upper()
    fmt = "TIFF" if fmt in ("TIF", "TIFF", "TIFFS") else fmt
    if fmt not in ("TIFF", "PDF", "EPS"):
        raise ValueError(f"Unsupported artwork format: {fmt}")
    expected_exts = {"TIFF": {".tif", ".tiff"}, "PDF": {".pdf"}, "EPS": {".eps"}}[fmt]
    if Path(name).suffix.lower() not in expected_exts:
        raise ValueError(f"file_name suffix {Path(name).suffix!r} disagrees with format {fmt}")

    fonts_raw = lookup(merged, "fonts", "font", default={})
    if isinstance(fonts_raw, str):
        fonts_dict = {"family": fonts_raw}
    elif isinstance(fonts_raw, dict):
        fonts_dict = fonts_raw
    else:
        fonts_dict = {}
    family = lookup(fonts_dict, "family", "font_family", "name", "font", "families", default=lookup(merged, "font_family", "font", "fonts"))
    if isinstance(family, str):
        families = [family]
    elif isinstance(family, (list, tuple)):
        families = [str(x) for x in family if str(x).strip()]
    else:
        families = []
    min_font = num(lookup(fonts_dict, "minimum_print_pt", "minimum_font_pt", "min_font_pt", "min_size_pt", "minimum_size_pt", "min_font_size_pt", default=lookup(merged, "min_font_pt", "min_font_size_pt", "minimum_font_size_pt", "minimum_font_pt")))
    max_font = num(lookup(fonts_dict, "maximum_print_pt", "max_font_pt", "max_size_pt", default=lookup(merged, "max_font_pt", "maximum_print_pt", "max_font_size_pt")))
    require_embed = lookup(fonts_dict, "embed", "embedded", "embed_fonts", "require_embedded", "embedded_fonts", "fonts_embedded", "font_embedding", "require_embedded_fonts", default=lookup(merged, "embed_fonts", "embedded_fonts", "fonts_embedded", "font_embedding", "require_embedded_fonts"))
    strict_fonts = truth(lookup(fonts_dict, "embedded_truetype_or_cid", default=lookup(merged, "embedded_truetype_or_cid", default=False)))
    text_selectable = lookup(fonts_dict, "text_selectable", "selectable_text", "selectable", default=lookup(merged, "text_selectable", "selectable_text", "selectable"))
    no_type3 = lookup(fonts_dict, "no_type3", "no_type_3", default=lookup(merged, "no_type3", "no_type_3"))

    min_line = num(lookup(merged, "min_line_pt", "min_line_width_pt", "min_linewidth_pt", "minimum_linewidth_pt", "minimum_line_pt"))
    min_data = num(lookup(merged, "minimum_data_line_pt", "min_data_line_pt", "min_data_line_width_pt"))
    layout = str(lookup(merged, "layout", default=""))
    preserve = truth(lookup(merged, "require_vector", "preserve_vector", "vector_required", "keep_vectors", default=False))
    if re.search(r"\b(?:vector|vectors|vectorial|editable)\b", layout, re.I):
        preserve = True
    pages = int(num(lookup(merged, "pages", "page_count", default=1), 1))
    tol = num(lookup(merged, "physical_size_tolerance_mm", "size_tolerance_mm", "tolerance_mm"))
    max_bytes = lookup(merged, "max_file_bytes", "max_file_size_bytes", "max_bytes", "file_size_limit_bytes")
    if max_bytes is not None:
        max_bytes = int(num(max_bytes, 0))
    for key, factor in (("max_file_size_mb", 1e6), ("max_size_mb", 1e6), ("max_mb", 1e6), ("max_file_size_kb", 1e3), ("max_size_kb", 1e3), ("max_kb", 1e3)):
        if has_key(merged, key):
            v = num(lookup(merged, key))
            if v is not None:
                max_bytes = int(v * factor) if max_bytes is None else min(max_bytes, int(v * factor))
    for key in ("max_file_size", "max_size", "file_size_limit"):
        if has_key(merged, key) and max_bytes is None:
            raw = str(lookup(merged, key))
            m = re.search(r"([\d.]+)\s*(mb|mib|kb|kib|bytes|b)?", raw, re.I)
            if m:
                factor = {"mb": 1e6, "mib": 1048576, "kb": 1e3, "kib": 1024, "b": 1, "bytes": 1, None: 1}.get((m.group(2) or "").lower(), 1)
                max_bytes = int(float(m.group(1)) * factor)

    transparent_given = has_key(merged, "transparent", "transparency", "transparent_background")
    transparent = truth(lookup(merged, "transparent", "transparency", "transparent_background", default=False))
    background_given = has_key(merged, "background", "background_color")
    background = lookup(merged, "background", "background_color", default="white")

    mode_raw = lookup(merged, "mode", "color_mode", "color_space", "colour_mode", "colour_space", default="RGB")
    mode_req, mode_actual = parse_mode(mode_raw)
    compression_given = has_key(merged, "compression", "tiff_compression")
    comp_raw, comp_pil = normalize_compression(lookup(merged, "compression", "tiff_compression", default="lzw"))
    if fmt == "TIFF":
        if transparent and mode_actual == "RGB":
            mode_actual = "RGBA"
        elif transparent and mode_actual == "L":
            mode_actual = "LA"
        elif comp_pil == "group4":
            mode_actual = "1"

    camera = {}
    camera_prefix = "camera"
    used_camera_key = None
    for key in CAMERA_NAMES:
        val = cfg.get(key) if isinstance(cfg.get(key), dict) else merged.get(key)
        if isinstance(val, dict):
            camera = val
            used_camera_key = key
            break
    if used_camera_key and used_camera_key != "camera_insert":
        camera_prefix = "image"
    camera_native = truth(lookup(camera, "keep_native_pixel_dimensions", "preserve_native_pixels", "native_pixels", default=lookup(merged, "preserve_native_pixels", "keep_native_pixel_dimensions", default=False)))
    camera_orient = truth(lookup(camera, "preserve_orientation", "keep_orientation", default=lookup(merged, "preserve_orientation", "keep_orientation", default=False)))
    camera_min_ppi = num(lookup(camera, "minimum_effective_ppi", "min_effective_ppi", "minimum_ppi", "min_ppi", "min_dpi", default=lookup(merged, "minimum_effective_ppi", "min_effective_ppi", "min_image_dpi", "min_effective_dpi", "min_raster_dpi")))

    preflight_metrics = lookup(merged, "preflight_metrics", "report_metrics", default="")
    req = {
        "file_name": name, "fmt": fmt, "width_mm": width_mm, "height_mm": height_mm, "dpi": dpi,
        "mode_raw": str(mode_raw), "mode_expected": mode_actual, "compression_raw": str(comp_raw),
        "compression_expected": comp_pil, "compression_given": compression_given,
        "transparent": transparent, "transparent_given": transparent_given, "background": background, "background_given": background_given,
        "families": families, "font_family": families[0] if families else None, "min_font_pt": min_font, "max_font_pt": max_font,
        "require_embed": require_embed, "strict_fonts": strict_fonts, "text_selectable": text_selectable, "no_type3": no_type3,
        "min_line_pt": min_line, "min_data_pt": min_data, "require_vector": preserve, "pages": pages, "physical_tolerance": tol,
        "max_bytes": max_bytes, "layout": layout, "preflight_metrics": preflight_metrics,
        "camera": camera, "camera_prefix": camera_prefix, "camera_native": camera_native, "camera_orient": camera_orient, "camera_min_ppi": camera_min_ppi,
        "fonts_dict": fonts_dict, "merged": merged, "raw": cfg,
    }
    return req

FALLBACK_FAMILIES = [
    "DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono", "Liberation Sans", "Liberation Serif",
    "Liberation Mono", "Noto Sans", "Noto Sans CJK SC", "Noto Sans CJK JP", "Noto Serif CJK SC",
    "WenQuanYi Micro Hei", "SimHei", "Microsoft YaHei", "Arial Unicode MS",
]

def available_families():
    names = set()
    for f in font_manager.fontManager.ttflist:
        names.add(f.name)
    return names

def apply_publication_rc(req=None):
    plt.rcParams.update({
        "pdf.fonttype": 42, "ps.fonttype": 42, "pdf.use14corefonts": False, "ps.useafm": False,
        "savefig.bbox": None, "path.simplify": False, "text.usetex": False,
        "figure.max_open_warning": 0,
    })
    if req is not None:
        if req["fmt"] != "TIFF" and (req["camera_native"] or req["camera_orient"]):
            plt.rcParams["image.composite_image"] = False
        if req["families"]:
            p = font_chain(req)[0]
            plt.rcParams.update({
                "mathtext.fontset": "custom", "mathtext.rm": p,
                "mathtext.it": p + ":italic", "mathtext.bf": p + ":bold",
                "mathtext.sf": p, "mathtext.tt": p, "mathtext.cal": p,
            })

def font_chain(req):
    avail = available_families()
    avail_map = {clean(x): x for x in avail}
    chain = []
    for fam in list(req["families"]) + FALLBACK_FAMILIES:
        resolved = avail_map.get(clean(fam), fam if fam in avail else None)
        if resolved and resolved not in chain:
            chain.append(resolved)
    return chain or ["DejaVu Sans"]

def displayed_text(fig):
    hidden = set()
    for ax in fig.axes:
        if not ax.get_visible():
            hidden.update(ax.findobj(Text))
        for axis in (ax.xaxis, ax.yaxis):
            if not ax.axison or not axis.get_visible():
                hidden.update(axis.findobj(Text))
                continue
            lo, hi = sorted(axis.get_view_interval())
            tol = abs(hi - lo) * 1e-10
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                if not (lo - tol <= tick.get_loc() <= hi + tol):
                    hidden.update((tick.label1, tick.label2))
    return [a for a in fig.findobj(Text) if a not in hidden and a.get_visible() and str(a.get_text()).strip()]

def meaningful_labels(fig):
    tick_labels = set()
    offsets = set()
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for tick in list(axis.get_major_ticks()) + list(axis.get_minor_ticks()):
                tick_labels.add(tick.label1)
                tick_labels.add(tick.label2)
            offsets.add(axis.get_offset_text())
    return [str(a.get_text()) for a in displayed_text(fig) if a not in tick_labels and a not in offsets]

def _figure_text_overlaps(fig, renderer, threshold=0.15):
    items = []
    seen = set()
    for t in displayed_text(fig):
        text = str(t.get_text())
        if not text.strip():
            continue
        try:
            b = t.get_window_extent(renderer)
        except Exception:
            continue
        if not (np.isfinite(b.extents).all() and b.width > 0 and b.height > 0):
            continue
        key = (text, round(b.x0, 1), round(b.y0, 1), round(b.x1, 1), round(b.y1, 1))
        if key in seen:
            continue
        seen.add(key)
        items.append((t, text, b, max(0.0, b.width) * max(0.0, b.height)))
    pairs = []
    for i, (ta, sa, ba, aa) in enumerate(items):
        for tb, sb, bb, ab in items[i + 1:]:
            ix0, iy0 = max(ba.x0, bb.x0), max(ba.y0, bb.y0)
            ix1, iy1 = min(ba.x1, bb.x1), min(ba.y1, bb.y1)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            ratio = (ix1 - ix0) * (iy1 - iy0) / max(1e-9, min(aa, ab))
            if ratio > threshold:
                pairs.append((ta, tb, round(float(ratio), 3)))
    return pairs

def apply_style_and_fit(fig, req, rt):
    if not hasattr(fig.canvas, "get_renderer"):
        FigureCanvasAgg(fig)
    chain = font_chain(req)
    min_font = req["min_font_pt"]
    max_font = req["max_font_pt"]
    min_line = req["min_line_pt"] or 0.0
    min_data = req["min_data_pt"] or 0.0
    data_lines = set()
    proxy_lines = set()
    for ax in fig.axes:
        for ln in ax.lines:
            data_lines.add(ln)
        leg = ax.get_legend()
        if leg:
            proxy_lines.update(leg.get_lines())
    for leg in fig.legends:
        proxy_lines.update(leg.get_lines())

    for artist in fig.findobj():
        if isinstance(artist, Line2D):
            lw = artist.get_linewidth()
            if lw and lw > 0:
                need = max(min_line, min_data if artist in data_lines or artist in proxy_lines else 0.0)
                if need and lw < need:
                    artist.set_linewidth(need)
            if artist in data_lines:
                artist.get_path().should_simplify = False
                if req["require_vector"]:
                    artist.set_rasterized(False)
            if artist.get_markeredgewidth() and artist.get_markeredgewidth() > 0 and min_line:
                if artist.get_markeredgewidth() < min_line:
                    artist.set_markeredgewidth(min_line)
        elif isinstance(artist, Text):
            if min_font is not None and artist.get_fontsize() < min_font:
                artist.set_fontsize(min_font)
            if max_font is not None and artist.get_fontsize() > max_font:
                artist.set_fontsize(max_font)
            artist.set_fontfamily(chain)
            if req["families"]:
                try:
                    artist.set_math_fontfamily("custom")
                except Exception:
                    pass
        elif isinstance(artist, LineCollection):
            lws = artist.get_linewidths()
            if len(lws) and np.any(np.asarray(lws) > 0):
                need = max(min_line, min_data if min_data else 0.0)
                if need:
                    artist.set_linewidths([max(float(x), need) if x > 0 else x for x in lws])
            if req["require_vector"]:
                artist.set_rasterized(False)
        elif isinstance(artist, Patch):
            if artist.get_linewidth() and artist.get_linewidth() > 0 and min_line:
                if artist.get_linewidth() < min_line:
                    artist.set_linewidth(min_line)
            if req["require_vector"]:
                artist.set_rasterized(False)

    for ax in fig.axes:
        if req["require_vector"]:
            ax.set_rasterization_zorder(None)
        if min_line:
            for spine in ax.spines.values():
                if spine.get_linewidth() and spine.get_linewidth() > 0:
                    spine.set_linewidth(max(float(min_line), spine.get_linewidth()))
        for axis in (ax.xaxis, ax.yaxis):
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                for marker in (tick.tick1line, tick.tick2line):
                    if marker.get_markeredgewidth() and marker.get_markeredgewidth() > 0 and min_line:
                        if marker.get_markeredgewidth() < min_line:
                            marker.set_markeredgewidth(min_line)
        if req["camera_native"] or req["camera_orient"]:
            for im in ax.images:
                im.set_interpolation("none")
                im.set_resample(False)
                im.set_rasterized(False)
    if not req["transparent"]:
        try:
            bg = to_rgb(req["background"])
        except Exception:
            bg = (1.0, 1.0, 1.0)
        fig.patch.set_visible(True)
        fig.patch.set_alpha(1.0)
        fig.patch.set_facecolor(bg)
        for ax in fig.axes:
            if ax.get_facecolor()[3] == 0:
                ax.set_facecolor(bg)
        plt.rcParams["savefig.facecolor"] = "white" if clean(req["background"]) in {"white", "ffffff"} else req["background"]

    fig.canvas.draw()
    renderer0 = fig.canvas.get_renderer()
    layout_info = {"uniform_scale": 1.0, "sx": 1.0, "sy": 1.0, "scaled": False, "aspect_preserved": True,
                   "collision_shrink_rounds": 0,
                   "collisions_before": len(_figure_text_overlaps(fig, renderer0)),
                   "collisions_after": 0}
    for _ in range(8):
        renderer = fig.canvas.get_renderer()
        pad = fig.dpi * 3.0 / 72.0
        frame = fig.bbox.padded(-pad)
        moved = False
        for text in fig.texts:
            if not text.get_visible() or not str(text.get_text()).strip():
                continue
            if text.get_transform() != fig.transFigure:
                continue
            box = text.get_window_extent(renderer)
            dx = max(frame.x0 - box.x0, 0.0) + min(frame.x1 - box.x1, 0.0)
            dy = max(frame.y0 - box.y0, 0.0) + min(frame.y1 - box.y1, 0.0)
            if max(abs(dx), abs(dy)) > 0.1:
                x, y = text.get_position()
                text.set_position((x + dx / fig.bbox.width, y + dy / fig.bbox.height))
                moved = True
        boxes = []
        for ax in fig.axes:
            if ax.get_visible():
                try:
                    b = ax.get_tightbbox(renderer)
                except Exception:
                    b = None
                if b is not None and np.isfinite(b.extents).all():
                    boxes.append(b)
        if boxes and not fig.get_constrained_layout():
            extent = Bbox.union(boxes)
            too_big = []
            for tt in displayed_text(fig):
                try:
                    tb = tt.get_window_extent(renderer)
                except Exception:
                    continue
                if tb.width > frame.width or tb.height > frame.height:
                    too_big.append(str(tt.get_text()))
            if too_big:
                layout_info["unfit_text"] = too_big[:5]
                break
            left = max(0.0, frame.x0 - extent.x0) / fig.bbox.width
            bottom = max(0.0, frame.y0 - extent.y0) / fig.bbox.height
            right = max(0.0, extent.x1 - frame.x1) / fig.bbox.width
            top = max(0.0, extent.y1 - frame.y1) / fig.bbox.height
            sx = max(0.0, 1.0 - left - right)
            sy = max(0.0, 1.0 - bottom - top)
            s = min(1.0, sx, sy)
            if 0.15 < s < 0.9995:
                for ax in fig.axes:
                    x, y, w, h = ax.get_position(original=True).bounds
                    ax.set_position([left + x * s, bottom + y * s, w * s, h * s])
                moved = True
                total_scale = round(float(layout_info.get("uniform_scale", 1.0)) * float(s), 6)
                layout_info.update({"uniform_scale": total_scale, "sx": total_scale, "sy": total_scale,
                                    "raw_sx": round(float(sx), 6), "raw_sy": round(float(sy), 6),
                                    "scaled": True, "aspect_preserved": True})
        if not moved:
            pairs = _figure_text_overlaps(fig, renderer)
            def same_axes(a, b):
                axa = getattr(a, "axes", None)
                return axa is not None and axa is getattr(b, "axes", None)
            cross_axis = any(not same_axes(a, b) for a, b, _ in pairs)
            if (pairs and cross_axis and fig.axes and not fig.get_constrained_layout()
                    and layout_info["collision_shrink_rounds"] < 5):
                shrink = 0.92
                for ax in fig.axes:
                    if not ax.get_visible():
                        continue
                    x, y, w, h = ax.get_position().bounds
                    cx, cy = x + w / 2.0, y + h / 2.0
                    ax.set_position([cx - w * shrink / 2.0, cy - h * shrink / 2.0,
                                     w * shrink, h * shrink])
                layout_info["collision_shrink_rounds"] += 1
                layout_info["scaled"] = True
                moved = True
        if not moved:
            break
        fig.canvas.draw()
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    layout_info["collisions_after"] = len(_figure_text_overlaps(fig, renderer))
    applied_scale = round(float(layout_info.get("uniform_scale", 1.0)) * (0.92 ** layout_info.get("collision_shrink_rounds", 0)), 6)
    layout_info["uniform_scale"] = applied_scale
    layout_info["sx"] = applied_scale
    layout_info["sy"] = applied_scale
    layout_info["scale_x"] = applied_scale
    layout_info["scale_y"] = applied_scale
    layout_info["aspect_ratio_change"] = 1.0
    all_text = displayed_text(fig)
    outside = []
    for t in all_text:
        box = t.get_window_extent(renderer)
        if not all(fig.bbox.contains(*pt) for pt in box.get_points()):
            outside.append(str(t.get_text()))
    meaningful = meaningful_labels(fig)
    rt["font_chain"] = chain
    rt["labels_all"] = [str(t.get_text()) for t in displayed_text(fig)]
    rt["labels_meaningful"] = meaningful
    rt["artist_clip"] = outside
    rt["layout_fit"] = layout_info
    return chain, meaningful, outside

def check_missing_glyphs(fig, chain):
    if TTFont is None:
        return []
    cmaps = []
    for fam in chain:
        try:
            path = font_manager.findfont(font_manager.FontProperties(family=fam), fallback_to_default=False)
            with TTFont(path, fontNumber=0, lazy=True) as tt:
                cmaps.append(set(tt.getBestCmap().keys()))
        except Exception:
            continue
    if not cmaps:
        return []
    missing = []
    for a in displayed_text(fig):
        txt = str(a.get_text())
        txt = re.sub(r"\$[^$]*\$", "", txt)
        for ch in txt:
            if ch.isspace() or unicodedata.category(ch) in ("Cf", "Mn", "Mc", "Me", "Cc"):
                continue
            try:
                code = ord(ch)
            except Exception:
                continue
            if not any(code in cm for cm in cmaps):
                if ch not in missing:
                    missing.append(ch)
    return missing

def tiff_measure(path):
    with Image.open(path) as im:
        im.load()
        dpi_info = im.info.get("dpi", (0, 0))
        try:
            dpi = [float(dpi_info[0]), float(dpi_info[1])]
        except Exception:
            dpi = [0.0, 0.0]
        px = [int(im.width), int(im.height)]
        mm = [px[0] * 25.4 / dpi[0], px[1] * 25.4 / dpi[1]] if dpi[0] and dpi[1] else [None, None]
        alpha = im.getchannel("A").getextrema() if "A" in im.getbands() else None
        rgb_extrema = im.convert("RGB").getextrema()
        return {
            "format": im.format, "pages": int(getattr(im, "n_frames", 1)), "pixels": px, "dpi": dpi,
            "mm": mm, "mode": im.mode, "compression": im.info.get("compression"),
            "alpha_extrema": list(alpha) if alpha else None,
            "has_alpha": "A" in im.getbands(),
            "transparent": bool(alpha and alpha[0] < 255),
            "nonblank": any(hi > lo for lo, hi in rgb_extrema),
            "bands": list(im.getbands()),
        }

def compact_text(s):
    s = unicodedata.normalize("NFKC", str(s)).replace("−", "-")
    return re.sub(r"\s+", "", s)

def _strip_tex(s):
    repl = {
        "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ", "theta": "θ",
        "mu": "µ", "micro": "µ", "lambda": "λ", "sigma": "σ", "omega": "ω", "Omega": "Ω",
        "pi": "π", "rho": "ρ", "phi": "φ", "varphi": "φ", "tau": "τ", "eta": "η", "nu": "ν",
        "pm": "±", "mp": "∓", "times": "×", "cdot": "·", "degree": "°", "circ": "°",
        "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "approx": "≈", "sim": "∼",
        "infty": "∞", "partial": "∂", "sum": "∑", "int": "∫", "to": "→", "rightarrow": "→",
    }
    s = str(s)
    s = re.sub(r"\\(?:mathrm|mathbf|mathit|mathsf|mathtt|text|operatorname|boldsymbol)\{([^{}]*)\}", r"\1", s)
    for name in sorted(repl, key=len, reverse=True):
        s = re.sub(r"\\" + name + r"(?![A-Za-z])", repl[name], s)
    s = re.sub(r"\\(?:left|right|,|;|!|quad|qquad| )", " ", s)
    s = re.sub(r"\\[A-Za-z]+", " ", s)
    return s.replace("$", "").replace("{", "").replace("}", "")

def compact_variants(s):
    variants = [compact_text(s)]
    if "$" in str(s) or "\\" in str(s):
        variants.append(compact_text(_strip_tex(s)))
    return list(dict.fromkeys(v for v in variants if v))

def source_images(fig):
    result = []
    for ax in fig.axes:
        if not ax.get_visible():
            continue
        for im in ax.images:
            if not im.get_visible():
                continue
            raw = np.asarray(im.to_rgba(im.get_array(), bytes=True))
            left, right, bottom, top = im.get_extent()
            if im.origin == "lower":
                top, bottom = bottom, top
            try:
                pos = im.get_transform().transform([[left, top], [right, bottom]])
                if pos[0, 0] > pos[1, 0]:
                    raw = raw[:, ::-1]
                if pos[0, 1] < pos[1, 1]:
                    raw = raw[::-1]
            except Exception:
                pass
            bbox = im.get_window_extent()
            result.append({"array": raw, "source_h": int(raw.shape[0]), "source_w": int(raw.shape[1]),
                           "display_bbox_px": list(map(float, bbox.extents))})
    return result

def source_strokes(fig, page_height_pt):
    result = []
    for ax in fig.axes:
        if not ax.get_visible():
            continue
        for line in ax.lines:
            if not line.get_visible() or not line.get_linewidth() or line.get_linestyle() in ("None", "", " "):
                continue
            if line.get_alpha() == 0:
                continue
            try:
                path = line.get_transform().transform_path(line.get_path())
            except Exception:
                continue
            verts = np.asarray(path.vertices, dtype=float).copy() * 72.0 / fig.dpi
            verts[:, 1] = page_height_pt - verts[:, 1]
            if len(verts) < 2:
                continue
            finite = np.isfinite(verts).all(axis=1)
            valid = finite[1:] & finite[:-1]
            if path.codes is not None:
                valid &= (np.asarray(path.codes)[1:] == MplPath.LINETO)
            rows = np.column_stack((verts[:-1], verts[1:]))[valid]
            if len(rows):
                try:
                    col = to_rgb(line.get_color())
                except Exception:
                    continue
                result.append((np.array(col), rows))
    return result

def match_data_strokes(fig, page_drawings, page_height_pt, slack=1.0):
    expected = source_strokes(fig, page_height_pt)
    candidates = []
    for obj in page_drawings:
        if obj.get("color") is None or obj.get("width") is None:
            continue
        segs = []
        for item in obj.get("items", []):
            if item and item[0] == "l" and len(item) >= 3:
                a, b = item[1], item[2]
                segs.append([a.x, a.y, b.x, b.y])
        if segs:
            candidates.append((np.array(obj["color"][:3], dtype=float), np.asarray(segs, dtype=float), float(obj["width"])))
    matched, widths = [], []
    for idx, (color, wanted) in enumerate(expected):
        best_i, best_err = None, None
        for i, (obs_color, points, width) in enumerate(candidates):
            if points.shape != wanted.shape or len(obs_color) != 3:
                continue
            if float(np.max(np.abs(color - obs_color))) > 0.04:
                continue
            err = float(np.max(np.abs(wanted - points)))
            if best_err is None or err < best_err:
                best_err, best_i = err, i
        ok = best_i is not None and best_err is not None and best_err <= slack
        if ok:
            widths.append(candidates.pop(best_i)[2])
        matched.append({"line": idx + 1, "segments": int(len(wanted)), "matched": bool(ok),
                        "worst_coordinate_error_pt": None if best_err is None else round(best_err, 4)})
    return matched, (min(widths) if widths and len(widths) == len(expected) else None)

def pdf_images_measure(doc, page, src_images, fig, prefix):
    infos = page.get_image_info(xrefs=True)
    records = []
    remaining = list(infos)
    for src in src_images:
        raw = src["array"]
        h, w = raw.shape[:2]
        x0, y0, x1, y1 = src["display_bbox_px"]
        cx = (x0 + x1) * 0.5 * 72.0 / fig.dpi
        cy = page.rect.height - (y0 + y1) * 0.5 * 72.0 / fig.dpi
        rec = {"source_width_px": w, "source_height_px": h, "width_px": None, "height_px": None,
               "effective_ppi": None, "native": False, "placement_verified": False, "pixel_match": None}
        records.append(rec)
        if not remaining:
            continue
        def dist(info):
            bx0, by0, bx1, by1 = info.get("bbox", (0, 0, 0, 0))
            return math.hypot((bx0 + bx1) * 0.5 - cx, (by0 + by1) * 0.5 - cy)
        info = min(remaining, key=dist)
        remaining.remove(info)
        a, b, c, d, e, f = info["transform"]
        pw, ph = math.hypot(a, b), math.hypot(c, d)
        if not pw or not ph:
            continue
        xres = info["width"] * 72.0 / pw
        yres = info["height"] * 72.0 / ph
        placement_ok = (dist(info) < 2.0 and page.rect.contains(info["bbox"]) and
                        abs(pw - (x1 - x0) * 72.0 / fig.dpi) < 2.0 and
                        abs(ph - (y1 - y0) * 72.0 / fig.dpi) < 2.0)
        rec.update({
            "width_px": int(info["width"]), "height_px": int(info["height"]),
            "native": (w, h) == (int(info["width"]), int(info["height"])),
            "effective_ppi": round(min(xres, yres), 4), "ppi_xy": [round(xres, 4), round(yres, 4)],
            "placement_verified": bool(placement_ok), "placement_bbox_pt": [round(v, 3) for v in info["bbox"]],
            "transform": [round(float(v), 4) for v in info["transform"]],
        })
        if fitz is not None and info.get("xref"):
            try:
                pm = fitz.Pixmap(doc, info["xref"])
                if pm.colorspace is not None:
                    if pm.colorspace.n != 3:
                        pm = fitz.Pixmap(fitz.csRGB, pm)
                    rgb = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, pm.n)[:, :, :3].copy()
                    if a < 0:
                        rgb = rgb[:, ::-1]
                    if d < 0:
                        rgb = rgb[::-1]
                    expected = raw[:, :, :3]
                    if rgb.shape == expected.shape:
                        opaque = raw[:, :, 3] == 255
                        if np.any(opaque):
                            err = np.abs(rgb[opaque].astype(np.int16) - expected[opaque].astype(np.int16))
                            rec["max_channel_error"] = int(err.max())
                            rec["pixel_match"] = bool(err.max() <= 1)
                            rec["opaque_pixels_compared"] = int(opaque.sum())
                        else:
                            rec["pixel_match"] = False
                    pm = None
            except Exception:
                pass
    return records

def _span_overlap_details(records, threshold=0.15):
    def compact(s):
        return re.sub(r"\s+", "", str(s))

    def is_script_or_symbol(a, b):
        ta, tb = compact(a["text"]), compact(b["text"])
        if not ta or not tb:
            return True
        small, large = (a, b) if len(ta) <= len(tb) else (b, a)
        ts = compact(small["text"])
        sa, sb = float(a.get("size") or 0), float(b.get("size") or 0)
        if ts and all(ch in "0123456789.,;:+-−=()[]{}<>/\\^_| " for ch in ts) and abs(sa - sb) > 0.18 * max(sa, sb, 1e-6):
            return True
        if ts in {"-", "−", "+", "=", "/", "*", "×", "·", ".", ",", ":", "(", ")", "[", "]", "{", "}", "^", "_"}:
            return True
        return False

    pairs = []
    max_ratio = 0.0
    for i, a in enumerate(records):
        ax0, ay0, ax1, ay1 = [float(v) for v in a["bbox"]]
        area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
        if area_a <= 0:
            continue
        for j in range(i + 1, len(records)):
            b = records[j]
            if a.get("line_id") == b.get("line_id"):
                continue
            if is_script_or_symbol(a, b):
                continue
            bx0, by0, bx1, by1 = [float(v) for v in b["bbox"]]
            area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
            if area_b <= 0:
                continue
            ix0, iy0, ix1, iy1 = max(ax0, bx0), max(ay0, by0), min(ax1, bx1), min(ay1, by1)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            inter = (ix1 - ix0) * (iy1 - iy0)
            ratio = inter / max(1e-9, min(area_a, area_b))
            if ratio > max_ratio:
                max_ratio = ratio
            if ratio > threshold:
                pairs.append({
                    "text_a": a["text"], "text_b": b["text"],
                    "bbox_a": [round(v, 2) for v in a["bbox"]], "bbox_b": [round(v, 2) for v in b["bbox"]],
                    "overlap_bbox": [round(v, 2) for v in (ix0, iy0, ix1, iy1)],
                    "overlap_ratio": round(ratio, 4),
                })
    pairs.sort(key=lambda p: p["overlap_ratio"], reverse=True)
    return {"max_ratio": round(max_ratio, 4), "threshold": threshold,
            "checked_spans": len(records), "pairs": pairs[:30], "pair_count": len(pairs)}

def pdf_measure_fitz(path, fig, source_ctx, req):
    if isinstance(path, (bytes, bytearray)):
        doc = fitz.open(stream=bytes(path), filetype="pdf")
    elif hasattr(path, "getvalue"):
        doc = fitz.open(stream=path.getvalue(), filetype="pdf")
    else:
        doc = fitz.open(path)
    try:
        return _pdf_measure_fitz_doc(doc, fig, source_ctx, req)
    finally:
        try:
            doc.close()
        except Exception:
            pass

def _pdf_measure_fitz_doc(doc, fig, source_ctx, req):
    page = doc[0]
    rect = page.rect
    page_mm = [rect.width * 25.4 / 72.0, rect.height * 25.4 / 72.0]
    fonts = []
    for f in page.get_fonts(full=True):
        xref, ext, ftype, basefont = f[0], f[1], f[2], f[3]
        content = b""
        if xref > 0:
            try:
                content = doc.extract_font(xref)[-1] or b""
            except Exception:
                content = b""
        fonts.append({"name": basefont, "type": ftype, "embedded": bool(content),
                      "eligible": ftype in ("TrueType", "Type0", "CIDFontType0", "CIDFontType2")})
    text_full = page.get_text("text", clip=fitz.INFINITE_RECT())
    text_compact = compact_text(text_full)
    spans = []
    span_records = []
    for bi, block in enumerate(page.get_text("dict", clip=fitz.INFINITE_RECT()).get("blocks", [])):
        for li, line in enumerate(block.get("lines", [])):
            for sp in line.get("spans", []):
                txt = str(sp.get("text", ""))
                if not txt.strip():
                    continue
                spans.append(sp)
                span_records.append({"text": txt, "bbox": sp.get("bbox"), "size": sp.get("size", 0),
                                     "font": sp.get("font", ""), "line_id": (bi, li)})
    label_overlap = _span_overlap_details(span_records, threshold=0.15)
    inner = rect + (1.0, 1.0, -1.0, -1.0)
    text_outside = [sp["text"] for sp in spans if not inner.contains(sp["bbox"])]
    labels_missing = []
    for lab in source_ctx["labels_meaningful"]:
        parts = re.split(r"[\n;]", lab)
        candidates = compact_variants(lab)
        for part in parts:
            candidates.extend(compact_variants(part))
        if not any(c and c in text_compact for c in candidates):
            labels_missing.append(lab)
    draws = page.get_drawings()
    widths = [float(d["width"]) for d in draws if d.get("color") is not None and d.get("width") is not None and d["width"] > 0]
    matches, data_min = match_data_strokes(fig, draws, rect.height)
    imgs = pdf_images_measure(doc, page, source_ctx.get("images", []), fig, req["camera_prefix"])
    pix = page.get_pixmap(alpha=False, colorspace=fitz.csRGB)
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    extrema = im.getextrema()
    apix = page.get_pixmap(alpha=True, colorspace=fitz.csRGB)
    aim = Image.frombytes("RGBA", (apix.width, apix.height), apix.samples)
    alpha = np.asarray(aim.getchannel("A"))
    h, w = alpha.shape
    corners = [int(alpha[2, 2]), int(alpha[2, w - 3]), int(alpha[h - 3, 2]), int(alpha[h - 3, w - 3])]
    transparent_ratio = float((alpha < 250).mean())
    is_transparent = bool(transparent_ratio > 0.02 or min(corners) < 250)
    corner_rgba = [[int(v) for v in aim.getpixel((2, 2))], [int(v) for v in aim.getpixel((w - 3, 2))],
                   [int(v) for v in aim.getpixel((2, h - 3))], [int(v) for v in aim.getpixel((w - 3, h - 3))]]
    channels = set()
    for d in draws:
        for col in (d.get("color"), d.get("fill")):
            if col is not None:
                channels.add(len(col))
    try:
        for rec in page.get_texttrace():
            if rec.get("colorspace"):
                channels.add(int(rec["colorspace"]))
    except Exception:
        pass
    for info in page.get_image_info():
        if info.get("colorspace"):
            channels.add(int(info["colorspace"]))
    return {
        "pages": len(doc), "page_mm": page_mm, "fonts": fonts,
        "font_names": sorted({f["name"].split("+")[-1] for f in fonts}),
        "has_type3": any("Type3" in (f["type"] or "").replace(" ", "") for f in fonts),
        "font_types": [f["type"] for f in fonts],
        "embedded_fonts": bool(fonts) and all(f["embedded"] for f in fonts),
        "eligible_fonts": bool(fonts) and all(f["eligible"] for f in fonts),
        "font_min_pt": min((float(sp["size"]) for sp in spans), default=None),
        "min_line_pt": min(widths, default=None),
        "data_strokes": matches, "data_min_pt": data_min,
        "vector_paths": len(draws), "images": imgs,
        "selectable_text": bool(text_compact) and not labels_missing and "\ufffd" not in text_full,
        "labels_missing": labels_missing, "text_outside": text_outside,
        "label_overlap": label_overlap,
        "label_clearance": not text_outside and not labels_missing,
        "render_nonblank": any(hi > lo for lo, hi in extrema),
        "alpha_corners": corners, "alpha_min": int(alpha.min()), "alpha_max": int(alpha.max()),
        "transparent_ratio": round(transparent_ratio, 5), "is_transparent": is_transparent,
        "corner_rgba": corner_rgba, "color_channels": sorted(channels),
    }

def pdf_measure_pypdf(path, req):
    if isinstance(path, (bytes, bytearray)):
        reader = PdfReader(io.BytesIO(path))
    elif hasattr(path, "getvalue"):
        reader = PdfReader(io.BytesIO(path.getvalue()))
    else:
        reader = PdfReader(str(path))
    pages = len(reader.pages)
    box = reader.pages[0].mediabox
    w_mm = float(box.width) * 25.4 / 72.0
    h_mm = float(box.height) * 25.4 / 72.0
    try:
        text = reader.pages[0].extract_text() or ""
    except Exception:
        text = ""
    fonts = []
    try:
        res = reader.pages[0].get("/Resources") or {}
        fd = res.get("/Font") or {}
        for _, ref in fd.items():
            fo = ref.get_object()
            base = str(fo.get("/BaseFont", ""))
            sub = str(fo.get("/Subtype", ""))
            embedded = False
            desc = fo.get("/FontDescriptor")
            if desc is not None:
                embedded = any(k in desc.get_object() for k in ("/FontFile", "/FontFile2", "/FontFile3"))
            fonts.append({"name": base, "type": sub.lstrip("/"), "embedded": embedded, "eligible": True})
    except Exception:
        pass
    return {
        "pages": pages, "page_mm": [w_mm, h_mm], "fonts": fonts,
        "font_names": sorted({f["name"].split("+")[-1] for f in fonts}),
        "has_type3": any("Type3" in f["type"] for f in fonts), "font_types": [f["type"] for f in fonts],
        "embedded_fonts": bool(fonts) and all(f["embedded"] for f in fonts),
        "eligible_fonts": bool(fonts) and all(f["eligible"] for f in fonts),
        "font_min_pt": None, "min_line_pt": None, "data_strokes": [], "data_min_pt": None,
        "vector_paths": None, "images": [], "selectable_text": bool(compact_text(text)),
        "labels_missing": [], "text_outside": [], "label_clearance": True,
        "label_overlap": {"max_ratio": 0.0, "threshold": 0.15, "checked_spans": 0, "pairs": [], "pair_count": 0},
        "render_nonblank": None, "alpha_corners": None, "alpha_min": None, "alpha_max": None,
        "transparent_ratio": None, "is_transparent": None, "corner_rgba": None, "color_channels": [],
        "fallback": "pypdf (limited inspection)",
    }

def eps_measure(path):
    raw = path.read_bytes()
    def bbox(name):
        m = re.search(rb"%%" + name.encode() + rb":\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", raw)
        if not m:
            return None
        x0, y0, x1, y1 = map(float, m.groups())
        return [round((x1 - x0) * 25.4 / 72.0, 5), round((y1 - y0) * 25.4 / 72.0, 5)]
    hires = bbox("HiResBoundingBox")
    integer = bbox("BoundingBox")
    return {
        "format": "EPS" if raw.startswith(b"%!PS-Adobe") and b"EPSF" in raw[:120] else "unknown",
        "bytes": len(raw), "bbox_mm": hires or integer, "bbox_hires_mm": hires, "bbox_int_mm": integer,
        "fonttype3": raw.count(b"/FontType 3"), "fonttype42": raw.count(b"/FontType 42"),
        "sfnts": raw.count(b"/sfnts"), "document_fonts": [m.decode("latin1", "replace") for m in re.findall(rb"%%DocumentFonts:\s*(.*)", raw)[:3]],
        "embedded_font": bool((raw.count(b"/FontType 42") > 0 and raw.count(b"/sfnts") > 0) or re.search(rb"%%Begin(?:Resource:\s*font|Font:)", raw)),
        "has_image_data": (raw.count(b"ImageData") > 0 or raw.count(b"colorimage") > 0),
        "draw_ops": raw.count(b"moveto") + raw.count(b"lineto") + raw.count(b"curveto") + raw.count(b"stroke"),
    }

def ghostscript_path():
    for name in ("gs", "gswin64c", "gswin32c"):
        p = shutil.which(name)
        if p:
            return p
    return None

def eps_to_pdf_with_gs(eps_path, tmp_pdf):
    gs = ghostscript_path()
    if not gs:
        return None, "Ghostscript not installed"
    try:
        subprocess.run([gs, "-q", "-dSAFER", "-dEPSCrop", "-dBATCH", "-dNOPAUSE",
                        "-sDEVICE=pdfwrite", f"-sOutputFile={tmp_pdf}", str(eps_path)],
                       check=True, capture_output=True, timeout=120)
        if Path(tmp_pdf).is_file() and Path(tmp_pdf).stat().st_size > 0:
            return tmp_pdf, "Ghostscript EPS->PDF interpretation"
        return None, "Ghostscript produced no PDF"
    except Exception as e:
        return None, f"Ghostscript failed: {type(e).__name__}: {e}"

def _failure_hint(metric, required, measured, note=None):
    base = str(metric).split(":")[0]
    if base.startswith("unmapped_"):
        return (f"Requirement/metric '{metric}' is not recognized by this exporter, so it cannot be measured truthfully.",
                "Add explicit measurement support and map it to a canonical metric, or document it as out of scope; never report pass without measurement.")
    if base == "label_overlap" and isinstance(measured, dict):
        pairs = measured.get("pairs") or []
        desc = "; ".join(
            f"'{p.get('text_a')}'@{p.get('bbox_a')} vs '{p.get('text_b')}'@{p.get('bbox_b')} ratio={p.get('overlap_ratio')}"
            for p in pairs[:6]) or f"max_ratio={measured.get('max_overlap_ratio')}"
        return (f"Overlapping text bboxes exceed the 0.15 overlap-ratio threshold: {desc}.",
                "Move, wrap, or shorten the colliding text labels/legend/tick labels or increase panel spacing, then re-export and re-inspect; automatic relocation is skipped because moving colliding labels can corrupt scientific meaning.")
    wh = "Set exact figsize from width_mm/height_mm and save without tight bbox; verify page box or TIFF DPI metadata."
    dr = "Save TIFF at the exact dpi with matching pixel dimensions; verify DPI metadata after reopening."
    table = {
        "file_bytes": ("Delivered file exceeds the requested byte limit.",
                       "Use lossless compression (TIFF LZW/Deflate), remove unused metadata, or reduce raster resolution/size only within requirements; re-export and re-inspect."),
        "size_mb": ("Delivered file exceeds the requested size limit in MB.",
                    "Use lossless compression (TIFF LZW/Deflate), simplify embedded raster/vector payload, or split the figure; re-export and re-inspect."),
        "min_line_pt": ("Measured vector line width is below the minimum print line width.",
                        "Increase line widths (axes, ticks, grid, spines, data lines) above the requested minimum; re-export and re-inspect."),
        "minimum_data_line_pt": ("Measured data-stroke line width is below the requested minimum.",
                                 "Increase data linewidth (Line2D/LineCollection) above the minimum while keeping data as vector paths; re-export."),
        "editable_data_paths": ("Data strokes are missing, rasterized, or not editable vector paths.",
                                "Draw data with vector Line2D/LineCollection, do not rasterize or clip away data paths, and re-export."),
        "minimum_font_pt": ("Measured text font size is below the minimum readable print size.",
                            "Increase label/tick/legend/annotation font sizes or reduce label density; re-export and measure actual PDF text spans."),
        "missing_glyphs": ("Text contains glyphs missing from the selected font(s).",
                           "Use a font covering every glyph (e.g., DejaVu Sans for symbols, Noto Sans CJK for Chinese) or replace unsupported characters; re-export."),
        "label_clearance": ("Text or labels are outside the page or missing from the exported file.",
                            "Keep all text inside the canvas, remove bbox_inches='tight' dependence, shorten/wrap labels or adjust margins; re-export."),
        "layout_text_bounds": ("Text or artist extends beyond the figure canvas.",
                               "Use uniform layout scaling/margins, shorten/wrap long labels, or increase figure margins without non-uniformly stretching axes; re-export."),
        "transparent_background": ("Transparent/opaque background state differs from the request; EPS has no live alpha channel.",
                                   "For EPS transparent requests export PDF/TIFF with alpha or request opaque background; for PDF/TIFF set figure/axes facecolor and save with the requested transparency."),
        "color_mode": ("Raster channel mode does not match the requested color mode.",
                       "Convert to the requested mode (L/RGB/RGBA/CMYK/1) and set transparency consistently; re-export."),
        "color_space": ("Observed vector color space/channel counts do not match the requested color mode.",
                        "Set figure/artist colors explicitly in the requested color space or convert with a color-managed workflow; verify channel counts."),
        "compression": ("TIFF compression does not match the requested encoding.",
                        "Save TIFF with the requested lossless compression (LZW/Deflate/raw) and verify Pillow info['compression']; re-export."),
        "width_mm": ("Delivered physical width differs from the requested page width.", wh),
        "height_mm": ("Delivered physical height differs from the requested page height.", wh),
        "dpi": ("Delivered raster DPI metadata or pixel dimensions differ from the target.", dr),
        "resolution_dpi": ("Delivered raster resolution metadata differs from the target.", dr),
        "embedded_fonts": ("Fonts are not embedded or not eligible TrueType/CID fonts.",
                           "Use installed TrueType/CID fonts and set pdf.fonttype/ps.fonttype=42; re-export and inspect actual font embedding."),
        "embedded_truetype_or_cid": ("Embedded fonts are not all TrueType/CID eligible or not embedded.",
                                     "Replace Type 3/unsupported fonts with embedded TrueType/CID fonts and set fonttype=42; re-export."),
        "no_type3": ("Type 3 fonts were detected in the delivered file.",
                     "Set pdf.fonttype=42 and ps.fonttype=42, use TrueType fonts, and re-export; Type 3 fonts are frequently rejected by journals."),
        "vector_content": ("No vector paths were found; figure content appears rasterized.",
                           "Keep plots/annotations as vector artists and avoid rasterized export paths; re-export as PDF/EPS."),
        "selectable_text": ("Text is not selectable or required labels are missing/replaced.",
                            "Keep labels as live text with embedded fonts (no outlines/glyph paths) and include all meaningful labels; re-export."),
        "font_family": ("Actual embedded font family differs from the requested family.",
                        "Install/use the requested font family or update the requirement; verify actual font names."),
        "background": ("Corner background color/alpha differs from the requested color.",
                       "Set figure and axes facecolor explicitly and save opaque; verify corner RGBA; re-export."),
        "embedded_raster_resolution_dpi": ("Embedded raster effective resolution is below the required DPI.",
                                           "Insert original raster pixels with sufficient placed PPI (avoid resampling/upsampling) and re-export."),
        "embedded_image": ("A source raster image was expected but none was embedded.",
                           "Insert the source image with imshow/figimage at the required size and PPI; re-export."),
        "render_nonblank": ("Rendered file appears blank or unreadable.",
                            "Check figure artists/visibility and re-export a nonblank figure."),
        "format": ("Delivered file format does not match the requested format.",
                   "Export with the exact requested format and file_name; verify magic bytes/format header."),
        "pages": ("Delivered page count differs from the request.",
                  "Export exactly the requested page count (single figure for one page)."),
        "completed_inspection": ("Inspection did not complete; reports were written as a failure.",
                                 "Fix the input/script/environment error shown in errors/diagnostic, then re-run export and inspection."),
    }
    table["renderable_nonblank"] = table["render_nonblank"]
    table["readable_nonblank"] = ("Delivered raster appears blank or unreadable.", table["render_nonblank"][1])
    if base in table:
        return table[base]
    if base.startswith(("camera_", "image_")):
        return ("Embedded raster image check failed (presence, native pixels, PPI, orientation, or placement).",
                "Insert the original raster with native pixels, upright orientation, adequate effective PPI, and no clipping/resampling; re-export.")
    if base == "measurement_boundary":
        return (note or "Measurement boundary applies; see measurement_basis.", "Retain this limitation in preflight/result and verify with an independent renderer when available.")
    detail = note or f"required={required}, measured={measured}"
    return (f"{metric} did not meet the requirement ({detail}).",
            "Inspect the delivered file and correct the failing property; re-export and re-inspect.")

def build_checks(req, actual, source_ctx, companion, basis, extra_notes):
    fmt = req["fmt"]
    checks = []

    def add(metric, required, measured, passed, note=None, status=None, root_cause=None, remediation=None):
        passed = bool(passed)
        if status is None:
            status = "PASS" if passed else "FAIL"
        if status == "WARN":
            passed = True
        elif status == "FAIL":
            passed = False
        row = {"metric": metric, "required": required, "measured": measured, "pass": passed, "status": status}
        if note is not None:
            row["note"] = note
        if status == "PASS":
            row["root_cause"] = root_cause or ""
            row["remediation"] = remediation or ""
        else:
            rc, rem = _failure_hint(metric, required, measured, note)
            row["root_cause"] = root_cause or rc
            row["remediation"] = remediation or rem
        checks.append(row)

    prefix = req["camera_prefix"]
    tol = req["physical_tolerance"] if req["physical_tolerance"] is not None else max(0.25, 25.4 / req["dpi"])
    if fmt == "TIFF":
        m = actual["tiff"]
        add("format", "TIFF", m["format"], m["format"] == "TIFF")
        add("pages", req["pages"], m["pages"], m["pages"] == req["pages"])
        add("resolution_dpi", req["dpi"], m["dpi"], all(abs(x - req["dpi"]) < 0.25 for x in m["dpi"]))
        add("dpi", req["dpi"], m["dpi"], all(abs(x - req["dpi"]) < 0.25 for x in m["dpi"]))
        add("color_mode", req["mode_expected"], m["mode"], m["mode"] == req["mode_expected"])
        add("compression", req["compression_expected"], m["compression"],
            str(m["compression"] or "").lower() == req["compression_expected"].lower() or
            (req["compression_expected"] == "raw" and m["compression"] in ("raw", None)))
        add("transparent_background", req["transparent"],
            {"has_alpha": m["has_alpha"], "alpha_extrema": m["alpha_extrema"]},
            (bool(m["transparent"]) == req["transparent"]))
        add("readable_nonblank", True, {"nonblank": m["nonblank"], "pixels": m["pixels"]}, m["nonblank"])
        size_mm = m["mm"]
        add("width_mm", req["width_mm"], round(size_mm[0], 6) if size_mm[0] is not None else None,
            size_mm[0] is not None and abs(size_mm[0] - req["width_mm"]) <= tol + 1e-5)
        add("height_mm", req["height_mm"], round(size_mm[1], 6) if size_mm[1] is not None else None,
            size_mm[1] is not None and abs(size_mm[1] - req["height_mm"]) <= tol + 1e-5)
        if truth(req["require_embed"], False) or truth(req["text_selectable"], False) or req["require_vector"] or req["strict_fonts"] or req["camera_native"] or req["camera_orient"]:
            add("live_objects", "vector/font objects retained", "TIFF stores rendered raster samples only", False,
                "TIFF cannot retain live vector strokes or embedded font programs")
        if req["no_type3"] is not None and truth(req["no_type3"]):
            add("no_type3", True, "TIFF stores no live font programs", True)
        font_basis = "companion vector layout of the same figure; raster TIFF cannot expose live font objects"
        overlap_basis = "companion vector layout of the same figure; raster TIFF cannot expose text bboxes directly"
        if companion is not None:
            cm = companion["pdf"]
            if req["min_data_pt"] is not None:
                add("minimum_data_line_pt", req["min_data_pt"],
                    {"measured": cm["data_min_pt"], "basis": basis},
                    cm["data_min_pt"] is not None and cm["data_min_pt"] + 0.001 >= float(req["min_data_pt"]))
            if req["min_line_pt"] is not None:
                v = cm["min_line_pt"]
                add("min_line_pt", req["min_line_pt"], {"measured": v, "basis": basis},
                    v is not None and v >= float(req["min_line_pt"]) - 0.01)
            if req["min_font_pt"] is not None:
                v = cm["font_min_pt"]
                add("minimum_font_pt", req["min_font_pt"], {"measured": v, "basis": font_basis},
                    v is not None and v >= float(req["min_font_pt"]) - 0.01)
            if req["require_vector"] or req["min_data_pt"] is not None:
                data = cm["data_strokes"]
                if data or req["min_data_pt"] is not None:
                    matched = bool(data) and all(row["matched"] for row in data)
                    add("editable_data_paths", True, {"matched": matched, "lines": len(data), "basis": basis}, matched)
            ov = cm.get("label_overlap") or {}
            pairs = ov.get("pairs") or []
            max_ratio = float(ov.get("max_ratio") or 0.0)
            add("label_overlap", "max overlap ratio <= 0.15",
                {"max_overlap_ratio": round(max_ratio, 4), "threshold": 0.15, "pair_count": len(pairs),
                 "pairs": pairs[:10], "basis": overlap_basis},
                max_ratio <= 0.15 and not pairs)
            add("measurement_boundary", "documented measurement basis",
                {"basis": basis, "companion_pdf": True}, True, status="WARN",
                root_cause="Raster TIFF cannot expose live stroke widths, live fonts, or text bboxes directly; line/font/overlap metrics rely on a companion vector layout of the same figure.",
                remediation="Retain this limitation in preflight and result; visually verify the companion layout against the exported TIFF raster; when allowed, also export a vector PDF for independent vector checks.")
        else:
            add("measurement_boundary", "documented measurement basis",
                {"basis": basis, "companion_pdf": False}, True, status="WARN",
                root_cause="Raster TIFF cannot expose live stroke widths, live fonts, or text bboxes directly, and no companion vector layout was available.",
                remediation="Run export (not inspect-only) with the source figure so a companion vector layout can be measured, or inspect a vector export when available.")
    else:
        m = actual["pdf"] if actual.get("pdf") is not None else actual["eps_pdf"]
        if fmt == "EPS":
            em = actual["eps"]
            add("format", "EPS", em["format"], em["format"] == "EPS")
            size_mm = em["bbox_mm"]
            add("width_mm", req["width_mm"], round(size_mm[0], 6) if size_mm else None,
                size_mm is not None and abs(size_mm[0] - req["width_mm"]) <= tol + 1e-5)
            add("height_mm", req["height_mm"], round(size_mm[1], 6) if size_mm else None,
                size_mm is not None and abs(size_mm[1] - req["height_mm"]) <= tol + 1e-5)
            add("pages", req["pages"], 1, req["pages"] == 1)
        else:
            add("format", "PDF", "PDF" if str(actual.get("magic", "")).startswith("%PDF-") else "unknown", str(actual.get("magic", "")).startswith("%PDF-"))
            add("pages", req["pages"], m["pages"], m["pages"] == req["pages"])
            add("width_mm", req["width_mm"], round(m["page_mm"][0], 6),
                abs(m["page_mm"][0] - req["width_mm"]) <= tol + 1e-5)
            add("height_mm", req["height_mm"], round(m["page_mm"][1], 6),
                abs(m["page_mm"][1] - req["height_mm"]) <= tol + 1e-5)
        if m.get("render_nonblank") is not None:
            add("renderable_nonblank", True, {"nonblank": m["render_nonblank"], "basis": basis}, m["render_nonblank"])
        has_labels = bool(source_ctx["labels_meaningful"]) or (m.get("font_min_pt") is not None)
        if fmt == "PDF" or req["text_selectable"] is not None:
            clear = bool(m.get("label_clearance")) and not source_ctx["artist_clip"]
            add("label_clearance", True, {"text_outside": m.get("text_outside"), "labels_missing": m.get("labels_missing"),
                                          "artist_clip": source_ctx["artist_clip"], "basis": basis}, clear)
        else:
            add("text_within_page", True, m.get("text_outside"), not m.get("text_outside"))
        ov = m.get("label_overlap") or {}
        ov_pairs = ov.get("pairs") or []
        ov_max = float(ov.get("max_ratio") or 0.0)
        add("label_overlap", "max overlap ratio <= 0.15",
            {"max_overlap_ratio": round(ov_max, 4), "threshold": 0.15,
             "pair_count": len(ov_pairs), "pairs": ov_pairs[:10], "basis": basis},
            ov_max <= 0.15 and not ov_pairs)
        if has_labels or req["text_selectable"] is not None:
            need = bool(source_ctx["labels_meaningful"]) if req["text_selectable"] is None else truth(req["text_selectable"])
            if need:
                add("selectable_text", True, {"selectable": m.get("selectable_text"), "basis": basis}, bool(m.get("selectable_text")))
        if req["background_given"] and not req["transparent"] and m.get("corner_rgba"):
            try:
                exp = [round(255 * z) for z in to_rgb(req["background"])]
            except Exception:
                exp = [255, 255, 255]
            samples = m["corner_rgba"]
            ok = all(all(abs(a - b) <= 2 for a, b in zip(rgba[:3], exp)) and rgba[3] >= 250 for rgba in samples)
            add("background", req["background"], samples, ok)
        fams = m.get("font_names") or []
        if req["font_family"]:
            wanted = [clean(f) for f in req["families"]]
            present = bool(fams) and all(any(clean(n).startswith(w) or w.startswith(clean(n)) for w in wanted if w) for n in fams)
            add("font_family", req["families"], {"actual": fams, "fallback_chain": source_ctx.get("font_chain"), "basis": basis}, present)
        min_ppi = req["camera_min_ppi"] if req["camera_min_ppi"] is not None else req["dpi"]
        if min_ppi is not None:
            levels = [img["effective_ppi"] for img in (m.get("images") or []) if img.get("effective_ppi")]
            need_raster = bool(req["camera"]) or req["camera_native"] or req["camera_orient"] or req["camera_min_ppi"] is not None
            ok = (bool(levels) or not need_raster) and all(v + 0.01 >= float(min_ppi) for v in levels)
            add("embedded_raster_resolution_dpi", float(min_ppi), levels if levels else "no embedded raster images", ok,
                None if levels else "no embedded raster images")
        imgs = m.get("images") or []
        if req["camera"] or req["camera_native"] or req["camera_orient"] or req["camera_min_ppi"] is not None:
            if not imgs:
                add("embedded_image", True, False, False, "source figure has an image but no image was embedded")
            else:
                for axis, key_px, key_src in (("width_px", "width_px", "source_width_px"), ("height_px", "height_px", "source_height_px")):
                    vals = [r[key_px] for r in imgs]
                    srcs = [r[key_src] for r in imgs]
                    one = lambda x: x[0] if len(x) == 1 else x
                    if req["camera_native"]:
                        add(f"{prefix}_{axis}", one(srcs), one(vals), vals == srcs)
                    else:
                        add(f"{prefix}_{axis}", "positive pixel count", one(vals), all(v and v > 0 for v in vals))
                ppis = [r.get("effective_ppi") for r in imgs]
                actual_min = min(ppis) if all(ppis) else None
                required_ppi = req["camera_min_ppi"] if req["camera_min_ppi"] is not None else float(req["dpi"])
                add(f"{prefix}_effective_ppi", required_ppi, actual_min,
                    actual_min is not None and actual_min + 0.01 >= float(required_ppi))
                if req["camera_orient"] or req["camera_native"]:
                    same = all(r.get("pixel_match") is True and r.get("placement_verified") for r in imgs)
                    add(f"{prefix}_orientation_and_detail", True, same, same)
        data = m.get("data_strokes") or []
        if req["min_data_pt"] is not None or (req["require_vector"] and data):
            matched = bool(data) and all(row["matched"] for row in data)
            add("editable_data_paths", True, {"matched": matched, "lines": len(data), "basis": basis}, matched)
            if req["min_data_pt"] is not None:
                add("minimum_data_line_pt", req["min_data_pt"],
                    {"measured": m.get("data_min_pt"), "basis": basis},
                    m.get("data_min_pt") is not None and m["data_min_pt"] + 0.001 >= float(req["min_data_pt"]))
        mode = str(req["mode_raw"]).upper()
        if fmt in ("PDF", "EPS") and m.get("color_channels"):
            allowed = {"RGB": {1, 3}, "RGBA": {1, 3}, "CMYK": {1, 4}, "L": {1}, "GRAY": {1}, "GREY": {1}, "GRAYSCALE": {1}}.get(mode, set())
            observed = set(m["color_channels"])
            add("color_space", req["mode_raw"], {"observed_channel_counts": sorted(observed), "basis": basis},
                bool(observed) and observed <= allowed)
        if fmt in ("PDF", "EPS") and mode not in ("RGB", "RGBA"):
            add("color_space_conversion_boundary", "documented vector color-space boundary",
                {"requested": req["mode_raw"], "observed_channel_counts": sorted(m.get("color_channels") or []), "basis": basis},
                True, status="WARN",
                root_cause=f"Requested color mode '{req['mode_raw']}' is not automatically converted by this {fmt} vector exporter; observed channel counts may remain RGB/gray.",
                remediation="Set colors explicitly in the requested color space or convert with a color-managed/CMYK-aware toolchain, then verify channel counts in the delivered file.")
        if fmt == "EPS" and not str(basis).startswith("Ghostscript"):
            add("measurement_boundary", "EPS independently rendered",
                {"basis": basis, "ghostscript": bool(ghostscript_path())}, True, status="WARN",
                root_cause=f"EPS was not independently rendered with Ghostscript; inspection relies on {('companion PDF' if 'companion' in str(basis).lower() else 'EPS header parsing only')} ({basis}).",
                remediation="Install Ghostscript and re-run for independent EPS rendering, or retain this companion/header limitation explicitly in preflight and result.")
        if m.get("fallback"):
            add("measurement_boundary", "full PDF inspection backend",
                {"backend": m.get("fallback")}, True, status="WARN",
                root_cause="PyMuPDF is unavailable; a limited pypdf fallback was used and vector/text metrics may be incomplete.",
                remediation="Install PyMuPDF (fitz) for complete measurements and re-run inspection.")
        embed_req = req["require_embed"]
        embed_needed = req["strict_fonts"] or (truth(embed_req) if embed_req is not None else bool(has_labels))
        present = m.get("embedded_fonts")
        if fmt == "EPS":
            present = bool(actual["eps"].get("embedded_font")) and bool(m.get("embedded_fonts"))
        if embed_needed:
            add("embedded_fonts", True, {"present": present, "fonts": m.get("font_types"), "basis": basis}, bool(present))
        if req["strict_fonts"]:
            add("embedded_truetype_or_cid", True, {"fonts": m.get("fonts"), "basis": basis},
                bool(m.get("eligible_fonts")) and bool(m.get("embedded_fonts")))
        if req["no_type3"] is not None and truth(req["no_type3"]):
            add("no_type3", True, {"font_types": m.get("font_types"), "has_type3": m.get("has_type3"), "basis": basis},
                not bool(m.get("has_type3")))
        if req["require_vector"]:
            add("vector_content", True, {"vector_paths": m.get("vector_paths"), "basis": basis},
                bool(m.get("vector_paths") and m["vector_paths"] > 0))
        if req["min_line_pt"] is not None:
            v = m.get("min_line_pt")
            add("min_line_pt", req["min_line_pt"], {"measured": v, "basis": basis},
                v is not None and v >= float(req["min_line_pt"]) - 0.01)
        if req["min_font_pt"] is not None or (fmt in ("PDF", "EPS") and has_labels):
            v = m.get("font_min_pt")
            if req["min_font_pt"] is not None:
                add("minimum_font_pt", req["min_font_pt"], {"measured": v, "basis": basis},
                    v is not None and v >= float(req["min_font_pt"]) - 0.01)
            else:
                add("minimum_font_pt", "positive", {"measured": v, "basis": basis}, v is not None and v > 0)
        if req["transparent_given"] or req["transparent"]:
            if fmt == "EPS":
                add("transparent_background", req["transparent"], "EPS has no live alpha channel", not req["transparent"],
                    root_cause="EPS has no live alpha channel; a transparent background cannot be represented in EPS." if req["transparent"] else None,
                    remediation="Export PDF or TIFF with alpha for a transparent background, or request an opaque background for EPS." if req["transparent"] else None)
            elif fmt == "PDF":
                if m.get("is_transparent") is not None:
                    add("transparent_background", req["transparent"],
                        {"is_transparent": m["is_transparent"], "alpha_corners": m["alpha_corners"],
                         "transparent_ratio": m["transparent_ratio"], "alpha_min": m["alpha_min"]},
                        m["is_transparent"] == req["transparent"])
    size = actual["file_bytes"]
    add("file_bytes", req["max_bytes"] if req["max_bytes"] is not None else "positive", size,
        size > 0 and (req["max_bytes"] is None or size <= int(req["max_bytes"])))
    add("size_mb", round(req["max_bytes"] / 1e6, 6) if req["max_bytes"] is not None else "positive",
        round(size / 1e6, 6), size > 0 and (req["max_bytes"] is None or size <= int(req["max_bytes"])))
    add("layout_text_bounds", "all source text inside canvas", source_ctx["artist_clip"], not source_ctx["artist_clip"])
    if source_ctx.get("missing_glyphs"):
        add("missing_glyphs", "no missing glyphs", source_ctx["missing_glyphs"], False)

    requested = req.get("preflight_metrics")
    if requested:
        if isinstance(requested, list):
            terms = [str(x) for x in requested if isinstance(x, str)]
        else:
            terms = re.findall(r"\b[a-zA-Z][a-zA-Z0-9_]*_[a-zA-Z0-9_]+\b|\b(?:format|dpi|pages|compression|transparent|vector|fonts?)\b", str(requested))
        have = {clean(c["metric"]) for c in checks}
        have_by_alias = {clean(k): v for k, v in ALIAS_TO_CANONICAL.items()}
        canonical_rows = {c["metric"]: c for c in checks}
        for term in sorted(set(terms)):
            ct = clean(term)
            if ct in have:
                continue
            canon = ALIAS_TO_CANONICAL.get(ct)
            if canon and canon in canonical_rows:
                srcrow = canonical_rows[canon]
                row = {"metric": term, "required": srcrow["required"], "measured": srcrow["measured"], "pass": srcrow["pass"],
                       "status": srcrow.get("status", "PASS" if srcrow["pass"] else "FAIL"),
                       "root_cause": srcrow.get("root_cause", ""), "remediation": srcrow.get("remediation", ""),
                       "note": f"alias of {canon}"}
                if row["status"] != "PASS" and not row["remediation"]:
                    rc, rem = _failure_hint(f"alias:{canon}", row["required"], row["measured"], row.get("note"))
                    row["root_cause"], row["remediation"] = rc, rem
                checks.append(row)
                have.add(ct)
            else:
                add(f"unmapped_metric:{term}", "requested measurement", "not available", False,
                    note="requested preflight metric is not mapped by this exporter")
    handled_top = set()
    for k in cfg_keys(req["raw"]):
        ck = clean(k)
        if ck in METADATA_KEYS or ck in RECOGNIZED_KEYS:
            continue
        add(f"unmapped_requirement:{k}", req["raw"].get(k),
            "requires a separate case-specific measurement", False,
            note="requirement field is not mapped by this exporter")
    for sec_name, sec, known in (("font", req.get("fonts_dict") or {}, FONT_KEYS), ("image", req.get("camera") or {}, CAMERA_KEYS)):
        for k in sec:
            ck = clean(k)
            if ck in known or ck in METADATA_KEYS:
                continue
            add(f"unmapped_requirement:{sec_name}.{k}", sec.get(k),
                "requires a separate case-specific measurement", False,
                note="section requirement field is not mapped by this exporter")
    return checks

def cfg_keys(cfg):
    return list(cfg.keys()) if isinstance(cfg, dict) else []

def status_summary(checks):
    summary = {"PASS": 0, "WARN": 0, "FAIL": 0}
    for c in checks:
        st = c.get("status") or ("PASS" if c.get("pass") else "FAIL")
        summary[st] = summary.get(st, 0) + 1
    summary["TOTAL"] = len(checks)
    return summary

def build_remediations(checks):
    return [{"metric": c["metric"], "status": c.get("status", "FAIL"),
             "root_cause": c.get("root_cause", ""), "remediation": c.get("remediation", "")}
            for c in checks if c.get("status") in ("WARN", "FAIL")]

def build_limitations(checks):
    out = []
    for c in checks:
        st = c.get("status")
        if st in ("WARN", "FAIL"):
            out.append(f"[{st}] {c['metric']}: {c.get('root_cause') or 'condition not met'} "
                       f"Remediation: {c.get('remediation') or 'inspect the delivered file and re-export.'}")
    return out

def failed_preflight_payload(msg, case_id=None, file_name=None, fmt=None, warnings=None, diagnostic=None):
    rc, rem = _failure_hint("completed_inspection", True, False, msg)
    row = {"metric": "completed_inspection", "required": True, "measured": False, "pass": False,
           "status": "FAIL", "note": msg, "root_cause": rc, "remediation": rem}
    lim = [f"[FAIL] completed_inspection: {rc} Remediation: {rem}"]
    rems = build_remediations([row])
    pre = {
        "case_id": case_id, "file_name": file_name, "format": fmt,
        "checks": [row],
        "metrics": {"completed_inspection": {"required": True, "measured": False, "pass": False,
                                             "status": "FAIL", "root_cause": rc, "remediation": rem}},
        "all_pass": False, "failures": ["completed_inspection"], "limitations": lim,
        "remediations": rems, "remediation_attempts": [], "status_summary": status_summary([row]),
        "warnings": warnings or [], "errors": [msg],
        "diagnostic": diagnostic or (msg.splitlines()[-1] if msg else msg),
    }
    return pre

def build_failure_result(pre, present, case_id=None, artwork=None):
    return {
        "case_id": case_id, "status": "partial" if present else "failed", "all_pass": False,
        "artwork": artwork if present else None, "preflight": "preflight.json",
        "limitations": pre["limitations"], "remediations": pre["remediations"],
        "remediation_attempts": pre["remediation_attempts"], "status_summary": pre["status_summary"],
        "output_contract": {}, "errors": pre["errors"], "warnings": pre.get("warnings", []),
    }

def _figure_pdf_bytes(fig, req, transparent=None, background=None):
    trans = req["transparent"] if transparent is None else transparent
    rk = {"dpi": req["dpi"], "transparent": trans}
    if not trans:
        rk.update({"facecolor": background or req["background"], "edgecolor": "none"})
    buf = io.BytesIO()
    fig.savefig(buf, format="pdf", bbox_inches=None, pad_inches=0, **rk)
    return buf.getvalue()

def measure_delivered(req, dest, fig, source_ctx, inspect_only=False):
    actual = {"file_bytes": dest.stat().st_size if dest.is_file() else 0}
    companion = None
    basis = "delivered file"
    eps_note = ""
    fmt = req["fmt"]
    if fmt == "TIFF":
        actual["tiff"] = tiff_measure(dest)
        if req["min_line_pt"] is not None or req["min_font_pt"] is not None or req["min_data_pt"] is not None:
            if fig is not None:
                pdf_bytes = _figure_pdf_bytes(fig, req)
                pm = None
                if fitz is not None:
                    pm = pdf_measure_fitz(pdf_bytes, fig, source_ctx, req)
                elif PdfReader is not None:
                    pm = pdf_measure_pypdf(pdf_bytes, req)
                if pm is not None:
                    companion = {"pdf": pm, "path": "companion PDF (in-memory)"}
                    basis = "companion vector layout of the same figure; raster TIFF cannot expose individual stroke widths"
            if companion is None:
                basis = "companion vector layout unavailable; raster TIFF metrics measured from delivered bytes only"
        else:
            basis = "delivered TIFF bytes; companion vector layout not required for requested metrics"
    elif fmt == "PDF":
        magic = dest.read_bytes()[:8] if dest.is_file() else b""
        actual["magic"] = magic.decode("latin1", "replace")
        if fitz is not None:
            actual["pdf"] = pdf_measure_fitz(dest, fig, source_ctx, req)
        elif PdfReader is not None:
            actual["pdf"] = pdf_measure_pypdf(dest, req)
        else:
            raise RuntimeError("Neither PyMuPDF nor pypdf is available to inspect PDF")
    elif fmt == "EPS":
        actual["eps"] = eps_measure(dest)
        pdf_bytes = None
        if ghostscript_path():
            td = tempfile.mkdtemp(prefix="s06_eps_")
            try:
                eps_pdf_path, eps_note = eps_to_pdf_with_gs(dest, Path(td) / "eps_render.pdf")
                if eps_pdf_path and Path(eps_pdf_path).is_file():
                    pdf_bytes = Path(eps_pdf_path).read_bytes()
                    basis = "Ghostscript interpretation of delivered EPS"
            finally:
                shutil.rmtree(td, ignore_errors=True)
        else:
            _, eps_note = eps_to_pdf_with_gs(dest, None)
        if pdf_bytes is None and fig is not None and not inspect_only:
            pdf_bytes = _figure_pdf_bytes(fig, req, transparent=False)
            basis = f"companion vector layout of the same figure (EPS rendering not independently verified: {eps_note})"
        elif pdf_bytes is None:
            basis = f"EPS header parsed only ({eps_note})"
        if pdf_bytes is not None:
            if fitz is not None:
                actual["pdf"] = pdf_measure_fitz(pdf_bytes, fig, source_ctx, req)
            elif PdfReader is not None:
                actual["pdf"] = pdf_measure_pypdf(pdf_bytes, req)
            else:
                actual["pdf"] = None
        else:
            actual["pdf"] = None
        if actual.get("pdf") is None:
            raise RuntimeError("Cannot measure EPS details: no Ghostscript/PyMuPDF/companion PDF")
        actual["eps_pdf"] = actual["pdf"]
        actual["eps_render_note"] = eps_note
    else:
        raise ValueError(f"Unsupported format {fmt}")
    return actual, companion, basis, eps_note

def build_result(req, case, preflight, dest, out_dir, elapsed):
    case_id = case.get("case_id") or req["raw"].get("case_id") or req["merged"].get("case_id")
    all_pass = bool(preflight.get("all_pass"))
    failures = [c["metric"] for c in preflight.get("checks", []) if not c.get("pass")]
    status = "success" if all_pass else ("partial" if dest.is_file() else "failed")
    limitations = preflight.get("limitations", [])
    result = {
        "case_id": case_id,
        "status": status,
        "all_pass": all_pass,
        "artwork": req["file_name"],
        "preflight": "preflight.json",
        "files": {"artwork": req["file_name"], "preflight": "preflight.json", "result": "result.json"},
        "outputs": [req["file_name"], "preflight.json", "result.json"],
        "limitations": limitations,
        "remediations": preflight.get("remediations", []),
        "remediation_attempts": preflight.get("remediation_attempts", []),
        "status_summary": preflight.get("status_summary", status_summary(preflight.get("checks", []))),
        "warnings": preflight.get("warnings", []),
        "errors": preflight.get("errors", []),
        "checks_passed": sum(1 for c in preflight.get("checks", []) if c.get("pass")),
        "checks_total": len(preflight.get("checks", [])),
        "elapsed_s": round(elapsed, 3),
    }
    contract = case.get("output_contract") or req["raw"].get("output_contract") or req["merged"].get("output_contract")
    result["output_contract"] = contract if isinstance(contract, dict) else {}
    if isinstance(contract, dict):
        for key, spec in contract.items():
            if key in result:
                continue
            spec_text = json.dumps(spec, ensure_ascii=False).lower() if not isinstance(spec, str) else spec.lower()
            if any(tok in spec_text for tok in ("preflight", "pre-flight", "check report", "检查报告")):
                val = "preflight.json"
            elif any(tok in spec_text for tok in ("result.json", "result")):
                val = "result.json"
            elif any(tok in spec_text for tok in ("figure", "artwork", "image", "plot", "pdf", "tiff", "tif", "eps", "导出", "图稿", "图件")):
                val = req["file_name"]
            elif any(tok in spec_text for tok in ("limit", "uncertain", "note", "summary", "说明", "限制", "不确定")):
                val = "All checks passed." if all_pass else "Unmet items: " + "; ".join(failures)
            elif any(tok in spec_text for tok in ("status", "状态")):
                val = status
            elif any(tok in spec_text for tok in ("case_id", "case id")):
                val = case_id
            else:
                val = req["file_name"] if any(tok in key.lower() for tok in ("file", "figure", "art", "output", "图")) else ("preflight.json" if any(tok in key.lower() for tok in ("preflight", "check", "报告")) else "preflight.json")
            result[key] = val
    return result

def write_reports(out_dir, preflight, result):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "preflight.json").write_text(json.dumps(preflight, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

def save_artwork(fig, req, out_dir, rt):
    dest = out_dir / req["file_name"]
    if dest.exists():
        try:
            dest.unlink()
        except Exception:
            pass
    dpi = req["dpi"]
    trans = req["transparent"]
    fmt = req["fmt"]
    bg = req["background"]
    tmp = out_dir / (".tmp_" + req["file_name"] + (Path(req["file_name"]).suffix or ""))
    if tmp.exists():
        try:
            tmp.unlink()
        except Exception:
            pass
    render_kwargs = {"dpi": dpi, "transparent": trans}
    if not trans:
        render_kwargs["facecolor"] = bg
        render_kwargs["edgecolor"] = "none"
    if fmt == "TIFF":
        buf = io.BytesIO()
        fig.savefig(buf, format="png", **render_kwargs)
        buf.seek(0)
        with Image.open(buf) as im:
            mode = req["mode_expected"]
            if mode == "1":
                converted = im.convert("L").point(lambda x: 255 if x > 127 else 0, mode="1")
            elif mode == "CMYK":
                converted = im.convert("RGB").convert("CMYK")
            else:
                converted = im.convert(mode)
            save_kwargs = {"format": "TIFF", "dpi": (dpi, dpi), "compression": req["compression_expected"]}
            converted.save(tmp, **save_kwargs)
        os.replace(tmp, dest)
    else:
        fmt_save = "pdf" if fmt == "PDF" else "eps"
        if fmt == "EPS" and trans:
            render_kwargs["transparent"] = False
        fig.savefig(tmp, format=fmt_save, bbox_inches=None, pad_inches=0, **render_kwargs)
        os.replace(tmp, dest)
    return dest

def prepare_artwork_source(req, src_path, rt, inspect_only):
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            plt.close("all")
            base_cwd = os.getcwd()
            sys.path.insert(0, str(src_path.parent))
            try:
                os.chdir(src_path.parent)
                ns = runpy.run_path(str(src_path), run_name="provided_artwork")
                if "make_figure" not in ns or not callable(ns["make_figure"]):
                    raise ValueError("plot script must define make_figure()")
                fig = ns["make_figure"]()
            finally:
                os.chdir(base_cwd)
                try:
                    sys.path.remove(str(src_path.parent))
                except ValueError:
                    pass
            if not isinstance(fig, Figure):
                raise ValueError("make_figure() must return a matplotlib Figure")
            width_mm, height_mm = req["width_mm"], req["height_mm"]
            fw, fh = fig.get_size_inches()
            if width_mm is None and height_mm is None:
                width_mm, height_mm = fw * 25.4, fh * 25.4
            elif width_mm is None:
                width_mm = height_mm * (fw / fh if fh else 1.0)
            elif height_mm is None:
                height_mm = width_mm * (fh / fw if fw else 1.0)
            req["width_mm"], req["height_mm"] = float(width_mm), float(height_mm)
            fig.set_size_inches(req["width_mm"] / 25.4, req["height_mm"] / 25.4, forward=True)
            if not req["transparent"]:
                fig.patch.set_visible(True)
                fig.patch.set_alpha(1.0)
            apply_publication_rc(req)
            apply_style_and_fit(fig, req, rt)
            rt["missing_glyphs"] = check_missing_glyphs(fig, rt.get("font_chain", font_chain(req)))
            warning_texts = []
            for w in caught:
                msg = str(w.message)
                if msg not in warning_texts:
                    warning_texts.append(msg)
            rt["warnings"] = warning_texts
            return fig
    except Exception as exc:
        if not inspect_only:
            raise
        try:
            plt.close(fig)
        except Exception:
            pass
        fig = plt.figure(figsize=((req["width_mm"] or 100.0) / 25.4, (req["height_mm"] or 70.0) / 25.4))
        rt.update(font_chain=font_chain(req), labels_all=[], labels_meaningful=[], artist_clip=[], missing_glyphs=[])
        rt.setdefault("warnings", []).append(f"inspect-only source script unavailable: {type(exc).__name__}: {exc}")
        return fig

def report_failure(exc, out_dir, case=None, req=None, warnings_list=None, diagnostic=None):
    msg = f"{type(exc).__name__}: {exc}"
    tb = traceback.format_exc()
    case_id = case.get("case_id") if isinstance(case, dict) else None
    file_name = req.get("file_name") if isinstance(req, dict) else None
    fmt = req.get("fmt") if isinstance(req, dict) else None
    if diagnostic is None:
        diagnostic = tb.splitlines()[-1] if tb and tb.strip() else msg
    pre = failed_preflight_payload(msg, case_id=case_id, file_name=file_name, fmt=fmt,
                                   warnings=warnings_list or [], diagnostic=diagnostic)
    present = bool(file_name and (Path(out_dir) / file_name).is_file())
    res = build_failure_result(pre, present, case_id=case_id, artwork=file_name)
    try:
        write_reports(out_dir, pre, res)
    except Exception:
        pass
    print(json.dumps({"status": res["status"], "error": msg}, ensure_ascii=False), file=sys.stderr)
    return 2

def run(argv=None):
    t0 = time.time()
    ap = argparse.ArgumentParser(description="Export a Matplotlib figure factory and inspect the delivered TIFF/PDF/EPS.")
    ap.add_argument("requirements", type=Path, help="requirements JSON")
    ap.add_argument("script", type=Path, help="python file defining make_figure()")
    ap.add_argument("output", type=Path, help="output directory")
    ap.add_argument("--inspect-only", type=Path, default=None, help="inspect an existing artwork without exporting")
    args = ap.parse_args(argv)
    req_path = args.requirements.resolve()
    src_path = args.script.resolve()
    out_dir = args.output.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(req_path.read_text(encoding="utf-8-sig"))
    req = parse_requirements(cfg)
    case_candidates = [req_path.parent / "case.json", src_path.parent / "case.json"]
    if Path("/input/case.json").is_file():
        case_candidates.append(Path("/input/case.json"))
    case = cfg
    for cp in case_candidates:
        if cp.is_file():
            try:
                loaded = json.loads(cp.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    case = loaded
                    break
            except Exception:
                pass
    if isinstance(case.get("requirements"), dict):
        nested = case.get("requirements")
        if lookup(nested, "file_name", "filename", "output_filename"):
            cfg_effective = {**case, **nested}
            req = parse_requirements(cfg_effective)
            cfg = cfg_effective
    rt = {"warnings": [], "errors": []}
    apply_publication_rc(req)
    fig = None
    preflight = None
    result = None
    dest = out_dir / req["file_name"]
    try:
        fig = prepare_artwork_source(req, src_path, rt, args.inspect_only is not None)
        if args.inspect_only is None:
            dest = save_artwork(fig, req, out_dir, rt)
        else:
            dest = args.inspect_only.resolve()
            req["fmt"] = "TIFF" if dest.suffix.lower() in (".tif", ".tiff") else dest.suffix[1:].upper()
        rt["font_chain"] = rt.get("font_chain") or font_chain(req)

        source_ctx = {
            "labels_all": rt.get("labels_all", []),
            "labels_meaningful": rt.get("labels_meaningful", []),
            "artist_clip": rt.get("artist_clip", []),
            "font_chain": rt.get("font_chain"),
            "missing_glyphs": rt.get("missing_glyphs", []),
            "images": source_images(fig) if fig is not None else [],
        }
        actual, companion, basis, eps_note = measure_delivered(
            req, dest, fig, source_ctx, inspect_only=(args.inspect_only is not None))
        rt["eps_render_note"] = eps_note
        checks = build_checks(req, actual, source_ctx, companion, basis, [])
        remediation_attempts = []

        def fixable_size_failure(rows):
            failed = {c["metric"] for c in rows if not c["pass"]}
            return bool(failed & {"file_bytes", "size_mb"}) and req["fmt"] == "TIFF" and not req.get("compression_given")

        if args.inspect_only is None and fixable_size_failure(checks) and fig is not None:
            before_metrics = {c["metric"]: c["measured"] for c in checks if c["metric"] in ("file_bytes", "size_mb")}
            original_comp = req["compression_expected"]
            alt_comp = "tiff_adobe_deflate" if original_comp != "tiff_adobe_deflate" else "tiff_lzw"
            req["compression_expected"] = alt_comp
            try:
                dest = save_artwork(fig, req, out_dir, rt)
                actual2, companion2, basis2, eps_note2 = measure_delivered(
                    req, dest, fig, source_ctx, inspect_only=False)
                checks2 = build_checks(req, actual2, source_ctx, companion2, basis2, [])
                after_metrics = {c["metric"]: c["measured"] for c in checks2 if c["metric"] in ("file_bytes", "size_mb")}
                resolved = all(c["pass"] for c in checks2)
                remediation_attempts.append({
                    "attempt": 1,
                    "reason": "file_bytes/size_mb exceeded while TIFF compression was not specified",
                    "action": f"re-export TIFF with lossless compression '{alt_comp}' (was '{original_comp}')",
                    "before_measured": before_metrics, "after_measured": after_metrics,
                    "resolved": bool(resolved), "final_status": "PASS" if resolved else "FAIL",
                })
                actual, companion, basis = actual2, companion2, basis2
                rt["eps_render_note"] = eps_note2
                checks = checks2
            except Exception as exc:
                remediation_attempts.append({
                    "attempt": 1,
                    "reason": "file_bytes/size_mb exceeded while TIFF compression was not specified",
                    "action": f"re-export TIFF with lossless compression '{alt_comp}' (was '{original_comp}')",
                    "before_measured": before_metrics, "after_measured": {},
                    "resolved": False, "final_status": "FAIL", "error": f"{type(exc).__name__}: {exc}",
                })

        all_pass = all(c["pass"] for c in checks)
        failures = [c["metric"] for c in checks if not c["pass"]]
        errors = []
        status_sum = status_summary(checks)
        limitations = build_limitations(checks)
        remediations = build_remediations(checks)
        preflight = {
            "case_id": case.get("case_id") or cfg.get("case_id"),
            "file_name": req["file_name"],
            "format": req["fmt"],
            "inspected_file": str(dest),
            "checks": checks,
            "metrics": {c["metric"]: {"required": c["required"], "measured": c["measured"], "pass": c["pass"],
                                      "status": c["status"], "root_cause": c["root_cause"],
                                      "remediation": c["remediation"]} for c in checks},
            "all_pass": all_pass,
            "failures": failures,
            "limitations": limitations,
            "remediations": remediations,
            "remediation_attempts": remediation_attempts,
            "status_summary": status_sum,
            "warnings": rt.get("warnings", []),
            "errors": errors,
            "measurement_basis": basis,
            "requirements": {k: v for k, v in req["raw"].items() if clean(k) not in METADATA_KEYS},
            "observations": {
                "normalized_requirements": {k: v for k, v in req.items() if k not in ("raw", "merged", "fonts_dict", "camera")},
                "actual": actual,
                "companion_pdf": companion["pdf"] if companion else None,
                "labels_meaningful": source_ctx["labels_meaningful"],
                "artist_clip": source_ctx["artist_clip"],
                "missing_glyphs": source_ctx["missing_glyphs"],
                "font_chain": source_ctx["font_chain"],
                "layout_fit": rt.get("layout_fit"),
                "camera_insert_notes": "effective ppi uses placed width/height in PDF points; native pixels are decoded without upsampling",
            },
        }
        result = build_result(req, case, preflight, dest, out_dir, time.time() - t0)
        write_reports(out_dir, preflight, result)
        summary = {"status": result["status"], "all_pass": all_pass, "artwork": req["file_name"],
                   "preflight": "preflight.json", "result": "result.json", "failures": failures}
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except Exception as exc:
        return report_failure(exc, out_dir, case, req, rt.get("warnings", []))
    finally:
        if fig is not None:
            try:
                plt.close(fig)
            except Exception:
                pass

if __name__ == "__main__":
    try:
        sys.exit(run())
    except SystemExit:
        raise
    except Exception as exc:
        try:
            out = Path(sys.argv[3]).resolve() if len(sys.argv) >= 4 else Path.cwd()
            out.mkdir(parents=True, exist_ok=True)
            msg = f"{type(exc).__name__}: {exc}"
            report_failure(exc, out, diagnostic=(msg.splitlines()[-1] if msg else msg))
        except Exception:
            print(json.dumps({"status": "failed", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)