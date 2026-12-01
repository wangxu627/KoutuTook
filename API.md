# KoutuTook HTTP API

除网页工作台外，KoutuTook 提供一套 JSON 接口，供脚本、后端服务和前端页面直接调用抠图与 sprite 拆分能力。图片只在内存中处理，不写入磁盘。

## 接口清单

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/v1/health` | 探活，返回版本、限制与端点清单 |
| `POST` | `/api/v1/cutout` | 抠除纯色背景，返回透明 PNG |
| `POST` | `/api/v1/sprites` | 把已透明的图片拆成独立 sprite |
| `POST` | `/api/v1/extract` | 一步完成抠图 + 拆分（推荐） |

原有的 `/api/cutout`、`/api/sprites` 二进制接口继续保留，见文末兼容说明。

## 通用约定

**请求**：`POST` 的 `Content-Type` 为 `application/json`，图片放在 `image` 字段中，值为 base64 字符串（可带 `data:image/...;base64,` 前缀）。

**响应**：所有 v1 接口返回统一信封。

```json
// 成功
{ "ok": true, "data": { ... } }

// 失败
{ "ok": false, "error": { "code": "INVALID_REQUEST", "message": "缺少 image 字段（base64 字符串）。" } }
```

**访问控制**：本机/局域网模式会校验来源；以 `KOUTUTOOK_ALLOWED_HOSTS=*` 部署的公网服务对来源不做限制，已开放 CORS（`Access-Control-Allow-Origin: *`），浏览器可直接调用。若公网链接带 `sharecode` 查询参数，调用 API 时须原样带上，例如 `/api/v1/extract?sharecode=ABC23XYZ89`。

**限制**：

| 项目 | 上限 |
| --- | --- |
| 解码后图片大小 | 25 MiB |
| 图片像素数 | 850 万 |
| 单张图切片数 | 500 |
| 图片格式 | PNG / JPEG / JFIF，单帧 |

base64 请求体上限约为 50 MiB。超出会返回 `413`。

## `GET /api/v1/health`

```json
{
  "ok": true,
  "data": {
    "version": "1.0.0",
    "limits": { "max_bytes": 26214400, "max_pixels": 8500000, "max_sprites": 500 },
    "endpoints": ["/api/v1/cutout", "/api/v1/sprites", "/api/v1/extract"]
  }
}
```

## `POST /api/v1/cutout`

把纯色底图片转为透明 PNG。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `image` | string | 是 | base64 图片 |
| `background` | string | 否 | 手动指定底色 `#RRGGBB`；默认自动从画布边缘估算 |
| `exterior_only` | boolean | 否 | 只抠除连到图框的底色，保留封闭区域；默认 `false` |

```bash
curl -sS -X POST "$BASE/api/v1/cutout" \
  -H 'Content-Type: application/json' \
  -d "{\"image\":\"$B64\"}"
```

响应 `data`：

```json
{
  "image": "iVBORw0KGgo...",
  "width": 72,
  "height": 48,
  "mime": "image/png"
}
```

`image` 即透明 PNG 的 base64，可直接保存，也可传给 `/api/v1/sprites`。

## `POST /api/v1/sprites`

把已透明的图片拆成独立 sprite。输入通常来自 `/api/v1/cutout` 的 `data.image`。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `image` | string | 是 | base64 透明 PNG |
| `format` | string | 否 | `json`（默认）或 `zip` |

`format=json` 响应 `data`：

```json
{
  "count": 2,
  "format": "json",
  "sprites": [
    { "index": 1, "width": 17, "height": 17, "image": "iVBORw0KGgo..." },
    { "index": 2, "width": 17, "height": 17, "image": "iVBORw0KGgo..." }
  ]
}
```

`format=zip` 响应 `data`：

```json
{
  "count": 2,
  "format": "zip",
  "filename": "sprites.zip",
  "archive": "UEsDBBQ..."
}
```

`archive` 是 ZIP 的 base64，包内为 `sprite_001.png`、`sprite_002.png` ……

## `POST /api/v1/extract`

一步完成抠图与拆分，是最常用的入口。字段为 `cutout` 与 `sprites` 的并集：`image`、`background`、`exterior_only`、`format`。

