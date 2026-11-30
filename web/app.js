// 本地素材工作台：协调上传、非破坏性透明度调整、预览及导出。
const byId = id => document.getElementById(id);
const preview = byId("preview");
const viewport = byId("viewport");
const fileInput = byId("file");
const cleanup = byId("cleanup");
const tabs = [...document.querySelectorAll("[data-view]")];
let file, original, baseline, result, sheet;
let sprites = [];
let view = "result";
let busy = false;

// 加载 Blob 并保留其临时 URL，失败时立即释放。
async function loadImage(blob) {
  const url = URL.createObjectURL(blob);
  const image = new Image();
  image.src = url;
  try {
    await image.decode();
    return { blob, url, image };
  } catch (error) {
    URL.revokeObjectURL(url);
    throw new Error("浏览器无法读取该图片。", { cause: error });
  }
}

// 创建真正透明的 PNG，并将浏览器编码失败传给统一状态栏。
function canvasPNG(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error("生成 PNG 失败。")), "image/png");
  });
}

// 同源接口接收原始图像字节；将处理错误显示给用户。
async function post(path, blob) {
  const response = await fetch(path, { method: "POST", body: blob });
  if (!response.ok) {
    const type = response.headers.get("content-type") || "";
    throw new Error(type.startsWith("text/plain") ? await response.text() : `请求失败 (${response.status})`);
  }
  return response;
}

// 统一更新按钮状态，避免异步处理期间出现不同来源的图集和切片。
function refresh() {
  const images = { original, result, sheet };
  const shown = images[view];
  for (const tab of tabs) {
    tab.disabled = !images[tab.dataset.view];
    tab.setAttribute("aria-pressed", String(tab.dataset.view === view));
  }
  byId("empty").hidden = Boolean(shown);
  preview.hidden = !shown;
  if (shown) preview.src = shown.url;
  else preview.removeAttribute("src");
  byId("filename").textContent = file?.name || "尚未导入图片";
  byId("dimensions").textContent = shown ? `${shown.image.naturalWidth} × ${shown.image.naturalHeight} px` : "—";
  byId("process").disabled = busy || !file;
  for (const id of ["cleanup", "download", "split"]) byId(id).disabled = busy || !result;
  for (const id of ["pack", "zip"]) byId(id).disabled = busy || !sprites.length;
  byId("sheet-download").disabled = busy || !sheet;
  fileInput.disabled = byId("choose").disabled = busy;
  byId("gallery").hidden = !sprites.length;
  resizePreview();
}

// 保留像素比例；100% 和 200% 可在容器内滚动检查。
function resizePreview() {
  const shown = { original, result, sheet }[view];
  if (!shown) return;
  const { naturalWidth: w, naturalHeight: h } = shown.image;
  const zoom = byId("zoom").value;
  const scale = zoom === "fit" ? Math.min((viewport.clientWidth - 20) / w, (viewport.clientHeight - 20) / h, 1) : Number(zoom);
  preview.style.width = `${Math.max(1, w * scale)}px`;
  preview.style.height = `${Math.max(1, h * scale)}px`;
}

// 上游图片变化时废弃派生切片及打包图集。
function clearSprites() {
  for (const sprite of sprites) URL.revokeObjectURL(sprite.url);
  sprites = [];
  byId("tiles").replaceChildren();
  clearSheet();
}

// 释放旧图集预览，必要时退回抠图结果。
function clearSheet() {
  if (sheet) URL.revokeObjectURL(sheet.url);
  sheet = undefined;
  if (view === "sheet") view = "result";
}

// 更新处理状态；失败时保留仍然可用的图片和下载项。
async function run(message, operation) {
  if (busy) return;
  const status = byId("status");
  busy = true;
  status.classList.remove("error");
  status.textContent = message;
  refresh();
  try {
    status.textContent = await operation();
  } catch (error) {
    status.textContent = error.message;
    status.classList.add("error");
  } finally {
    busy = false;
    refresh();
  }
}

