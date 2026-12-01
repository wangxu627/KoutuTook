"""本地网页开发服务器：复用 Python 抠图算法，不保存上传图片。"""

import argparse
import base64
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
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_BYTES = 25 * 1024**2
MAX_PIXELS = 8_500_000
PROCESSING = Lock()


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

    def do_GET(self) -> None:
        """提供网页、样式及脚本；不暴露工作区文件。"""
        entry = FILES.get(urlsplit(self.path).path)
        if entry is None:
            self.send_error(404)
            return
        name, kind = entry
        self.reply(200, kind, (STATIC / name).read_bytes())

    def do_POST(self) -> None:
        """验证来源和图像大小，再返回抠图 PNG、切片列表或 ZIP。"""
        request = urlsplit(self.path)
        if request.path not in ("/api/cutout", "/api/sprites"):
            self.send_error(404)
            return
        allowed = getattr(self.server, "allowed_hosts", allowed_hosts())
        addresses = {f"{host}:{self.server.server_port}" for host in allowed}
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        host_ok = "*" in allowed or host in addresses
        if (not host_ok or not host.endswith(f":{self.server.server_port}")
                or (origin is not None and origin.lower() != f"http://{host}")):
            self.send_error(403)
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
