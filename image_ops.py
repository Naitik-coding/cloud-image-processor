"""
Pure image processing operations using Pillow.

Contains the three core tools for the Cloud Image Processor:
1. convert_format: Convert between JPG, PNG, WebP, BMP, TIFF, GIF.
2. compress_image: Compress maintaining format with quality presets. Never larger than input.
3. convert_to_pdf: Convert image to single-page PDF (Fit to image or A4).

These functions have no AWS or external service dependencies and are directly unit-testable.
"""

import os
import re
import shutil
from typing import Dict, Any
from PIL import Image, ImageOps

# Decompression bomb DOS protection (caps image dimensions to ~100 megapixels)
Image.MAX_IMAGE_PIXELS = 100_000_000

# Allowed extensions for inputs
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif", "gif"}

# Supported tools/operations
OPERATIONS = {"convert", "compress", "pdf"}

# Supported target formats for conversion
CONVERT_FORMATS = {"jpg", "png", "webp", "bmp", "tiff", "gif"}

# Compression quality presets
COMPRESS_PRESETS = {
    "high": 85,
    "balanced": 70,
    "small": 50,
}

# PDF page size presets
PDF_PAGE_SIZES = {"fit", "a4"}

# Canonical Pillow format names
PILLOW_FORMAT_MAP = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "tif": "TIFF",
    "gif": "GIF",
}

# Content types for HTTP and S3 responses
CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "tiff": "image/tiff",
    "tif": "image/tiff",
    "gif": "image/gif",
    "pdf": "application/pdf",
}

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def sanitize_filename(name: str | None, default: str = "image.png") -> str:
    """
    Sanitize filename to prevent directory traversal or invalid characters.
    Keeps only [A-Za-z0-9._-].
    """
    name = os.path.basename(name or default)
    name = _UNSAFE.sub("_", name).strip("._") or default
    return name[:120]


def get_extension(filename: str) -> str:
    """Return normalized lowercase extension without leading dot."""
    ext = os.path.splitext(filename)[1].lower().lstrip(".")
    return "jpg" if ext == "jpeg" else ext


def remove_alpha_channel(img: Image.Image, bg_color=(255, 255, 255)) -> Image.Image:
    """
    Composite transparent images (RGBA, LA, P with transparency) on a solid background (default white).
    Returns an RGB image. Essential for formats like JPEG and BMP that lack alpha channels.
    """
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img_rgba = img.convert("RGBA")
        background = Image.new("RGBA", img_rgba.size, bg_color + (255,))
        composite = Image.alpha_composite(background, img_rgba)
        return composite.convert("RGB")
    elif img.mode != "RGB":
        return img.convert("RGB")
    return img


def open_and_orient(path: str) -> Image.Image:
    """
    Open an image file, verify integrity, and apply EXIF orientation transpose
    so phone photos are oriented correctly.
    """
    img = Image.open(path)
    # Check if image is valid by reading pixels/dimensions
    img.load()
    # Handle phone orientation
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    return img


def convert_format(in_path: str, out_path: str, target_format: str) -> Dict[str, Any]:
    """
    Convert an image from one format to another.
    - Transparent images converted to JPG or BMP are composited on white.
    - JPG quality=92, optimize=True.
    - WebP quality=90.
    - PNG optimize=True.
    """
    norm_fmt = target_format.lower().lstrip(".")
    if norm_fmt == "jpeg":
        norm_fmt = "jpg"
    if norm_fmt not in CONVERT_FORMATS:
        raise ValueError(f"Unsupported target format: '{target_format}'. Must be one of {sorted(CONVERT_FORMATS)}")

    pillow_fmt = PILLOW_FORMAT_MAP[norm_fmt]
    img = open_and_orient(in_path)

    # If saving to JPG or BMP, alpha must be removed
    if norm_fmt in ("jpg", "bmp"):
        img = remove_alpha_channel(img)

    save_kwargs: Dict[str, Any] = {}
    if norm_fmt == "jpg":
        save_kwargs = {"quality": 92, "optimize": True}
    elif norm_fmt == "webp":
        save_kwargs = {"quality": 90}
    elif norm_fmt == "png":
        save_kwargs = {"optimize": True}
    elif norm_fmt == "tiff":
        save_kwargs = {"compression": "tiff_deflate"}

    img.save(out_path, format=pillow_fmt, **save_kwargs)
    out_size = os.path.getsize(out_path)

    return {
        "out_path": out_path,
        "format": norm_fmt,
        "output_size": out_size,
    }


