"""本地网页开发服务器：复用 Python 抠图算法，不保存上传图片。"""

import argparse
import base64
import binascii
import ipaddress
import json
import os
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from PIL import Image, UnidentifiedImageError

from cutout import cutout, sprite_tiles

STATIC = Path(__file__).with_name("web")
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/api-docs": ("api.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_BYTES = 25 * 1024**2
MAX_PIXELS = 8_500_000
MAX_JSON_BYTES = MAX_BYTES * 2 + 64 * 1024  # base64 会膨胀约 1/3，另留字段余量
SPRITE_LIMIT = 500
PROCESSING = Lock()


class ApiProblem(Exception):
    """带稳定错误码的 API 异常，供 v1 接口统一返回。"""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def api_ok(data: dict) -> tuple[int, dict]:
    """构造成功信封。"""
    return 200, {"ok": True, "data": data}


def api_fail(problem: ApiProblem) -> tuple[int, dict]:
    """构造失败信封。"""
    return problem.status, {"ok": False,
                            "error": {"code": problem.code, "message": str(problem)}}


def read_json(handler: "Handler") -> dict:
    """读取并校验 JSON 请求体。"""
    try:
        size = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        raise ApiProblem("INVALID_REQUEST", "Content-Length 无效。")
    if not 0 < size <= MAX_JSON_BYTES:
        raise ApiProblem("REQUEST_TOO_LARGE", "请求体过大，请压缩图片后重试。", 413)
    body = handler.rfile.read(size)
    if len(body) != size:
        raise ApiProblem("INVALID_REQUEST", "请求体不完整。")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiProblem("INVALID_REQUEST", "请求体不是有效的 JSON。")
    if not isinstance(payload, dict):
        raise ApiProblem("INVALID_REQUEST", "请求体必须是 JSON 对象。")
    return payload


def decode_image(payload: dict) -> bytes:
    """从 image 字段解出图片字节，兼容 data URL 前缀。"""
    value = payload.get("image")
    if not isinstance(value, str) or not value.strip():
        raise ApiProblem("INVALID_REQUEST", "缺少 image 字段（base64 字符串）。")
    text = value.strip()
    if text.startswith("data:"):
        comma = text.find(",")
        if comma < 0:
            raise ApiProblem("INVALID_REQUEST", "data URL 格式不正确。")
        text = text[comma + 1:]
    try:
        raw = base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        raise ApiProblem("INVALID_REQUEST", "image 不是有效的 base64。")
    if not 0 < len(raw) <= MAX_BYTES:
        raise ApiProblem("IMAGE_TOO_LARGE", "图片解码后不能超过 25 MiB。", 413)
    return raw


