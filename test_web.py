"""验证网页接口接受内存上传，且切片列表与下载的 ZIP 内容一致。"""

import base64
import json
import unittest
from http.server import ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from urllib.request import urlopen
from zipfile import ZipFile

from PIL import Image, ImageDraw

from web import Handler


class WebTest(unittest.TestCase):
    """用临时回环服务器覆盖 JPEG 上传和透明 PNG 切片流程。"""

    def test_jpeg_to_zip(self) -> None:
        """校验去底结果、切片数和 ZIP 中的原始 PNG 字节。"""
        source = Image.new("RGB", (72, 48), "#FD0075")
        draw = ImageDraw.Draw(source)
        draw.rectangle((8, 8, 24, 24), fill="black")
        draw.ellipse((41, 12, 57, 28), fill="black")
        jpeg = BytesIO()
        source.save(jpeg, format="JPEG", quality=100, subsampling=2)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever)
            worker.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(f"{base}/api/cutout", jpeg.getvalue(), timeout=5) as reply:
                    self.assertEqual(reply.headers.get_content_type(), "image/png")
                    cutout = reply.read()
                with Image.open(BytesIO(cutout)) as image:
                    self.assertEqual(image.getpixel((0, 0))[3], 0)
                    self.assertEqual(image.getpixel((16, 16))[3], 255)
                with urlopen(f"{base}/api/sprites", cutout, timeout=5) as reply:
                    tiles = json.load(reply)
                self.assertEqual(len(tiles), 2)
                with urlopen(f"{base}/api/sprites?download=zip", cutout, timeout=5) as reply:
                    with ZipFile(BytesIO(reply.read())) as archive:
                        self.assertEqual(archive.namelist(), ["sprite_001.png", "sprite_002.png"])
                        self.assertEqual(archive.read("sprite_002.png"), base64.b64decode(tiles[1]["png"]))
            finally:
                server.shutdown()
                worker.join()
