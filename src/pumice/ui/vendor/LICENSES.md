# 前端依赖许可清单

Pumice 解析可视化界面的前端依赖许可（ADR-014）。

## 交付物范围

随 wheel 分发的只有 `src/pumice/ui/dist/`（编译后的静态文件）与
`src/pumice/ui/vendor/`（pdf.js 回退路径）。**构建期依赖不进交付物**——
Vite / rolldown / Tailwind 只在开发机与 CI 编译阶段存在，编译完就只剩
静态文件，客户机零 Node。

因此本清单只登记**实际进产物的运行时依赖**。

## 运行时依赖（41 个）

| 包 | 版本 | 许可 |
| --- | --- | --- |
| @base-ui/react | 1.10.0 | MIT |
| @base-ui/utils | 0.6.0 | MIT |
| @floating-ui/utils | 0.2.13 | MIT |
| @radix-ui/react-compose-refs | 1.1.7 | MIT |
| @radix-ui/react-context | 1.3.2 | MIT |
| @radix-ui/react-dialog | 1.3.6 | MIT |
| @radix-ui/react-dismissable-layer | 1.2.5 | MIT |
| @radix-ui/react-focus-guards | 1.2.2 | MIT |
| @radix-ui/react-focus-scope | 1.3.5 | MIT |
| @radix-ui/react-id | 1.1.7 | MIT |
| @radix-ui/react-portal | 1.3.1 | MIT |
| @radix-ui/react-presence | 1.1.15 | MIT |
| @radix-ui/react-primitive | 2.2.4 | MIT |
| @radix-ui/react-slot | 1.5.4 | MIT |
| @radix-ui/react-use-callback-ref | 1.1.7 | MIT |
| @radix-ui/react-use-controllable-state | 1.3.4 | MIT |
| @radix-ui/react-use-effect-event | 0.0.7 | MIT |
| @radix-ui/react-use-layout-effect | 1.1.6 | MIT |
| @radix-ui/utils | 0.0.6 | MIT |
| @tanstack/query-core | 5.108.9 | MIT |
| @tanstack/react-query | 5.108.9 | MIT |
| clsx | 2.1.1 | MIT |
| cmdk | 1.1.1 | MIT |
| echarts | 6.1.0 | Apache-2.0 |
| framer-motion | 15.0.3 | MIT |
| get-nonce | 1.0.1 | MIT |
| lucide-react | 1.94.0 | ISC |
| motion-dom | 15.0.3 | MIT |
| motion-utils | 15.0.0 | MIT |
| pdfjs-dist | 6.5.438 | Apache-2.0 |
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| react-remove-scroll | 2.7.2 | MIT |
| react-remove-scroll-bar | 2.3.9 | MIT |
| react-style-singleton | 2.2.3 | MIT |
| scheduler | 0.28.0 | MIT |
| tailwind-merge | 3.7.3 | MIT |
| tslib | 2.3.0 | 0BSD |
| use-callback-ref | 1.3.3 | MIT |
| use-sidecar | 1.1.3 | MIT |
| zrender | 6.1.0 | BSD-3-Clause |

事实源：`frontend/runtime-licenses.json` 与 `config/license-whitelist.json`
的 `npm:` 前缀条目。两者由 `frontend/scripts/collect-runtime-licenses.py`
从构建产物的 sourcemap 推导——sourcemap 的 sources 列出产物里每一个模块的
原始路径，这是「产物实际包含哪些包」的权威事实。脚本不手工维护清单，
避免新增依赖或 tree-shaking 变化后登记漂移。

## 义务

- MIT / ISC / 0BSD：保留版权声明与许可文本。
- Apache-2.0：保留 `LICENSE` 与 `NOTICE`（如有），标注修改。
- BSD-3-Clause：保留版权声明与免责声明。

各包的原始许可文本保留在 `frontend/node_modules/<pkg>/LICENSE`（开发机内），
随源码仓库分发。

## 已排除的组件

以下库在调研中被评估后排除，理由见 `docs/research/12-visualization-and-architecture-benchmark.md`：

| 组件 | 排除理由 |
| --- | --- |
| GSAP | 自定义「免费商用」许可，非 OSI 开源，商用条款需法务确认 |
| React Bits / Animate UI / Canvas UI | MIT + Commons Clause，限制转售 |
| Aceternity UI | 无公开仓库，付费档非开源 |
| Marker.js 3 | Linkware，需保留外链 |
| @react-pdf-viewer | 仓库已归档且需商业许可 |
| react-pdf-highlighter | 2024-11 后停止更新 |
| EmbedPDF | 解包约 37 MB，阅读顺序层仍需自写插件 |
