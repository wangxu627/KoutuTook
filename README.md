# KoutuTook

用于纯色背景游戏 UI 图集的本地抠图和 sprite 自动拆分工具。支持 PNG、JPEG/JFIF；会自动从画布边缘估算背景色，处理 JPEG 描边串色，并导出透明 PNG。

## 环境

- Python 3.10 或更新版本
- Windows PowerShell 示例：

```powershell
python -m pip install -r requirements.txt
```

## 使用

### 网页工作台

```powershell
python web.py
```

打开 [http://127.0.0.1:18080](http://127.0.0.1:18080)。选择或拖入一张图片，点击「应用抠图」，可换预览背景和缩放检查细节，也可调整低透明度清理阈值。已有透明度的 PNG 会直接进入后续流程，不再去底。

点击「自动切片」后，可以下载单张 PNG 或全部切片 ZIP，也可以设置列数和间距，生成并下载新的透明图集。打包不会缩放或旋转切片。调整抠图结果后需重新切片。每次导入一张 PNG/JPEG/JFIF，最大 25 MiB / 850 万像素。图片仅在本机内存中处理。

服务器默认仅监听本机；如遇端口占用，运行 `python web.py --port 18081` 并打开对应地址。Windows 的 Hyper-V/WSL 会动态保留端口段，若启动报 `WinError 10013`，换一个端口即可。

### 局域网访问

```powershell
python web.py --host 0.0.0.0
```

启动后终端会打印本机 IPv4 地址，局域网内其他设备用 `http://<本机IP>:18080` 打开。若无法访问，需放行 Windows 防火墙的 18080 TCP 入站端口（本机已添加仅内网网段可访问规则 `KoutuTook Web (TCP 18080)`）。图片仍只在本机内存中处理，不会保存到服务器。

### Docker

```powershell
docker build -t koututook .
docker run --rm -p 18080:18080 koututook
```

容器以非 root 用户运行，监听 `0.0.0.0:18080`；镜像内通过 `KOUTUTOOK_ALLOWED_HOSTS=*` 放行宿主机地址访问。GitHub Actions 会在推送到 `main`、PR 或手动触发时构建镜像并做启动冒烟测试（见 `.github/workflows/docker-build.yml`）。

### 命令行

抠除背景并生成与输入同目录的 `<文件名>_cutout.png`：

```powershell
python cutout.py ".\spritesheet.jfif"
```

同时把图集拆成单独 sprite，输出到一个新目录：

```powershell
python cutout.py ".\spritesheet.jfif" --sprites ".\spritesheet_sprites"
```

输出目录必须尚不存在，避免覆盖已有切片。小型装饰会与包围盒重叠的主体一起保留；透明边缘不会按固定网格裁切。

可选参数：

- `-o`, `--output`：指定透明 PNG 输出路径。
- `--background "#FD0075"`：手动指定背景色；默认自动估算。适用于物体占据画布边缘、边缘颜色不能代表背景的图片。
- `--exterior-only`：只抠除连到图像外边缘的底色，保留封闭区域。一般不需要启用。

示例：

```powershell
python cutout.py ".\spritesheet.png" --background "#FD0075" --sprites ".\sprites"
```

建议生成时使用平涂、无纹理且与前景有区别的纯色底，避免 JPEG 中间转码，并为计划单独切出的图标留出间距。输入和输出都保存在本机。

### HTTP API

除网页外，还提供 JSON 接口供脚本、后端服务和前端页面调用：`/api/v1/cutout` 抠图、`/api/v1/sprites` 切片、`/api/v1/extract` 一步完成两者。统一返回 `{ "ok": ... }` 信封与稳定错误码，支持 base64 图片输入输出、data URL 和 ZIP 打包，并已开放 CORS。详见 [API.md](API.md)。

## 测试

```powershell
python -m unittest -v test_cutout test_web test_api
```