def compress_image(in_path: str, out_path: str, quality_preset: str = "balanced", format_hint: str | None = None) -> Dict[str, Any]:
    """
    Compress an image keeping its input format.
    Presets:
      - 'high': 85
      - 'balanced': 70
      - 'small': 50

    Rule: Never return a file larger than input. If compression yields equal or larger size,
    the original file is copied and 'already_optimized' is returned as True.
    """
    preset = quality_preset.lower()
    if preset not in COMPRESS_PRESETS:
        raise ValueError(f"Invalid quality preset: '{quality_preset}'. Must be one of {list(COMPRESS_PRESETS.keys())}")

    q = COMPRESS_PRESETS[preset]
    in_size = os.path.getsize(in_path)

    # Determine input format: check format_hint, then filename extension, then image header
    in_ext = (format_hint or "").lower().lstrip(".")
    if in_ext == "jpeg":
        in_ext = "jpg"
    if in_ext not in ALLOWED_EXTENSIONS:
        in_ext = get_extension(in_path)

    img = open_and_orient(in_path)
    if in_ext not in ALLOWED_EXTENSIONS:
        raw_fmt = (img.format or "").lower()
        if raw_fmt == "jpeg":
            raw_fmt = "jpg"
        in_ext = raw_fmt

    if in_ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file format: '{in_ext}'")

    pillow_fmt = PILLOW_FORMAT_MAP.get(in_ext, img.format or "JPEG")

    if in_ext == "jpg":
        img = remove_alpha_channel(img)
        img.save(out_path, format="JPEG", quality=q, optimize=True, progressive=True)
    elif in_ext == "webp":
        img.save(out_path, format="WEBP", quality=q, method=6)
    elif in_ext == "png":
        if preset in ("balanced", "small"):
            # Palette quantize to 256 colors for genuine compression
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                # Pillow quantize supports RGBA
                quantized = img.quantize(colors=256)
                quantized.save(out_path, format="PNG", optimize=True)
            else:
                quantized = img.convert("RGB").quantize(colors=256)
                quantized.save(out_path, format="PNG", optimize=True)
        else:
            # High quality: preserve colors, optimize compression level
            img.save(out_path, format="PNG", optimize=True)
    elif in_ext == "gif":
        img.save(out_path, format="GIF", optimize=True)
    elif in_ext in ("tiff", "tif"):
        img.save(out_path, format="TIFF", compression="tiff_deflate")
    elif in_ext == "bmp":
        # BMP is uncompressed; save as-is
        img.save(out_path, format="BMP")
    else:
        img.save(out_path, format=pillow_fmt)

    out_size = os.path.getsize(out_path)

    # GUARANTEE: Never return a file bigger than the input
    if out_size >= in_size:
        shutil.copy2(in_path, out_path)
        out_size = in_size
        already_optimized = True
    else:
        already_optimized = False

    saved_bytes = max(0, in_size - out_size)
    saved_percent = round((saved_bytes / in_size) * 100, 1) if in_size > 0 else 0.0

    return {
        "out_path": out_path,
        "input_size": in_size,
        "output_size": out_size,
        "saved_bytes": saved_bytes,
        "saved_percent": saved_percent,
        "already_optimized": already_optimized,
    }


def convert_to_pdf(in_path: str, out_path: str, page_size: str = "fit") -> Dict[str, Any]:
    """
    Convert an image into a single-page PDF.
    - 'fit': page size equals image dimensions.
    - 'a4': scaled to fit centered on a white A4 page at 150 DPI (1240 x 1754 px).
    Always converts to RGB since Pillow PDF writer does not accept RGBA.
    """
    page_mode = page_size.lower()
    if page_mode not in PDF_PAGE_SIZES:
        raise ValueError(f"Invalid page size: '{page_size}'. Must be one of {list(PDF_PAGE_SIZES)}")

    img = open_and_orient(in_path)
    # PDF requires RGB (no alpha)
    img = remove_alpha_channel(img)

    if page_mode == "fit":
        img.save(out_path, "PDF", resolution=100.0)
    elif page_mode == "a4":
        # A4 at 150 DPI is 1240 x 1754 pixels
        canvas_w, canvas_h = 1240, 1754
        # Add 40px margins: usable area 1160 x 1674
        margin = 40
        max_w = canvas_w - (margin * 2)
        max_h = canvas_h - (margin * 2)

        img_copy = img.copy()
        img_copy.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)

        canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
        offset_x = (canvas_w - img_copy.width) // 2
        offset_y = (canvas_h - img_copy.height) // 2
        canvas.paste(img_copy, (offset_x, offset_y))
        canvas.save(out_path, "PDF", resolution=150.0)

    out_size = os.path.getsize(out_path)
    return {
        "out_path": out_path,
        "output_size": out_size,
        "page_size": page_mode,
    }