def open_rgba(raw: bytes) -> Image.Image:
    """解码图片为 RGBA，并施加统一的大小与尺寸限制。"""
    try:
        with BytesIO(raw) as stream:
            with Image.open(stream, formats=["PNG", "JPEG"]) as source:
                if source.width * source.height > MAX_PIXELS:
                    raise ApiProblem("IMAGE_TOO_LARGE", "图片不能超过 850 万像素。", 413)
                if getattr(source, "is_animated", False):
                    raise ApiProblem("INVALID_IMAGE", "仅支持单帧 PNG 或 JPEG。")
                return source.convert("RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        raise ApiProblem("INVALID_IMAGE", "无法读取图片，仅支持 PNG 或 JPEG/JFIF。")


def cut_image(raw: bytes, payload: dict) -> Image.Image:
    """执行抠图，把底层错误映射为稳定错误码。"""
    background = payload.get("background")
    if background is not None:
        if (not isinstance(background, str) or len(background) != 7
                or not background.startswith("#")
                or any(c not in "0123456789abcdefABCDEF" for c in background[1:])):
            raise ApiProblem("INVALID_BACKGROUND", "background 必须是 #RRGGBB，例如 #FD0075。")
    try:
        return cutout(BytesIO(raw), bool(payload.get("exterior_only", False)),
                      background=background)
    except ValueError as exc:
        message = str(exc)
        if "已有透明度" in message:
            code = "ALREADY_TRANSPARENT"
        elif "底色" in message or "背景" in message:
            code = "NO_BACKGROUND"
        else:
            code = "PROCESSING_FAILED"
        raise ApiProblem(code, message)


def collect_tiles(rgba: Image.Image) -> list:
    """收集切片，超过上限立即报错。"""
    tiles = []
    try:
        for tile in sprite_tiles(rgba):
            if len(tiles) == SPRITE_LIMIT:
                raise ApiProblem("TOO_MANY_SPRITES",
                                 f"检测到超过 {SPRITE_LIMIT} 个切片，请先清理边缘噪点。")
            tiles.append(tile)
    except ValueError as exc:
        raise ApiProblem("NO_SPRITES", str(exc))
    return tiles


def tile_result(tiles: list, fmt: str) -> dict:
    """按 format 组装切片结果。"""
    if fmt == "zip":
        with BytesIO() as archive:
            with ZipFile(archive, "w") as zip_file:
                for i, tile in enumerate(tiles, 1):
                    zip_file.writestr(f"sprite_{i:03d}.png", png(tile))
            return {"count": len(tiles), "format": "zip", "filename": "sprites.zip",
                    "archive": base64.b64encode(archive.getvalue()).decode("ascii")}
    return {"count": len(tiles), "format": "json",
            "sprites": [{"index": i, "width": tile.width, "height": tile.height,
                         "image": base64.b64encode(png(tile)).decode("ascii")}
                        for i, tile in enumerate(tiles, 1)]}


def local_hosts() -> set[str]:
    """收集回环地址、主机名和本机 IPv4，用于校验请求 Host。"""
    hosts = {"127.0.0.1", "localhost"}
    name = socket.gethostname()
    hosts.add(name.lower())
    try:
        for info in socket.getaddrinfo(name, None, socket.AF_INET):
            hosts.add(info[4][0])
    except OSError:
        pass
    return hosts


def allowed_hosts() -> set[str]:
    """在默认本机地址之外，用环境变量追加允许的 Host；* 表示任意 Host。"""
    hosts = local_hosts()
    extra = os.environ.get("KOUTUTOOK_ALLOWED_HOSTS", "").strip().lower()
    if extra == "*":
        return {"*"}
    hosts.update(item.strip() for item in extra.split(",") if item.strip())
    return hosts


def png(image: Image.Image) -> bytes:
    """把图像编码成 PNG 字节，交由请求处理器返回。"""
    with BytesIO() as data:
        image.save(data, format="PNG")
        return data.getvalue()


class Handler(BaseHTTPRequestHandler):
    """仅提供固定静态资源和内存中的图片处理接口。"""

    def setup(self) -> None:
        """限制本地连接等待时间，避免不完整上传阻塞服务器。"""
        self.request.settimeout(15)
        super().setup()

    def reply(self, status: int, kind: str, data: bytes) -> None:
        """返回不可缓存的响应，并明确其编码格式。"""
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def reply_json(self, status: int, payload: dict) -> None:
        """返回 v1 API 的 JSON 信封，允许浏览器跨域调用。"""
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def source_allowed(self, port: int) -> bool:
        """校验请求来源；通配符模式由部署方放行，不做额外校验。"""
        allowed = getattr(self.server, "allowed_hosts", allowed_hosts())
        if "*" in allowed:
            return True
        addresses = {f"{host}:{port}" for host in allowed}
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        return (host in addresses and host.endswith(f":{port}")
                and (origin is None or origin.lower() == f"http://{host}"))

    def do_OPTIONS(self) -> None:
        """响应跨域预检，便于浏览器直接调用 v1 API。"""
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def do_GET(self) -> None:
        """提供网页、样式及脚本；/api/v1/health 用于探活。"""
        path = urlsplit(self.path).path
        if path == "/api/v1/health":
            self.reply_json(*api_ok({
                "version": "1.0.0",
                "limits": {"max_bytes": MAX_BYTES, "max_pixels": MAX_PIXELS,
                           "max_sprites": SPRITE_LIMIT},
                "endpoints": ["/api/v1/cutout", "/api/v1/sprites", "/api/v1/extract"],
            }))
            return
        entry = FILES.get(path)
        if entry is None:
            self.send_error(404)
            return
        name, kind = entry
        self.reply(200, kind, (STATIC / name).read_bytes())

    def do_POST(self) -> None:
        """验证来源后，分发 v1 JSON API 或原有二进制接口。"""
        request = urlsplit(self.path)
        if not self.source_allowed(self.server.server_port):
            self.send_error(403)
            return
        if request.path.startswith("/api/v1/"):
            self.handle_v1(request.path)
            return
        if request.path not in ("/api/cutout", "/api/sprites"):
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BYTES:
                raise ValueError("请选择不超过 25 MiB 的图片。")
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError("图片上传不完整。")
            query = parse_qs(request.query)
            # 限制同时执行的图像运算，静态资源仍可并行加载。
            with PROCESSING, BytesIO(data) as stream:
                with Image.open(stream, formats=["PNG", "JPEG"]) as source:
                    if source.width * source.height > MAX_PIXELS:
                        raise ValueError("图片不能超过 850 万像素。")
                    if getattr(source, "is_animated", False):
                        raise ValueError("仅支持单帧 PNG 或 JPEG。")
                    rgba = source.convert("RGBA")
                if request.path == "/api/cutout":
                    if rgba.getchannel("A").getextrema()[0] == 255:
                        rgba = cutout(stream, query.get("exterior") == ["1"],
                                      background=query.get("background", [None])[0])
                    response = (200, "image/png", png(rgba))
                else:
                    tiles = sprite_tiles(rgba)
                    if query.get("download") == ["zip"]:
                        with BytesIO() as archive:
                            with ZipFile(archive, "w") as zip_file:
                                for i, tile in enumerate(tiles, 1):
                                    zip_file.writestr(f"sprite_{i:03d}.png", png(tile))
                            response = (200, "application/zip", archive.getvalue())
                    else:
                        sprites = []
                        for tile in tiles:
                            if len(sprites) == 500:
                                raise ValueError("检测到超过 500 个切片，请先清理边缘噪点。")
                            sprites.append({"width": tile.width, "height": tile.height,
                                            "png": base64.b64encode(png(tile)).decode("ascii")})
                        response = (200, "application/json", json.dumps(sprites).encode("utf-8"))
        except (UnidentifiedImageError, Image.DecompressionBombError):
            response = (400, "text/plain; charset=utf-8", "无法读取图片，仅支持尺寸合规的 PNG 或 JPEG/JFIF。".encode())
        except (ValueError, OSError) as exc:
            response = (400, "text/plain; charset=utf-8", str(exc).encode())
        self.reply(*response)

    def handle_v1(self, path: str) -> None:
        """处理 v1 JSON API：抠图、切片或一步提取。"""
        if path not in ("/api/v1/cutout", "/api/v1/sprites", "/api/v1/extract"):
            self.reply_json(*api_fail(ApiProblem("NOT_FOUND", "未知的 API 端点。", 404)))
            return
        try:
            payload = read_json(self)
            fmt = payload.get("format", "json")
            if fmt not in ("json", "zip"):
                raise ApiProblem("INVALID_REQUEST", "format 只支持 json 或 zip。")
            raw = decode_image(payload)
            with PROCESSING:
                if path == "/api/v1/cutout":
                    result = cut_image(raw, payload)
                    response = api_ok({
                        "image": base64.b64encode(png(result)).decode("ascii"),
                        "width": result.width, "height": result.height,
                        "mime": "image/png",
                    })
                else:
                    rgba = open_rgba(raw)
                    if path == "/api/v1/extract" and rgba.getchannel("A").getextrema()[0] == 255:
                        rgba = cut_image(raw, payload)
                    response = api_ok(tile_result(collect_tiles(rgba), fmt))
        except ApiProblem as problem:
            response = api_fail(problem)
        except Exception:
            response = api_fail(ApiProblem("INTERNAL_ERROR", "处理失败，请稍后重试。", 500))
        self.reply_json(*response)


def main() -> None:
    """启动服务器，默认仅监听本机；--host 0.0.0.0 可开放局域网，Ctrl+C 停止。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，0.0.0.0 表示所有网卡")
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.allowed_hosts = allowed_hosts()
        print(f"KoutuTook: http://127.0.0.1:{server.server_port}", flush=True)
        for address in sorted(server.allowed_hosts):
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                continue
            if ip.is_private and not ip.is_loopback and not ip.is_link_local:
                print(f"KoutuTook: http://{address}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
