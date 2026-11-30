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

打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。选择或拖入一张图片，点击「应用抠图」，可换预览背景和缩放检查细节，也可调整低透明度清理阈值。已有透明度的 PNG 会直接进入后续流程，不再去底。

点击「自动切片」后，可以下载单张 PNG 或全部切片 ZIP，也可以设置列数和间距，生成并下载新的透明图集。打包不会缩放或旋转切片。调整抠图结果后需重新切片。每次导入一张 PNG/JPEG/JFIF，最大 25 MiB / 850 万像素。图片仅在本机内存中处理。

开发服务器仅监听本机；如遇端口占用，运行 `python web.py --port 8766` 并打开对应地址。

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

## 测试

```powershell
python -m unittest -v test_cutout test_web
```