// 导入后显示原图；由用户确认设置再运行抠图。
function importFile(next) {
  if (!next) return;
  return run("正在读取图片…", async () => {
    if (!/\.(png|jpe?g|jfif)$/i.test(next.name)) throw new Error("请选择 PNG、JPEG 或 JFIF。");
    if (next.size > 25 * 1024 ** 2) throw new Error("图片不能超过 25 MiB。");
    const loaded = await loadImage(next);
    if (loaded.image.naturalWidth * loaded.image.naturalHeight > 8_500_000) {
      URL.revokeObjectURL(loaded.url);
      throw new Error("图片不能超过 850 万像素。");
    }
    for (const url of new Set([original?.url, baseline?.url, result?.url].filter(Boolean))) URL.revokeObjectURL(url);
    file = next;
    original = loaded;
    baseline = result = undefined;
    view = "original";
    cleanup.value = "0";
    byId("alpha-value").value = "0%";
    clearSprites();
    return "已导入 · 点击「应用抠图」生成透明预览";
  });
}

// 对抠图基准做可逆的低透明度清理，不重复修改已调整过的像素。
async function refine() {
  const cutoff = Math.floor(Number(cleanup.value) * 255 / 100);
  let edited = baseline;
  if (cutoff) {
    const canvas = document.createElement("canvas");
    canvas.width = baseline.image.naturalWidth;
    canvas.height = baseline.image.naturalHeight;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(baseline.image, 0, 0);
    const rgba = ctx.getImageData(0, 0, canvas.width, canvas.height);
    for (let i = 3; i < rgba.data.length; i += 4) {
      if (rgba.data[i] <= cutoff) rgba.data[i] = 0;
    }
    ctx.putImageData(rgba, 0, 0);
    edited = await loadImage(await canvasPNG(canvas));
  }
  if (result !== baseline) URL.revokeObjectURL(result.url);
  result = edited;
  clearSprites();
  view = "result";
  return `已更新边缘 · 清理阈值 ${cleanup.value}%`;
}

// 为单张 PNG 签发浏览器下载，文件名不受服务端路径影响。
function download(href, name) {
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
}

// 按当前源图名派生输出名称。
const nameFor = suffix => file.name.replace(/\.[^.]+$/, "") + suffix;

// 渲染切片缩略图，链接保留每张切片的原始像素。
function renderSprites(items) {
  const cards = document.createDocumentFragment();
  for (const [i, sprite] of items.entries()) {
    const name = `sprite_${String(i + 1).padStart(3, "0")}`;
    const a = document.createElement("a");
    a.className = "tile checker";
    a.href = sprite.url;
    a.download = `${name}.png`;
    const img = document.createElement("img");
    img.src = sprite.url;
    img.alt = name;
    img.loading = "lazy";
    const info = document.createElement("span");
    info.textContent = `${String(i + 1).padStart(3, "0")} · ${sprite.width}×${sprite.height}`;
    a.append(img, info);
    cards.append(a);
  }
  byId("tiles").replaceChildren(cards);
  byId("count").textContent = `${items.length} 张`;
}

// 用各行、各列最大尺寸排版，不缩放、不旋转，空白保持透明。
async function packSprites() {
  const requestedCols = Number(byId("columns").value);
  const cols = Math.min(requestedCols, sprites.length);
  const gap = Number(byId("spacing").value);
  if (!byId("columns").value || !byId("spacing").value
      || !Number.isInteger(requestedCols) || requestedCols < 1 || requestedCols > 24
      || !Number.isInteger(gap) || gap < 0 || gap > 64) {
    throw new Error("列数须为 1–24，间距须为 0–64 px（整数）。");
  }
  const widths = Array(cols).fill(0);
  const heights = Array(Math.ceil(sprites.length / cols)).fill(0);
  sprites.forEach((s, i) => {
    widths[i % cols] = Math.max(widths[i % cols], s.width);
    const row = Math.floor(i / cols);
    heights[row] = Math.max(heights[row], s.height);
  });
  // 计算每列、每行的像素起点，首尾保留与间距相同的留白。
  const positions = sizes => sizes.reduce((offsets, size) => [...offsets, offsets.at(-1) + size + gap], [gap]);
  const x = positions(widths);
  const y = positions(heights);
  if (x.at(-1) > 8192 || y.at(-1) > 8192 || x.at(-1) * y.at(-1) > 16_000_000) {
    throw new Error("打包图集过大，请调整列数、间距或缩小原图。");
  }
  const canvas = document.createElement("canvas");
  canvas.width = x.at(-1);
  canvas.height = y.at(-1);
  const ctx = canvas.getContext("2d");
  for (const [i, sprite] of sprites.entries()) {
    const image = new Image();
    image.src = sprite.url;
    await image.decode();
    ctx.drawImage(image, x[i % cols], y[Math.floor(i / cols)]);
  }
  const packed = await loadImage(await canvasPNG(canvas));
  clearSheet();
  sheet = packed;
  view = "sheet";
  return `已打包 ${sprites.length} 张切片 · ${canvas.width} × ${canvas.height} px`;
}

