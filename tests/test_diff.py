"""Tests: screenshot diffing (stdlib PNG codec + pixel/hash diff).

Test PNGs are built here with zlib directly - independent of
guia.diff.encode_png - so a codec bug cannot mask itself.
"""

import struct
import unittest
import zlib

from guia.diff import (
    average_hash,
    decode_png,
    diff_images,
    diff_png_bytes,
    encode_png,
    hamming,
)
from guia.errors import DiffError


def make_png(width, height, pixels, color_type=2):
    """Build a PNG (filter 0) from a flat list of channel tuples."""
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    raw = bytearray()
    i = 0
    for _y in range(height):
        raw.append(0)
        for _x in range(width):
            raw.extend(pixels[i])
            i += 1
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)

    def chunk(ctype, payload):
        return (struct.pack(">I", len(payload)) + ctype + payload
                + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def solid(width, height, rgb):
    return [(rgb[0], rgb[1], rgb[2])] * (width * height)


class TestDecode(unittest.TestCase):
    def test_round_trip_via_module_encoder(self):
        rgb = bytes([10, 20, 30] * 4 + [200, 100, 50] * 4)  # 4x2 RGB
        img = decode_png(encode_png(4, 2, rgb))
        self.assertEqual((img.width, img.height), (4, 2))
        self.assertEqual(img.rgb, rgb)

    def test_decode_rgb(self):
        png = make_png(2, 1, [(255, 0, 0), (0, 255, 0)])
        img = decode_png(png)
        self.assertEqual(img.pixel(0, 0), (255, 0, 0))
        self.assertEqual(img.pixel(1, 0), (0, 255, 0))

    def test_decode_grey(self):
        png = make_png(2, 1, [(77,), (200,)], color_type=0)
        img = decode_png(png)
        self.assertEqual(img.pixel(0, 0), (77, 77, 77))
        self.assertEqual(img.pixel(1, 0), (200, 200, 200))

    def test_decode_rgba_composites_on_white(self):
        # Fully transparent red over white == white; opaque blue == blue.
        png = make_png(2, 1, [(255, 0, 0, 0), (0, 0, 255, 255)],
                       color_type=6)
        img = decode_png(png)
        self.assertEqual(img.pixel(0, 0), (255, 255, 255))
        self.assertEqual(img.pixel(1, 0), (0, 0, 255))

    def test_not_png_raises(self):
        with self.assertRaises(DiffError):
            decode_png(b"definitely not a png")

    def test_truncated_raises(self):
        png = make_png(2, 2, solid(2, 2, (1, 2, 3)))
        with self.assertRaises(DiffError):
            decode_png(png[:20])

    def test_filtered_rows_decode(self):
        # encode_png writes filter 0; build a Sub-filtered PNG by hand.
        width, height = 3, 1
        raw = bytes([1, 10, 20, 30, 5, 5, 5, 5, 5, 5])  # Sub filter
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        idat = zlib.compress(raw)

        def chunk(ctype, payload):
            return (struct.pack(">I", len(payload)) + ctype + payload
                    + struct.pack(">I",
                                  zlib.crc32(ctype + payload) & 0xFFFFFFFF))

        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
               + chunk(b"IDAT", idat) + chunk(b"IEND", b""))
        img = decode_png(png)
        self.assertEqual(img.pixel(0, 0), (10, 20, 30))
        self.assertEqual(img.pixel(1, 0), (15, 25, 35))
        self.assertEqual(img.pixel(2, 0), (20, 30, 40))


class TestDiff(unittest.TestCase):
    def test_identical_is_unchanged(self):
        a = decode_png(make_png(10, 10, solid(10, 10, (255, 255, 255))))
        b = decode_png(make_png(10, 10, solid(10, 10, (255, 255, 255))))
        result = diff_images(a, b)
        self.assertEqual(result.changed_pixels, 0)
        self.assertEqual(result.changed_ratio, 0.0)
        self.assertIsNone(result.bbox)
        self.assertFalse(result.changed)
        self.assertEqual(result.hash_distance, 0)

    def test_one_pixel_change_detected_with_bbox(self):
        white = solid(10, 10, (255, 255, 255))
        changed = list(white)
        changed[3 * 10 + 7] = (0, 0, 0)
        a = decode_png(make_png(10, 10, white))
        b = decode_png(make_png(10, 10, changed))
        result = diff_images(a, b)
        self.assertEqual(result.changed_pixels, 1)
        self.assertEqual(result.bbox, (7, 3, 7, 3))
        self.assertTrue(result.changed)

    def test_large_change_ratio(self):
        white = solid(10, 10, (255, 255, 255))
        half = [(0, 0, 0) if i < 50 else (255, 255, 255)
                for i in range(100)]
        result = diff_png_bytes(make_png(10, 10, white),
                                make_png(10, 10, half))
        self.assertAlmostEqual(result.changed_ratio, 0.5)
        self.assertEqual(result.bbox, (0, 0, 9, 4))

    def test_sub_threshold_noise_ignored(self):
        white = solid(4, 4, (255, 255, 255))
        noisy = list(white)
        noisy[0] = (250, 250, 250)  # 5 per channel < default threshold 12
        result = diff_png_bytes(make_png(4, 4, white),
                                make_png(4, 4, noisy))
        self.assertEqual(result.changed_pixels, 0)
        self.assertFalse(result.changed)

    def test_size_mismatch_raises(self):
        a = decode_png(make_png(4, 4, solid(4, 4, (0, 0, 0))))
        b = decode_png(make_png(5, 4, solid(5, 4, (0, 0, 0))))
        with self.assertRaises(DiffError):
            diff_images(a, b)

    def test_average_hash_distance(self):
        top_black = ([(0, 0, 0)] * 32 + [(255, 255, 255)] * 32)
        bottom_black = ([(255, 255, 255)] * 32 + [(0, 0, 0)] * 32)
        h1 = average_hash(decode_png(make_png(8, 8, top_black)))
        h2 = average_hash(decode_png(make_png(8, 8, bottom_black)))
        h3 = average_hash(decode_png(make_png(8, 8, top_black)))
        self.assertEqual(h1, h3)
        self.assertGreater(hamming(h1, h2), 0)


if __name__ == "__main__":
    unittest.main()