- 输入为不透明图时：先抠图，再拆分，`background` / `exterior_only` 生效。
- 输入本身已有透明度时：跳过抠图直接拆分，避免重复去底。

```bash
BASE="https://your-host"
CODE="your-sharecode"          # 无访问控制时留空
B64=$(base64 -w0 spritesheet.png)   # macOS: base64 -i spritesheet.png | tr -d '\n'

curl -sS -X POST "$BASE/api/v1/extract?sharecode=$CODE" \
  -H 'Content-Type: application/json' \
  -d "{\"image\":\"$B64\",\"format\":\"json\"}" | python3 -m json.tool
```

响应 `data` 与 `/api/v1/sprites` 相同。

## 调用示例

### Python

```python
import base64
import json
import urllib.request

BASE = "https://your-host"
SHARECODE = "your-sharecode"  # 无访问控制时设为 ""


def call(path, payload):
    url = f"{BASE}{path}"
    if SHARECODE:
        url += f"?sharecode={SHARECODE}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as reply:
        return json.load(reply)


image = base64.b64encode(open("spritesheet.png", "rb").read()).decode()
result = call("/api/v1/extract", {"image": image})
if not result["ok"]:
    raise RuntimeError(result["error"]["message"])

for sprite in result["data"]["sprites"]:
    name = f"sprite_{sprite['index']:03d}.png"
    with open(name, "wb") as stream:
        stream.write(base64.b64decode(sprite["image"]))
    print(name, sprite["width"], "x", sprite["height"])
```

### JavaScript / 浏览器

```js
const BASE = "https://your-host";
const SHARECODE = "your-sharecode"; // 无访问控制时设为 ""

function toBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function extract(file) {
  const query = SHARECODE ? `?sharecode=${SHARECODE}` : "";
  const response = await fetch(`${BASE}/api/v1/extract${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image: await toBase64(file), format: "json" }),
  });
  const result = await response.json();
  if (!result.ok) throw new Error(result.error.message);
  return result.data.sprites; // 每项含 index / width / height / image(base64 PNG)
}
```

## 错误码

| 错误码 | HTTP | 含义 |
| --- | --- | --- |
| `INVALID_REQUEST` | 400 | 请求体非 JSON、缺 `image`、字段类型错误、`format` 非法或 base64 无效 |
| `REQUEST_TOO_LARGE` | 413 | 请求体超过约 50 MiB |
| `IMAGE_TOO_LARGE` | 413 | 图片超过 25 MiB 或 850 万像素 |
| `INVALID_IMAGE` | 400 | 无法解码、非 PNG/JPEG、动图或损坏 |
| `INVALID_BACKGROUND` | 400 | `background` 不是 `#RRGGBB` |
| `ALREADY_TRANSPARENT` | 400 | 对已有透明度的图片调用 `/api/v1/cutout` |
| `NO_BACKGROUND` | 400 | 无法可靠估计底色，可尝试指定 `background` |
| `NO_SPRITES` | 400 | 未检测到可导出的 sprite |
| `TOO_MANY_SPRITES` | 400 | 切片超过 500 个，请先清理边缘噪点 |
| `PROCESSING_FAILED` | 400 | 其他图像运算失败 |
| `NOT_FOUND` | 404 | 未知的 API 端点 |
| `INTERNAL_ERROR` | 500 | 服务内部错误 |

错误响应示例：

```json
{
  "ok": false,
  "error": { "code": "NO_BACKGROUND", "message": "无法可靠估计底色：请确保过半图框是同一种背景色。" }
}
```

## 旧接口兼容

以下接口保持不变，适合直接上传/下载二进制的场景。

| 端点 | 请求体 | 查询参数 | 响应 |
| --- | --- | --- | --- |
| `POST /api/cutout` | 原始 PNG/JPEG 字节 | `exterior=1`、`background=#RRGGBB` | `image/png` |
| `POST /api/sprites` | 原始透明 PNG 字节 | `download=zip` | JSON 数组或 `application/zip` |

旧接口切片 JSON 的字段名是 `png`，v1 对应字段是 `image`；其余语义一致。
