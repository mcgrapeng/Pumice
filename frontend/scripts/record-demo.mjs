/**
 * 界面实测留档的录制脚本。
 *
 * 之前留档不可信的根本原因：脚本是临时写的、没入库，没人能复现或验证。
 * 于是「反白在留档里看得见」只能靠人眼看截图——而人眼很容易把
 * 「整页压暗」误判成「反白生效」。
 *
 * 这个脚本做两件事：
 * 1. 录屏 + 截六帧；
 * 2. **自动判定反白是否真的可见**——把「有遮罩」与「移除遮罩 rect」
 *    两张截图做逐像素差分，差分就是遮罩的精确 footprint。
 *    洞内必须是 0（洞被完整保留），洞外必须 > 0（洞外被压暗）。
 *    判定不通过就直接退出非 0——留档进不了库。
 *
 * 用法（需要先起服务）：
 *   node scripts/record-demo.mjs --base http://127.0.0.1:8931 \
 *        --file <待解析的文件> --out docs/demo
 *
 * 流程与操作员一致：打开 `/ui/` → 选文件 → 等解析 → 录制。没有 API Key，
 * 没有手抄任务 ID——会话由服务端签发（ADR-015）。
 */

import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const require = createRequire(import.meta.url);

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i += 2) {
    out[argv[i].replace(/^--/, "")] = argv[i + 1];
  }
  return out;
}

const args = parseArgs(process.argv);
const BASE = args.base ?? "http://127.0.0.1:8931";
const FILE = args.file;
const OUT = args.out ?? "docs/demo";

if (!FILE) {
  console.error(
    "用法：node scripts/record-demo.mjs --base <url> --file <待解析的文件> [--out <dir>]",
  );
  process.exit(2);
}

/** playwright 不进前端依赖（交付环境离线且不需要浏览器），用全局的。 */
function loadPlaywright() {
  const candidates = ["playwright", "@playwright/test"];
  for (const name of candidates) {
    try {
      return require(name);
    } catch {
      /* 试下一个 */
    }
  }
  try {
    const root = execFileSync("npm", ["root", "-g"], { encoding: "utf8" }).trim();
    return require(join(root, "@playwright", "test"));
  } catch (err) {
    console.error("找不到 playwright：npm i -g @playwright/test");
    throw err;
  }
}

const { chromium } = loadPlaywright();
mkdirSync(OUT, { recursive: true });

/**
 * 判定反白是否可见。
 *
 * 思路：遮罩 rect 只做一件事——压暗 clipPath 之外的区域。所以
 * 「移除遮罩」与「有遮罩」两张图的逐像素差分，精确等于遮罩 footprint：
 *   - 洞内（选中的块）应当完全没有压暗 → 差分 ≈ 0
 *   - 洞外应当被压暗 → 差分 > 0
 *
 * 这比看截图可靠得多：不依赖人眼，也不依赖动画是否恰好停在某一帧
 * （脚本会先把动画冻住）。
 */
function judgeInvert(withMask, withoutMask, hole) {
  const width = withMask.width;
  const diff = new Float32Array(withMask.data.length);
  for (let i = 0; i < diff.length; i++) diff[i] = withoutMask.data[i] - withMask.data[i];

  const { x0, y0, x1, y1 } = hole;
  let inSum = 0;
  let inN = 0;
  let outSum = 0;
  let outN = 0;
  for (let y = 0; y < width * withMask.height; y++) {
    const px = y % width;
    const py = (y - px) / width;
    const v = diff[y];
    if (px >= x0 && px < x1 && py >= y0 && py < y1) {
      inSum += v;
      inN++;
    } else {
      outSum += v;
      outN++;
    }
  }
  const inAvg = inN ? inSum / inN : 0;
  const outAvg = outN ? outSum / outN : 0;
  return { inAvg, outAvg, ratio: outAvg > 0 ? inAvg / outAvg : 1 };
}

