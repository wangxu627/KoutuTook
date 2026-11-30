"""从单色底、深描边 UI 图恢复透明 PNG；仅在底色附近重建边缘。"""

import argparse
from pathlib import Path
from typing import BinaryIO, Iterator

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage as ndi


def cutout(path: Path | BinaryIO, exterior_only: bool = False, *, background: str | None = None) -> Image.Image:
    """以边框主色或指定的 #RRGGBB 为底输出 RGBA；可保留孔洞。未找到底色时报错。"""
    with Image.open(path) as src:
        jpeg = src.format == "JPEG" and src.mode == "RGB"
        img = ImageOps.exif_transpose(src)
        if img.convert("RGBA").getchannel("A").getextrema()[0] != 255:
            raise ValueError("输入已有透明度，请使用未抠图的原图。")
        rgb = np.asarray(img.convert("RGB"))
        if not jpeg:
            ycc = np.asarray(img.convert("YCbCr")).astype(np.int16)
    if jpeg:
        # 单独解码原生亮度以避免 RGB 裁剪；另保留标准 RGB 解码用于未改动的内部。
        with Image.open(path) as src:
            src.draft("YCbCr", src.size)
            ycc = np.asarray(ImageOps.exif_transpose(src)).astype(np.int16)

    # 中位数抗少量贴边物体干扰；用靠近主色的边框样本估计压缩和底色波动。
    border = np.concatenate((ycc[0], ycc[-1], ycc[:, 0], ycc[:, -1]))
    key = np.median(border, axis=0)
    samples = border
    if background is not None:
        if len(background) != 7 or not background.startswith("#") or any(
            c not in "0123456789abcdefABCDEF" for c in background[1:]
        ):
            raise ValueError("指定底色请使用 #RRGGBB，例如 #FD0075。")
        key = np.array(Image.new("RGB", (1, 1), background).convert("YCbCr"))[0, 0].astype(float)
        samples = ycc.reshape(-1, 3)
    near = samples[np.max(abs(samples - key), axis=1) <= 20]
    if not len(near) or (background is None and len(near) < len(border) * 0.55):
        raise ValueError("无法可靠估计底色：请确保过半图框是同一种背景色。")
    tol = np.maximum(2 if jpeg else 0, np.percentile(abs(near - key), 99, axis=0) + (3 if jpeg else 0))
    bg = np.all(abs(ycc - key) <= tol, axis=2)
    if jpeg and not exterior_only:
        # 窄孔的色度被两侧黑线稀释，亮度却接近纯底。只接纳小而贴近深描边的同色相区域。
        axis = key[1:] - 128
        length = np.linalg.norm(axis)
        if length > 45:
            cb, cr = ycc[:, :, 1] - 128, ycc[:, :, 2] - 128
            along = (cb * axis[0] + cr * axis[1]) / length
            across = (cb * axis[1] - cr * axis[0]) / length
            candidate = (abs(ycc[:, :, 0] - key[0]) <= 12) & (along > length * 0.60) & (abs(across) < 12)
            labels, n = ndi.label(candidate)
            area = np.bincount(labels.ravel(), minlength=n + 1)
            ink = ndi.minimum_filter(ycc[:, :, 0], size=9) < key[0] - 38
            supported = np.bincount(labels[ink], minlength=n + 1)
            accept = (area <= 320) & (supported >= 0.8 * area)
            # 开口字缝会连到大片背景；只有两侧都有墨线才补样，避免削薄外轮廓。
            dark = ycc[:, :, 0] < key[0] - 38
            padded = np.pad(dark, 6)
            h, w = dark.shape
            enclosed = np.zeros_like(dark)
            for step in (2, 4, 6):
                for dy, dx in ((0, step), (step, 0), (step, step), (step, -step)):
                    enclosed |= (padded[6+dy:6+dy+h, 6+dx:6+dx+w]
                                 & padded[6-dy:6-dy+h, 6-dx:6-dx+w])
            adjacent = candidate & enclosed
            accept[0] = False
            bg |= accept[labels] | adjacent
    keyed = bg
    if exterior_only:
        seeds = bg.copy()
        seeds[1:-1, 1:-1] = False
        bg = ndi.binary_propagation(seeds, mask=bg)
    if not bg.any():
        raise ValueError("未找到背景样本。")

    out = np.empty((*bg.shape, 4), dtype=np.uint8)
    out[:, :, :3] = rgb
    out[:, :, 3] = 255
    out[bg] = 0
    if bg.all():
        return Image.fromarray(out)

    # 只处理距可靠背景约一个色度采样足迹的像素；其余前景保持原色。
    dist, bi = ndi.distance_transform_edt(~bg, return_indices=True)
    band = (~keyed) & (dist <= (4.5 if jpeg else 2.5))
    edge = np.where(band)
    b = ycc[tuple(bi[:, band])].astype(np.float32)
    obs = ycc[edge].astype(np.float32)
    clean = ~keyed & ~band
    if clean.any():
        fd, fi = ndi.distance_transform_edt(~clean, return_indices=True)
        f = ycc[tuple(fi[:, band])].astype(np.float32)
        local = fd[edge] <= 6
        del fd, fi
    else:
        f = np.zeros_like(obs)
        local = np.zeros(len(obs), dtype=bool)

    # 细黑线/白闪光可能没有不透明内核，或最近内核恰在另一侧；用中性端点兜底。
    dy = obs[:, 0] - b[:, 0]
    wrong = (dy * (f[:, 0] - b[:, 0]) < 0) & (abs(dy) > 12)
    fallback = ~local | wrong
    f[fallback, 0] = np.where(dy[fallback] < 0, 0, 255)
    f[fallback, 1:] = 128

    # 在亮度反差足够时从 Y 求覆盖率；等亮彩边改用完整颜色向量投影。
    v = f - b
    a = np.sum((obs - b) * v, axis=1) / np.maximum(1, np.sum(v * v, axis=1))
    use_y = abs(v[:, 0]) >= 36
    a[use_y] = dy[use_y] / v[use_y, 0]
    a = np.clip(a, 0, 1)
    if jpeg:
        # 仅压掉背景一侧约两个亮度级的振铃，不对整个蒙版做腐蚀或模糊。
        a[use_y & (abs(dy) <= 2)] = 0

    # 混合区用前景参考色去除串色；保留比参考色更暗/亮的实心描边细节。
    f[:, 0] += np.where(a >= 0.999, obs[:, 0] - f[:, 0], 0)
    y, cb, cr = f[:, 0], f[:, 1] - 128, f[:, 2] - 128
    color = np.stack((y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr,
                      y + 1.772 * cb), axis=1)
    pixels = np.column_stack((color, a * 255)).round().clip(0, 255).astype(np.uint8)
    pixels[pixels[:, 3] == 0] = 0
    out[edge] = pixels
    # 无黑边的白色星光可能有比 JPEG 采样足迹更宽的光晕。仅在贴底且靠近白芯、
    # 颜色沿「底色→白色」变化的连通区域，用白色端点重算覆盖率。
    white = np.min(rgb, axis=2) >= 244
    if white.any() and key[0] < 205:
        halo = (~keyed) & (dist <= 20) & ndi.maximum_filter(white, size=17)
        spot = np.where(halo)
        back = ycc[tuple(bi[:, halo])].astype(np.float32)
        seen = ycc[spot].astype(np.float32)
        alpha = (seen[:, 0] - back[:, 0]) / np.maximum(1, 255 - back[:, 0])
        predicted = back[:, 1:] + alpha[:, None] * (128 - back[:, 1:])
        valid = (alpha > 0) & (np.max(abs(predicted - seen[:, 1:]), axis=1) < (38 if jpeg else 4))
        halo[spot] = valid
        connected = ndi.binary_propagation(ndi.binary_dilation(bg) & halo, mask=halo)
        near_white = ndi.binary_propagation(connected & white, mask=connected)
        out[near_white, :3] = 255
        out[near_white, 3] = np.rint(255 * alpha[near_white[spot]]).clip(0, 255).astype(np.uint8)
    return Image.fromarray(out)


