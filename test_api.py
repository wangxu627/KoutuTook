"""验证 v1 JSON API 的正常流程、错误码与兼容性。"""

import base64
import json
import unittest
from http.server import ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from PIL import Image, ImageDraw

from web import Handler


class ApiTest(unittest.TestCase):
    """用临时回环服务器覆盖抠图、切片与一步提取接口。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.worker = Thread(target=cls.server.serve_forever)
        cls.worker.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.worker.join()

    def post(self, path: str, payload: dict) -> tuple[int, dict]:
        """提交 JSON 请求，返回状态码与解析后的信封。"""
        request = Request(f"{self.base}{path}", data=json.dumps(payload).encode("utf-8"),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=10) as reply:
                return reply.status, json.load(reply)
        except HTTPError as error:
            return error.code, json.load(error)

    @staticmethod
    def sample() -> str:
        """生成一张双黑块粉色底 JPEG，返回 base64。"""
        source = Image.new("RGB", (72, 48), "#FD0075")
        draw = ImageDraw.Draw(source)
        draw.rectangle((8, 8, 24, 24), fill="black")
        draw.ellipse((41, 12, 57, 28), fill="black")
        buffer = BytesIO()
        source.save(buffer, format="JPEG", quality=100, subsampling=2)
        return base64.b64encode(buffer.getvalue()).decode("ascii")

    def test_health(self) -> None:
        """探活接口返回版本、限制和端点清单。"""
        with urlopen(f"{self.base}/api/v1/health", timeout=5) as reply:
            body = json.load(reply)
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["version"], "1.0.0")
        self.assertIn("/api/v1/extract", body["data"]["endpoints"])

    def test_cutout(self) -> None:
        """抠图接口返回透明 PNG 与尺寸信息。"""
        status, body = self.post("/api/v1/cutout", {"image": self.sample()})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        data = body["data"]
        self.assertEqual((data["width"], data["height"]), (72, 48))
        self.assertEqual(data["mime"], "image/png")
        with Image.open(BytesIO(base64.b64decode(data["image"]))) as image:
            self.assertEqual(image.getpixel((0, 0))[3], 0)
            self.assertEqual(image.getpixel((16, 16))[3], 255)

    def test_extract_json(self) -> None:
        """一步提取返回带序号的切片 PNG。"""
        status, body = self.post("/api/v1/extract", {"image": self.sample()})
        self.assertEqual(status, 200)
        data = body["data"]
        self.assertEqual(data["count"], 2)
        self.assertEqual([s["index"] for s in data["sprites"]], [1, 2])
        for sprite in data["sprites"]:
            with Image.open(BytesIO(base64.b64decode(sprite["image"]))) as image:
                self.assertEqual(image.mode, "RGBA")

    def test_extract_zip(self) -> None:
        """ZIP 模式返回可解压的切片归档。"""
        status, body = self.post("/api/v1/extract",
                                 {"image": self.sample(), "format": "zip"})
        self.assertEqual(status, 200)
        data = body["data"]
        self.assertEqual(data["format"], "zip")
        with ZipFile(BytesIO(base64.b64decode(data["archive"]))) as archive:
            self.assertEqual(archive.namelist(), ["sprite_001.png", "sprite_002.png"])

    def test_sprites_from_transparent_png(self) -> None:
        """切片接口接受已透明的 PNG，且能复用抠图结果。"""
        _, cut = self.post("/api/v1/cutout", {"image": self.sample()})
        status, body = self.post("/api/v1/sprites", {"image": cut["data"]["image"]})
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["count"], 2)

    def test_data_url(self) -> None:
        """image 字段兼容 data URL 前缀。"""
        value = "data:image/jpeg;base64," + self.sample()
        status, body = self.post("/api/v1/cutout", {"image": value})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_errors(self) -> None:
        """非法请求返回稳定的错误码。"""
        cases = [
            ({}, "INVALID_REQUEST"),
            ({"image": "not-base64!!"}, "INVALID_REQUEST"),
            ({"image": self.sample(), "background": "red"}, "INVALID_BACKGROUND"),
            ({"image": self.sample(), "format": "xml"}, "INVALID_REQUEST"),
            ({"image": base64.b64encode(b"not an image").decode()}, "INVALID_IMAGE"),
        ]
        for payload, code in cases:
            with self.subTest(code=code):
                status, body = self.post("/api/v1/extract", payload)
                self.assertGreaterEqual(status, 400)
                self.assertFalse(body["ok"])
                self.assertEqual(body["error"]["code"], code)

    def test_unknown_endpoint(self) -> None:
        """未知 v1 端点返回 404 与 NOT_FOUND。"""
        status, body = self.post("/api/v1/unknown", {"image": self.sample()})
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
