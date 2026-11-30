"""用已知透明度的合成素材检验压缩后的轮廓、细线和封闭底色。"""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from cutout import cutout, split_sprites


class CutoutTest(unittest.TestCase):
    """生成具有已知真值的局部图案，不依赖外部样图。"""

    def test_jpeg_contour(self):
        """以抗锯齿深色圆形为真值，分别检验轮廓位置、透明过渡和残色。"""
        mask = Image.new("L", (512, 512))
        ImageDraw.Draw(mask).ellipse((64, 86, 444, 426), fill=255)
        mask = mask.resize((128, 128), Image.Resampling.LANCZOS)
        source = Image.new("RGB", mask.size, (253, 0, 117))
        source.paste((12, 8, 10), mask=mask)
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "sample.jpg"
            source.save(file, quality=91, subsampling=2)
            result = np.asarray(cutout(file)).astype(int)
        truth = np.asarray(mask)
        edge = (truth > 10) & (truth < 245)
        self.assertLess(np.abs(result[:, :, 3][edge] - truth[edge]).mean(), 12)
        self.assertLess(np.abs(result[:, :, 0][edge] - result[:, :, 1][edge]).mean(), 14)
        self.assertEqual(result[:10, :, 3].max(), 0)
        self.assertEqual(result[45:80, 40:85, 3].min(), 255)

    def test_thin_line_and_hole(self):
        """一像素黑线不被腐蚀，同底色孔洞由开关决定是否保留。"""
        source = Image.new("RGB", (80, 60), (253, 0, 117))
        draw = ImageDraw.Draw(source)
        draw.rectangle((10, 10, 40, 40), outline="black", width=5)
        draw.line((55, 10, 55, 45), fill="black")
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "sample.png"
            source.save(file)
            result = np.asarray(cutout(file))
            kept = np.asarray(cutout(file, exterior_only=True))
        self.assertEqual(result[20, 20, 3], 0)
        self.assertEqual(kept[20, 20, 3], 255)
        self.assertTrue(np.all(result[10:46, 55, 3] == 255))

    def test_white_glow(self):
        """白芯外宽于普通描边的渐变应是半透明白色，而不是实心粉边。"""
        y, x = np.indices((64, 64))
        alpha = np.clip((20 - np.hypot(x - 32, y - 32)) / 8, 0, 1)
        key = np.array([253, 0, 117])
        rgb = key + alpha[:, :, None] * (255 - key)
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "glow.jpg"
            Image.fromarray(rgb.round().astype(np.uint8)).save(file, quality=95)
            result = np.asarray(cutout(file))
        self.assertTrue(np.all(result[32, 48, :3] == 255))
        self.assertLess(abs(int(result[32, 48, 3]) - 128), 10)

    def test_compressed_hole(self):
        """仅三像素宽的压缩底色孔洞也能抠净，而相邻墨线仍不透明。"""
        im = Image.new("RGB", (72, 60), (253, 0, 117))
        draw = ImageDraw.Draw(im)
        draw.rectangle((8, 8, 60, 50), fill=(15, 10, 12))
        draw.rectangle((31, 26, 33, 38), fill=(253, 0, 117))
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "hole.jpg"
            im.save(file, quality=91, subsampling=2)
            a = np.array(cutout(file))[:, :, 3]
        self.assertEqual(a[32, 32], 0)
        self.assertGreater(a[32, 29], 235)

    def test_manual_background(self):
        """物体占满边框时，以内部样本校准指定底色，不把边框当作背景。"""
        im = Image.new("RGB", (64, 64), "navy")
        ImageDraw.Draw(im).rectangle((10, 10, 52, 52), fill="#FD0075")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frame.png"
            im.save(path)
            a = np.array(cutout(path, background="#FD0075"))[:, :, 3]
        self.assertEqual(a[30, 30], 0)
        self.assertEqual(a[0, 0], 255)

    def test_sprite_export(self):
        """独立小图保留半透明边缘；包围盒重叠时不能混入邻图。"""
        im = Image.new("RGBA", (30, 30))
        draw = ImageDraw.Draw(im)
        draw.line([(2, 2), (2, 20), (20, 20)], fill="red", width=2)
        draw.rectangle((9, 8, 14, 14), fill="blue")
        im.putpixel((15, 12), (0, 0, 255, 7))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "sprites"
            self.assertEqual(split_sprites(im, folder), 2)
            with Image.open(folder / "sprite_001.png") as first:
                self.assertEqual(first.getpixel((9, 9))[3], 0)
            with Image.open(folder / "sprite_002.png") as second:
                self.assertEqual(second.size, (7, 7))
                self.assertEqual(second.getpixel((6, 4))[3], 7)