def sprite_tiles(image: Image.Image) -> Iterator[Image.Image]:
    """按可见像素连通性产出裁紧的 RGBA 图；没有可见内容时报错。"""
    data = np.asarray(image)
    alpha = data[:, :, 3]
    labels, count = ndi.label(alpha > 0, structure=np.ones((3, 3)))
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    boxes = ndi.find_objects(labels)
    groups: dict[int, list[int]] = {}
    for i in sorted(range(1, count + 1), key=lambda k: -sizes[k]):
        ys, xs = boxes[i - 1]
        # 舍弃游离的极淡压缩噪点，但保留不透明的单像素小图。
        if sizes[i] <= 3 and alpha[ys, xs][labels[ys, xs] == i].max() < 32:
            continue
        parent = i
        for j in groups:
            jy, jx = boxes[j - 1]
            x0, x1 = max(xs.start, jx.start), min(xs.stop, jx.stop)
            y0, y1 = max(ys.start, jy.start), min(ys.stop, jy.stop)
            if x0 < x1 and y0 < y1:
                # 描边间仅有细缝的交错字块仍是一个标题；只分组，不填补透明缝隙。
                patch = labels[max(0, y0-4):y1+4, max(0, x0-4):x1+4]
                if sizes[i] < sizes[j] * 0.02 or np.any(
                    ndi.binary_dilation(patch == j, iterations=4) & (patch == i)
                ):
                    parent = j
                    break
        groups.setdefault(parent, []).append(i)
    if not groups:
        raise ValueError("没有检测到可导出的 sprite。")
    for key in sorted(groups, key=lambda k: (boxes[k-1][0].start, boxes[k-1][1].start)):
        members = groups[key]
        pieces = [boxes[k - 1] for k in members]
        region = tuple(slice(min(p[d].start for p in pieces), max(p[d].stop for p in pieces)) for d in (0, 1))
        tile = data[region].copy()
        tile[~np.isin(labels[region], members)] = 0
        yield Image.fromarray(tile)