/** 从 PNG 解码成灰度数组。避免引入额外依赖（pngjs 不进项目）。 */
function decodeGray(buffer) {
  const { inflateSync } = require("node:zlib");
  let pos = 8;
  let width = 0;
  let height = 0;
  let bitDepth = 0;
  let colorType = 0;
  const idat = [];
  while (pos < buffer.length) {
    const len = buffer.readUInt32BE(pos);
    const type = buffer.toString("ascii", pos + 4, pos + 8);
    const chunk = buffer.subarray(pos + 8, pos + 8 + len);
    if (type === "IHDR") {
      width = chunk.readUInt32BE(0);
      height = chunk.readUInt32BE(4);
      bitDepth = chunk[8];
      colorType = chunk[9];
    } else if (type === "IDAT") {
      idat.push(chunk);
    } else if (type === "IEND") {
      break;
    }
    pos += 12 + len;
  }
  if (bitDepth !== 8) throw new Error(`只支持 8bit PNG，实际 ${bitDepth}`);
  const channels = { 0: 1, 2: 3, 4: 2, 6: 4 }[colorType];
  const raw = inflateSync(Buffer.concat(idat));
  const stride = width * channels;
  const out = new Float32Array(width * height);
  const prev = new Uint8Array(stride);
  let p = 0;
  for (let y = 0; y < height; y++) {
    const filter = raw[p++];
    const line = Buffer.from(raw.subarray(p, p + stride));
    p += stride;
    for (let i = 0; i < stride; i++) {
      const a = i >= channels ? line[i - channels] : 0;
      const b = prev[i];
      const c = i >= channels ? prev[i - channels] : 0;
      let add = 0;
      if (filter === 1) add = a;
      else if (filter === 2) add = b;
      else if (filter === 3) add = (a + b) >> 1;
      else if (filter === 4) {
        const pa = Math.abs(b - c);
        const pb = Math.abs(a - c);
        const pc = Math.abs(a + b - 2 * c);
        add = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      line[i] = (line[i] + add) & 0xff;
    }
    for (let x = 0; x < width; x++) {
      const base = x * channels;
      out[y * width + x] =
        channels >= 3
          ? 0.299 * line[base] + 0.587 * line[base + 1] + 0.114 * line[base + 2]
          : line[base];
    }
    prev.set(line);
  }
  return { width, height, data: out };
}

const browser = await chromium.launch();
const context = await browser.newContext({
  viewport: { width: 1600, height: 1000 },
  deviceScaleFactor: 1,
});
const page = await context.newPage();

const consoleErrors = [];
page.on("console", (m) => {
  if (m.type() === "error") consoleErrors.push(m.text());
});
page.on("pageerror", (e) => consoleErrors.push(`pageerror: ${e.message}`));

await page.goto(`${BASE}/ui/`);
// 上传 → 解析 → 铺开对照视图。与操作员的动作完全一致。
await page.setInputFiles('input[type=file]', FILE);
await page.waitForSelector("canvas", { timeout: 120000 });
await page.waitForTimeout(3500);

// 冻结动画：留档要可复现，动画会让逐像素差分带上噪声。
await page.addStyleTag({
  content: "*, *::before, *::after { animation: none !important; transition: none !important; }",
});
await page.evaluate(() => {
  document.querySelectorAll("svg").forEach((s) => {
    try {
      s.pauseAnimations();
    } catch {
      /* 忽略 */
    }
  });
});

const shots = [];
async function shot(name) {
  const path = join(OUT, `${name}.png`);
  await page.screenshot({ path });
  shots.push(path);
  return path;
}

// 1) 质量光谱
await shot("01-quality-spectrum");

// 2) 选中块 —— 核心：反白必须可见
await page.locator("body").click({ position: { x: 5, y: 5 } });
await page.keyboard.press("j");
await page.waitForTimeout(1500);

const hole = await page.evaluate(() => {
  const path = document.querySelector("clipPath path");
  if (!path) return null;
  const d = path.getAttribute("d");
  const parts = d.split("Z ").filter(Boolean);
  // 最后一条子路径就是洞（外框在前）。
  const nums = parts[parts.length - 1].match(/[\d.]+/g).map(Number);
  const canvas = document.querySelector(".page-wrap canvas");
  const r = canvas.getBoundingClientRect();
  return {
    canvasRect: { left: r.left, top: r.top, w: r.width, h: r.height },
    clipD: d,
    holeLeft: nums[0],
    holeTop: nums[1],
    holeRight: nums[2],
    holeBottom: nums[3],
    holeInViewport: r.top + nums[1] >= 0 && r.top + nums[3] <= window.innerHeight,
  };
});
if (!hole) throw new Error("选中后找不到 clipPath —— 反白根本没渲染");

await shot("02-block-selected-invert");

// 反白可见性判定：有遮罩 vs 移除遮罩
const withMask = decodeGray(require("node:fs").readFileSync(shots[1]));
await page.evaluate(() => document.querySelector("rect[clip-path]")?.remove());
await page.waitForTimeout(400);
const noMaskPath = join(OUT, ".tmp-no-mask.png");
await page.screenshot({ path: noMaskPath });
const withoutMask = decodeGray(require("node:fs").readFileSync(noMaskPath));
require("node:fs").rmSync(noMaskPath, { force: true });

// 截图是位图，页面坐标是 CSS 像素——换算系数必须准。
// 不能用「截图宽度 / 视口宽度」反推：那假设了截图横向铺满视口，
// 而页面可能有滚动条、缩放或 DPR 差异。反推出来的系数一旦偏 1px，
// 洞边缘就会混进遮罩区域，判定会假失败（实测就踩过这个坑）。
const dpr = await page.evaluate(() => window.devicePixelRatio);
const holeRect = {
  x0: Math.round((hole.canvasRect.left + hole.holeLeft) * dpr),
  y0: Math.round((hole.canvasRect.top + hole.holeTop) * dpr),
  x1: Math.round((hole.canvasRect.left + hole.holeRight) * dpr),
  y1: Math.round((hole.canvasRect.top + hole.holeBottom) * dpr),
};
const verdict = judgeInvert(withMask, withoutMask, holeRect);

console.log(`\n反白判定（逐像素差分 = 遮罩 footprint）`);
console.log(`  clipPath d = ${hole.clipD}`);
console.log(`  洞在视口内 = ${hole.holeInViewport}`);
console.log(`  洞内平均压暗量 = ${verdict.inAvg.toFixed(1)}（应为 0）`);
console.log(`  洞外平均压暗量 = ${verdict.outAvg.toFixed(1)}（应 > 0）`);
console.log(`  比值 = ${verdict.ratio.toFixed(3)}`);

// 3) 结构总览
await page.getByRole("tab", { name: "结构总览" }).click();
await page.waitForTimeout(900);
await shot("03-structure-overview");

// 4) 块列表
await page.getByRole("tab", { name: "块列表" }).click();
await page.waitForTimeout(900);
await shot("04-block-list");

// 5) 命令面板
await page.keyboard.press("Escape");
await page.locator("body").click({ position: { x: 5, y: 5 } });
await page.keyboard.press("Meta+k");
await page.waitForTimeout(900);
await shot("05-command-palette");
await page.keyboard.press("Escape");

// 6) 回到质量光谱
await page.getByRole("tab", { name: "质量光谱" }).click();
await page.waitForTimeout(900);
await shot("06-back-to-spectrum");

const report = {
  file: FILE,
  consoleErrors,
  invert: {
    clipD: hole.clipD,
    holeInViewport: hole.holeInViewport,
    insideDim: Number(verdict.inAvg.toFixed(2)),
    outsideDim: Number(verdict.outAvg.toFixed(2)),
    ratio: Number(verdict.ratio.toFixed(3)),
  },
};
writeFileSync(join(OUT, "record-report.json"), `${JSON.stringify(report, null, 2)}\n`);

await browser.close();

console.log(`\n控制台错误 ${consoleErrors.length} 条`);
if (consoleErrors.length) console.log(consoleErrors.join("\n"));

const ok =
  verdict.inAvg < 2 && verdict.outAvg > 10 && verdict.ratio < 0.15 && hole.holeInViewport && !consoleErrors.length;
console.log(ok ? "\n判定：反白可见，留档合格。" : "\n判定：不合格，留档不该入库。");
process.exit(ok ? 0 : 1);
