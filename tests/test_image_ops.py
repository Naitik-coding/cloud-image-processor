"""
Unit tests for image_ops.py (pure functions, no AWS dependencies).

Verifies:
1. PNG with transparency converted to JPG (composited on white background).
2. JPG converted to WebP.
3. Compression guarantee: output is NEVER larger than input (returns original bytes if larger).
4. Image converted to PDF (both 'fit' and 'a4' modes, valid %PDF header).
5. EXIF rotation orientation handling.
6. Corrupt file rejection and error handling.
"""

import io
import os
import shutil
import tempfile
import pytest
from PIL import Image

import image_ops


@pytest.fixture
def tmp_dir():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_png_alpha_to_jpg_white_background(tmp_dir):
    """
    Test Tool 1 (Convert):
    RGBA PNG with transparent corners converted to JPG must composite on a solid white background.
    """
    # Create an RGBA image: 100x100 with transparent background and red square in center
    img = Image.new("RGBA", (100, 100), (0, 0, 0, 0)) # fully transparent
    # Paint center 50x50 red
    for x in range(25, 75):
        for y in range(25, 75):
            img.putpixel((x, y), (255, 0, 0, 255))

    in_path = os.path.join(tmp_dir, "transparent.png")
    out_path = os.path.join(tmp_dir, "converted.jpg")
    img.save(in_path, format="PNG")

    res = image_ops.convert_format(in_path, out_path, "jpg")
    assert os.path.exists(out_path)
    assert res["format"] == "jpg"
    assert res["output_size"] > 0

    # Verify converted image is RGB and transparent corner (0,0) became pure white (255, 255, 255)
    with Image.open(out_path) as out_img:
        assert out_img.mode == "RGB"
        assert out_img.format == "JPEG"
        pixel_corner = out_img.getpixel((0, 0))
        assert pixel_corner == (255, 255, 255), f"Expected white (255,255,255), got {pixel_corner}"
        pixel_center = out_img.getpixel((50, 50))
        # Center should be red (close to 255, 0, 0 due to JPEG compression)
        assert pixel_center[0] > 200 and pixel_center[1] < 50 and pixel_center[2] < 50


def test_jpg_to_webp(tmp_dir):
    """
    Test Tool 1 (Convert):
    JPG converted to WebP produces a valid WEBP image with correct dimensions.
    """
    img = Image.new("RGB", (200, 150), (40, 120, 200))
    in_path = os.path.join(tmp_dir, "sample.jpg")
    out_path = os.path.join(tmp_dir, "sample.webp")
    img.save(in_path, format="JPEG", quality=90)

    res = image_ops.convert_format(in_path, out_path, "webp")
    assert res["format"] == "webp"
    assert os.path.exists(out_path)

    with Image.open(out_path) as out_img:
        assert out_img.format == "WEBP"
        assert out_img.size == (200, 150)


def test_compress_never_larger_than_input(tmp_dir):
    """
    Test Tool 2 (Compress):
    Guarantee that compression NEVER returns a file larger than input.
    If compressed result is larger or equal, returns original bytes and already_optimized=True.
    """
    # 1. Normal compressible image: 400x400 photo-like gradient
    img = Image.new("RGB", (400, 400))
    for x in range(400):
        for y in range(400):
            img.putpixel((x, y), (x % 256, y % 256, (x + y) % 256))

    in_path = os.path.join(tmp_dir, "photo.jpg")
    out_path = os.path.join(tmp_dir, "photo_compressed.jpg")
    img.save(in_path, format="JPEG", quality=98)
    orig_size = os.path.getsize(in_path)

    res = image_ops.compress_image(in_path, out_path, quality_preset="balanced")
    assert res["output_size"] <= orig_size
    assert res["already_optimized"] is False
    assert res["saved_percent"] > 0

    # 2. Pathological case: A tiny 8x8 image already saved at ultra-low quality
    # Saving it again with headers or metadata would normally increase file size.
    tiny = Image.new("RGB", (8, 8), (100, 100, 100))
    tiny_in = os.path.join(tmp_dir, "tiny.jpg")
    tiny_out = os.path.join(tmp_dir, "tiny_compressed.jpg")
    tiny.save(tiny_in, format="JPEG", quality=20)
    tiny_orig_size = os.path.getsize(tiny_in)

    res_tiny = image_ops.compress_image(tiny_in, tiny_out, quality_preset="high")
    assert res_tiny["output_size"] <= tiny_orig_size
    assert os.path.getsize(tiny_out) <= tiny_orig_size
    # If it was larger, it should have reverted to original bytes
    if res_tiny["output_size"] == tiny_orig_size:
        assert res_tiny["already_optimized"] is True


def test_convert_to_pdf_both_modes(tmp_dir):
    """
    Test Tool 3 (Convert to PDF):
    Both 'fit' (image size) and 'a4' (1240x1754 px at 150 DPI) generate valid PDFs with %PDF header.
    """
    img = Image.new("RGBA", (300, 200), (34, 139, 34, 255))
    in_path = os.path.join(tmp_dir, "graphic.png")
    img.save(in_path, format="PNG")

    # Mode 1: fit to image
    pdf_fit = os.path.join(tmp_dir, "graphic_fit.pdf")
    res_fit = image_ops.convert_to_pdf(in_path, pdf_fit, page_size="fit")
    assert res_fit["page_size"] == "fit"
    assert os.path.exists(pdf_fit)
    with open(pdf_fit, "rb") as f:
        header = f.read(5)
        assert header.startswith(b"%PDF"), f"Invalid PDF header: {header}"

    # Mode 2: A4
    pdf_a4 = os.path.join(tmp_dir, "graphic_a4.pdf")
    res_a4 = image_ops.convert_to_pdf(in_path, pdf_a4, page_size="a4")
    assert res_a4["page_size"] == "a4"
    assert os.path.exists(pdf_a4)
    with open(pdf_a4, "rb") as f:
        header = f.read(5)
        assert header.startswith(b"%PDF"), f"Invalid PDF header: {header}"


def test_exif_rotation_handling(tmp_dir):
    """
    Test EXIF orientation handling:
    Phone camera photos with orientation EXIF tags must be automatically transposed.
    """
    # Create an image 100 wide x 50 high
    img = Image.new("RGB", (100, 50), (120, 180, 240))
    # EXIF tag 0x0112 is Orientation; value 6 means 90 degrees CCW
    exif = img.getexif()
    exif[0x0112] = 6 # Rotated 90 CW

    in_path = os.path.join(tmp_dir, "phone.jpg")
    img.save(in_path, format="JPEG", exif=exif)

    oriented = image_ops.open_and_orient(in_path)
    # Orientation 6 rotates by 270 or 90 so width and height flip (50, 100)
    assert oriented.size == (50, 100), f"Expected rotated dimensions (50, 100), got {oriented.size}"


def test_corrupted_file_rejection(tmp_dir):
    """
    Test integrity check:
    Corrupted files or random byte sequences must be rejected with an exception.
    """
    bad_path = os.path.join(tmp_dir, "corrupt.png")
    with open(bad_path, "wb") as f:
        f.write(b"NOT_A_REAL_IMAGE_DATA_1234567890")

    out_path = os.path.join(tmp_dir, "output.jpg")
    with pytest.raises(Exception):
        image_ops.convert_format(bad_path, out_path, "jpg")
