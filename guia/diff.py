"""Screenshot diffing - pure stdlib, zero dependencies.

Screenshots are PNGs (what Chrome's CDP screenshot returns). This module
decodes them with ``zlib`` only - no Pillow, no numpy - so the agent has
no image dependency at all:

- ``decode_png`` / ``encode_png``: 8-bit non-interlaced PNG, colour types
  0 (grey), 2 (RGB), 3 (palette), 4 (grey+alpha), 6 (RGBA). Interlaced
  PNGs and other bit depths raise ``DiffError``.
- ``diff_images``: per-pixel absolute difference, changed-pixel ratio,
  bounding box of the changed region, and an average-hash distance.
- ``average_hash``: 8x8 perceptual hash, for a cheap "did the page
  change at all" signal that survives tiny rendering noise.

A diff *proves* an action had a visible effect; it never proves the
*right* effect - that is what visual validation (validate.py) is for.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass

from .errors import DiffError


@dataclass(frozen=True)
class ImageData:
    width: int
    height: int
    rgb: bytes  # width * height * 3, row-major, top to bottom

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        i = (y * self.width + x) * 3
        return (self.rgb[i], self.rgb[i + 1], self.rgb[i + 2])

    def sha256(self) -> str:
        return hashlib.sha256(self.rgb).hexdigest()[:16]


@dataclass(frozen=True)
class DiffResult:
    changed_pixels: int
    total_pixels: int
    changed_ratio: float
    bbox: tuple[int, int, int, int] | None  # (x0, y0, x1, y1) inclusive
    hash_distance: int  # hamming distance between average hashes
    changed: bool

    def summary(self) -> dict:
        return {
            "changed_pixels": self.changed_pixels,
            "total_pixels": self.total_pixels,
            "changed_ratio": round(self.changed_ratio, 6),
            "bbox": list(self.bbox) if self.bbox else None,
            "hash_distance": self.hash_distance,
            "changed": self.changed,
        }


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> ImageData:
    """Decode a PNG into RGB pixels. Stdlib only."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise DiffError("not a PNG file (bad signature)")
    pos = 8
    width = height = bit_depth = color_type = None
    interlace = 0
    palette: bytes | None = None
    transparency: bytes | None = None
    idat = bytearray()
    while pos < len(data):
        if pos + 8 > len(data):
            raise DiffError("truncated PNG chunk header")
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if len(chunk) != length:
            raise DiffError("truncated PNG chunk")
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = \
                struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"PLTE":
            palette = bytes(chunk)
        elif ctype == b"tRNS":
            transparency = bytes(chunk)
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
        pos += 8 + length + 4
    if width is None:
        raise DiffError("PNG has no IHDR chunk")
    if interlace != 0:
        raise DiffError("interlaced PNG not supported")
    if bit_depth != 8:
        raise DiffError(f"PNG bit depth {bit_depth} not supported (need 8)")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise DiffError(f"PNG colour type {color_type} not supported")
    if color_type == 3 and palette is None:
        raise DiffError("palette PNG without PLTE chunk")
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise DiffError(f"PNG IDAT decompression failed: {exc}") from exc
    stride = width * channels
    expected = (stride + 1) * height
    if len(raw) < expected:
        raise DiffError(f"PNG scanlines truncated ({len(raw)} < {expected})")
    rgb = bytearray(width * height * 3)
    prev = bytearray(stride)
    for y in range(height):
        row_start = y * (stride + 1)
        filter_type = raw[row_start]
        row = bytearray(raw[row_start + 1:row_start + 1 + stride])
        if filter_type == 0:
            pass
        elif filter_type == 1:  # Sub
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 0xFF
        elif filter_type == 2:  # Up
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif filter_type == 3:  # Average
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((a + prev[i]) // 2)) & 0xFF
        elif filter_type == 4:  # Paeth
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                row[i] = (row[i] + _paeth(a, b, c)) & 0xFF
        else:
            raise DiffError(f"unknown PNG filter type {filter_type}")
        prev = row
        out = y * width * 3
        for x in range(width):
            base = x * channels
            if color_type == 0:  # grey
                g = row[base]
                rgb[out:out + 3] = bytes((g, g, g))
            elif color_type == 2:  # RGB
                rgb[out:out + 3] = row[base:base + 3]
            elif color_type == 3:  # palette
                idx = row[base]
                rgb[out:out + 3] = palette[idx * 3:idx * 3 + 3]
            elif color_type == 4:  # grey + alpha: composite on white
                g, a = row[base], row[base + 1]
                v = (g * a + 255 * (255 - a)) // 255
                rgb[out:out + 3] = bytes((v, v, v))
            elif color_type == 6:  # RGBA: composite on white
                r, g, b, a = row[base:base + 4]
                inv = 255 - a
                rgb[out:out + 3] = bytes((
                    (r * a + 255 * inv) // 255,
                    (g * a + 255 * inv) // 255,
                    (b * a + 255 * inv) // 255))
            out += 3
    return ImageData(width=width, height=height, rgb=bytes(rgb))


def encode_png(width: int, height: int, rgb: bytes) -> bytes:
    """Encode RGB pixels as a minimal PNG (filter 0). Used by tests
    and by the fake browser; the real browser supplies its own PNGs."""
    if len(rgb) != width * height * 3:
        raise DiffError("rgb length does not match dimensions")
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(rgb[y * width * 3:(y + 1) * width * 3])
    idat = zlib.compress(bytes(raw), level=6)

    def chunk(ctype: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + ctype + payload
                + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def average_hash(image: ImageData) -> int:
    """64-bit average hash: downsample to 8x8 grey, bit per cell above mean."""
    cells = []
    for gy in range(8):
        for gx in range(8):
            total = count = 0
            for y in range(gy * image.height // 8,
                           (gy + 1) * image.height // 8 or 1):
                for x in range(gx * image.width // 8,
                               (gx + 1) * image.width // 8 or 1):
                    r, g, b = image.pixel(x, y)
                    total += (r * 299 + g * 587 + b * 114) // 1000
                    count += 1
            cells.append(total // max(count, 1))
    mean = sum(cells) // len(cells)
    bits = 0
    for i, value in enumerate(cells):
        if value > mean:
            bits |= 1 << (63 - i)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def diff_images(before: ImageData, after: ImageData, *,
                min_changed_ratio: float = 0.001,
                per_pixel_threshold: int = 12) -> DiffResult:
    """Pixel diff between two screenshots of the same size.

    A pixel counts as changed when any channel differs by more than
    ``per_pixel_threshold`` (absorbs antialiasing/subpixel noise).
    ``changed`` is True when the changed ratio reaches ``min_changed_ratio``.
    """
    if (before.width, before.height) != (after.width, after.height):
        raise DiffError(
            f"screenshot sizes differ: {before.width}x{before.height} vs "
            f"{after.width}x{after.height} - viewport changed mid-run?")
    total = before.width * before.height
    changed = 0
    x0 = y0 = 1 << 30
    x1 = y1 = -1
    a, b = before.rgb, after.rgb
    for i in range(total):
        o = i * 3
        if (abs(a[o] - b[o]) > per_pixel_threshold
                or abs(a[o + 1] - b[o + 1]) > per_pixel_threshold
                or abs(a[o + 2] - b[o + 2]) > per_pixel_threshold):
            changed += 1
            x, y = i % before.width, i // before.width
            x0, y0 = min(x0, x), min(y0, y)
            x1, y1 = max(x1, x), max(y1, y)
    ratio = changed / total if total else 0.0
    bbox = (x0, y0, x1, y1) if changed else None
    distance = hamming(average_hash(before), average_hash(after))
    return DiffResult(
        changed_pixels=changed,
        total_pixels=total,
        changed_ratio=ratio,
        bbox=bbox,
        hash_distance=distance,
        changed=ratio >= min_changed_ratio,
    )


def diff_png_bytes(before_png: bytes, after_png: bytes, **kwargs) -> DiffResult:
    """Convenience: decode two PNG byte strings and diff them."""
    return diff_images(decode_png(before_png), decode_png(after_png), **kwargs)