fileInput.addEventListener("change", () => {
  importFile(fileInput.files[0]);
  fileInput.value = "";
});
byId("choose").onclick = () => fileInput.click();
const drop = byId("drop");
drop.addEventListener("dragover", event => {
  event.preventDefault();
  drop.classList.add("dragging");
});
drop.addEventListener("dragleave", event => {
  if (!drop.contains(event.relatedTarget)) drop.classList.remove("dragging");
});
drop.addEventListener("drop", event => {
  event.preventDefault();
  drop.classList.remove("dragging");
  importFile(event.dataTransfer.files[0]);
});
for (const tab of tabs) tab.onclick = () => {
  view = tab.dataset.view;
  refresh();
};
byId("backdrop").onchange = event => { viewport.className = `viewport ${event.target.value}`; };
byId("zoom").onchange = resizePreview;
new ResizeObserver(resizePreview).observe(viewport);
byId("manual").onchange = event => { byId("color-row").hidden = !event.target.checked; };
byId("color").oninput = event => { byId("hex").textContent = event.target.value.toUpperCase(); };

// 服务端抠图并将新结果设为微调基准。
byId("process").onclick = () => run("正在去除背景…", async () => {
  const params = new URLSearchParams();
  if (byId("manual").checked) params.set("background", byId("color").value);
  if (byId("exterior").checked) params.set("exterior", "1");
  const next = await loadImage(await (await post(`/api/cutout?${params}`, file)).blob());
  for (const url of new Set([baseline?.url, result?.url].filter(Boolean))) URL.revokeObjectURL(url);
  baseline = result = next;
  cleanup.value = "0";
  byId("alpha-value").value = "0%";
  clearSprites();
  view = "result";
  return "抠图完成 · 可换底色检查、微调或自动切片";
});
cleanup.oninput = () => { byId("alpha-value").value = `${cleanup.value}%`; };
cleanup.onchange = () => run("正在更新边缘…", refine);
byId("split").onclick = () => run("正在识别独立切片…", async () => {
  const items = await (await post("/api/sprites", result.blob)).json();
  clearSprites();
  sprites = items.map(({ width, height, png }) => {
    const bytes = Uint8Array.from(atob(png), char => char.charCodeAt(0));
    return { width, height, url: URL.createObjectURL(new Blob([bytes], { type: "image/png" })) };
  });
  renderSprites(sprites);
  return `已生成 ${sprites.length} 张切片 · 在下方预览或下载`;
});
byId("pack").onclick = () => run("正在排版图集…", packSprites);
byId("download").onclick = () => download(result.url, nameFor("_cutout.png"));
byId("sheet-download").onclick = () => download(sheet.url, nameFor("_sheet.png"));
byId("zip").onclick = () => run("正在生成切片 ZIP…", async () => {
  const blob = await (await post("/api/sprites?download=zip", result.blob)).blob();
  const url = URL.createObjectURL(blob);
  download(url, nameFor("_sprites.zip"));
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  return `已导出 ${sprites.length} 张切片的 ZIP`;
});