def split_sprites(image: Image.Image, directory: Path) -> int:
    """将独立 RGBA 图写入新目录并返回数量，不覆盖已有文件。"""
    tiles = sprite_tiles(image)
    first = next(tiles)
    directory.mkdir()
    first.save(directory / "sprite_001.png")
    count = 1
    for count, tile in enumerate(tiles, 2):
        tile.save(directory / f"sprite_{count:03d}.png")
    return count


def main() -> None:
    """处理指定文件；默认在旁边新建 PNG，参数错误或目标已存在时停止。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="单色底的 JPEG/JFIF 或 PNG")
    parser.add_argument("-o", "--output", type=Path, help="透明 PNG 路径")
    parser.add_argument("--exterior-only", action="store_true", help="只抠除连到图框的底色")
    parser.add_argument("--background", help="指定 #RRGGBB；默认自动估计")
    parser.add_argument("--sprites", type=Path, help="同时将独立 sprite 输出到指定的新目录")
    args = parser.parse_args()
    dest = args.output or args.input.with_name(args.input.stem + "_cutout.png")
    if dest.suffix.lower() != ".png":
        parser.error("输出文件必须使用 .png 后缀。")
    try:
        if args.sprites and args.sprites.exists():
            raise ValueError(f"切图目录已存在：{args.sprites}")
        result = cutout(args.input, args.exterior_only, background=args.background)
        with dest.open("xb") as stream:
            result.save(stream, format="PNG")
        if args.sprites:
            print(f"{split_sprites(result, args.sprites)} sprites: {args.sprites}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"抠图失败：{exc}\n")
    print(dest)


if __name__ == "__main__":
    main()
