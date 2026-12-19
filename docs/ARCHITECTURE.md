# Arknights TTS Reader 2.0 — 项目架构与现状总览

> **文档定位**：本文档是本仓库的**活体架构单一事实来源（Living Single Source of Truth）**，用于帮助任意新接手的开发者或 AI Agent 在 5 分钟内摸清项目当前架构、核心链路、设计决策、运行与打包方式以及已知风险。  
> **最后更新**：2026-12-19  
> **当前版本基线**：`v2.0.0`（已完成 Phase 4.1 剧情剧场视听增强、前后端工作流解耦与多语音包按章绑定）  
> **配套详规**：
> - 协作红线与文档维护纪律：[AGENTS.md](../AGENTS.md)
> - 数据模型与接口契约：[DATA_SCHEMA_AND_API_CONTRACTS.md](./DATA_SCHEMA_AND_API_CONTRACTS.md)
> - 前端视觉与交互规范：[UI_ARCHITECTURE_AND_DESIGN_SPEC.md](./UI_ARCHITECTURE_AND_DESIGN_SPEC.md)
>
> **强制维护约定**：任何涉及目录/模块增删、数据库迁移、API/WS/Bridge 契约变更、核心链路调整或打包方式改动的提交，**必须同步更新本文档**并在文末「架构变更记录」中追加一行。一次性阶段改造计划完成后应将结论沉淀进本文档并删除临时计划文档。

---

## 1. 项目定位与核心链路

`Arknights TTS Reader 2.0` 是面向《明日方舟》玩家与剧情创作者的 Windows 桌面应用，核心工作流如下：

```text
PRTS 剧目获取 / 自定义文本导入（剧目书架 · 专注下载与预览）
    │
    ▼  已下载章节同步至配音台
剧目配音台（统一语音生成入口 + 干员音色库）
    ├──▶ 单音色合成：Windows 自带 / Edge-TTS / Qwen3 0.6B / Qwen3 1.7B
    └──▶ 多角色沉浸克隆：角色音色库配音（逐人绑定 + 单句试听）
              │
              ▼  生成 SHA-256 去重语音包（按章节与 line_uid 绑定，同章可叠加多种类型）
       内置 AVG 剧情剧场（Story Theater · 仅展示有语音包章节）
         · PRTS / Torappu 离线演出素材（背景 / 立绘 / CG / BGM / SFX）
         · 进章自由切换多种语音包 + 三轨混音（人声 + BGM 自动闪避 + SFX）
         · LOG 瞬时回溯 / 自动推进 / 2× 快进 / 分支选项 / F11 全屏
              │
              ▼
       存储与资源管理（语音包分类管理 + 5 大类资源明细 + 导出/补跑/清理）
```

> **历史演进说明**：项目早期曾探索过跨进程截屏 OCR 监听、窗口钩子与游戏内悬浮 Mini-HUD 路线，该路线已在 Phase 4 彻底废弃并删除（含 `rapidocr` / `winrt` 等重型依赖与管理员 UAC 提权），当前 100% 聚焦**内置 AVG 剧情剧场**。

---

## 2. 顶层四层架构与依赖边界

```mermaid
flowchart TB
    subgraph Shell["desktop_shell/ (PySide6 原生薄壳)"]
        MainWin["QMainWindow + QWebEngineView"]
        Tray["系统托盘 / F11 全屏 / 深浅色标题栏"]
        Bridge["NativeBridge (QWebChannel: window.arkNative)"]
    end

    subgraph FE["frontend/ (React 18 + TS + Vite + Tailwind)"]
        AppShell["StudioShell + WorkspaceModuleRegistry"]
        Modules["5 大工作区 + 系统设置"]
        Theater["StoryTheaterModule + TheaterAudioMixer"]
        State["Zustand (useAppStore) + apiClient + wsEventBus"]
    end

    subgraph BE["backend/ (FastAPI + SQLite WAL)"]
        API["REST /api/v1/* (60 路由) + WS /ws/events"]
        Services["领域服务层 (Crawler / Compiler / Resolver / Cast / Theater / Storage)"]
        Tasks["TaskRunner (异步后台队列 + 断点续传)"]
        Engines["TTS Engine Registry (Edge / SAPI / Qwen3)"]
        Compute["ComputeManager (Sidecar 生命周期与显存管控)"]
        DB["SQLite WAL + CAS + theater_assets"]
    end

    subgraph SC["sidecar/ (独立 GPU 进程)"]
        Qwen["qwen_tts_server.py (HTTP IPC, CUDA / ROCm / Apple MPS / CPU)"]
    end

    MainWin --> FE
    Bridge <--> State
    State <--> API
    API --> Services
    API --> Tasks
    Services --> Engines
    Tasks --> Engines
    Engines --> Compute
    Compute <--> Qwen
    Services --> DB
```

### 严格依赖红线

1. **`backend/`**：纯 Python，**严禁**导入 `PySide6`、`torch`、`qwen_tts`，确保可在无显示器/无 GPU 环境下独立运行 `pytest`。
2. **`sidecar/`**：**唯一**允许导入 `torch` 与 `qwen_tts` 的进程，通过本地 HTTP IPC 受 `ComputeManager` 管控，支持随时终止进程以 100% 归还显存。
3. **`desktop_shell/`**：极简原生宿主，仅负责窗口容器、托盘、`F11` 全屏、标题栏主题同步与原生文件对话框；**严禁**写入业务逻辑或 Qt 表单页面。
4. **`frontend/`**：开发态在普通浏览器打开时必须对 `window.arkNative` 优雅降级（通过 `nativeBridge.probeHttpShell()` 探测后端原生桥接接口）。

---

## 3. 目录结构与模块清单

```text
arknights-tts-reader2.0/
├── main.py                         # 桌面端入口（含 --windowed stdio 重定向与 --check 体检）
├── dev_server.py                   # 开发态独立后端启动器（默认 127.0.0.1:18765，开启 ARK_DEV_NO_AUTH）
├── run_windows.bat                 # Windows 双击快捷启动脚本
├── pyproject.toml                  # Python 项目元数据与 pytest 配置（asyncio_mode = "auto"）
├── requirements.txt                # 运行时核心依赖（7 项，无 OCR/torch）
├── requirements-build.txt          # PyInstaller 打包依赖
├── ArknightsTTSReader2.spec        # PyInstaller 打包规格（免 UAC asInvoker）
├── AGENTS.md                       # Agent 协作与执行宪章
├── README.md                       # 项目入口说明与快速启动
├── assets/                         # 应用图标（app_icon.ico / app_icon.png）
├── scripts/
│   └── build_windows.ps1           # 前端构建 + PyInstaller 打包 + Junction 联接脚本
├── docs/
│   ├── ARCHITECTURE.md             # 本文档（架构与现状单一事实来源）
│   ├── DATA_SCHEMA_AND_API_CONTRACTS.md  # SQLite DDL、REST/WS/Bridge/Sidecar 契约
│   ├── UI_ARCHITECTURE_AND_DESIGN_SPEC.md # 视觉系统与交互规范
│   ├── CHANGE_PROGRESS.md          # 待确认改动的暂存记忆表
│   └── BACKLOG.md                  # 未来改造与想法清单
├── backend/
│   ├── app.py                      # FastAPI 应用工厂、AppContainer 装配、鉴权中间件、60 路由与静态托管
│   ├── config.py                   # 便携路径解析（project_root / bundle_root）与 DEFAULT_SETTINGS
│   ├── ws_hub.py                   # 线程安全 WebSocket 广播中心（EventHub）
│   ├── db/
│   │   ├── connection.py           # SQLite WAL 连接管理、迁移执行与上下文事务
│   │   └── migrations/
│   │       ├── 001_init.sql        # 15 张核心表初始化
│   │       └── 002_theater_and_decisions.sql # 增加 raw_wikitext 与 is_decision_point
│   ├── engines/
│   │   ├── base.py                 # TTSEngineProvider 抽象基类与能力声明（EngineCapabilitySchema）
│   │   ├── registry.py             # 引擎注册表
│   │   ├── edge_provider.py        # edge-tts（在线微软神经语音）
│   │   ├── sapi_provider.py        # windows-sapi（本地 Windows SAPI5）
│   │   └── qwen_provider.py        # qwen3-tts-0.6b / qwen3-tts-1.7b（转发至 Sidecar）
│   └── services/
│       ├── avg_compiler.py         # PRTS AVG 剧本编译器（SceneSnapshot + line_uid 绑定）
│       ├── cas_asset_store.py      # SHA-256 内容寻址音频池（去重、引用计数）
│       ├── cast_service.py         # 配音工程管理、角色绑定、单句试听与入队准备
│       ├── compute_manager.py      # 硬件显卡探测（DXGI/macOS MPS）、CUDA/ROCm/MPS/CPU 切换、Sidecar 启停与显存监控
│       ├── custom_text_importer.py # 自定义文本导入解析
│       ├── prts_asset_resolver.py  # PRTS + Torappu 索引解析、表情差分映射、媒体代理与离线缓存
│       ├── prts_operator_sync.py   # PRTS 干员列表与语音记录同步解析
│       ├── prts_story_crawler.py   # PRTS 剧目目录与章节 Wikitext 爬取解析
│       ├── speaker_resolver.py     # 说话人消歧与别名归一化
│       ├── storage_service.py      # 磁盘统计、语音包导出/删除/重跑、缓存安全清理
│       ├── task_runner.py          # 异步后台任务队列（4 类任务、暂停/恢复/取消、自动关机）
│       └── theater_service.py      # 剧场目录、时间轴编译、智能语音匹配与预加载协调
├── sidecar/
│   └── qwen_tts_server.py          # 独立 HTTP 服务，运行 Qwen3-TTS（0.6B / 1.7B）
├── desktop_shell/
│   ├── shell_app.py                # 嵌入式 uvicorn 线程 + PySide6 主窗口 + 托盘 + 全屏
│   └── bridge.py                   # QWebChannel NativeBridge（window.arkNative）
├── frontend/
│   └── src/
│       ├── main.tsx                # 入口、模块注册（6 项）与启动引导
│       ├── styles.css              # Tailwind 与 CSS Variables 主题 Token
│       ├── core/
│       │   ├── apiClient.ts        # REST 请求封装与媒体/资产 URL 拼接
│       │   ├── audioEngine.ts      # 全局单句试听音频引擎（WebAudio/HTML5）
│       │   ├── moduleRegistry.ts   # WorkspaceModuleRegistry 插件化导航注册表
│       │   ├── nativeBridge.ts     # window.arkNative 封装与浏览器降级探测
│       │   └── wsEventBus.ts       # WebSocket 重连与事件分发
│       ├── design-system/
│       │   ├── Primitives.tsx      # 基础 UI 原语
│       │   └── EngineSchemaForm.tsx # 声明式 TTS 引擎参数动态表单
│       ├── shell/
│       │   ├── StudioShell.tsx     # 主壳层布局（侧栏自适应看板 + 顶栏 + 工作区）
│       │   ├── CommandPalette.tsx  # Ctrl+K 命令面板
│       │   └── GlobalTaskDrawer.tsx # 常驻全局任务与 GPU 算力抽屉
│       ├── stores/
│       │   └── useAppStore.ts      # Zustand 全局状态
│       ├── types/
│       │   └── api.ts              # 与后端对齐的 TypeScript 类型定义
│       └── modules/
│           ├── story-hub/StoryHubModule.tsx          # 剧目书架（纯下载与预览）
│           ├── cast-studio/
│           │   ├── CastStudioModule.tsx              # 剧目配音台（Level 2 多角色工作台）
│           │   └── CastStudioLauncher.tsx            # 剧目配音台入口（已下载章节 5 类型统一生成）
│           ├── voice-bank/VoiceBankModule.tsx        # 干员音色库
│           ├── story-theater/
│           │   ├── StoryTheaterModule.tsx            # 内置 AVG 剧情剧场主模块
│           │   ├── TheaterChapterPicker.tsx          # 前置章节选择页（主从分栏）
│           │   ├── TheaterStageLayers.tsx            # 舞台演出图层（交叉淡化/立绘动画/遮罩/幕布）
│           │   └── theaterAudioMixer.ts              # 三轨混音器（人声/BGM/SFX）
│           ├── storage/StorageModule.tsx             # 存储与语音包
│           └── settings/SettingsModule.tsx           # 系统设置
└── tests/
    ├── test_core_pipeline.py                         # 核心流水线与端到端 API/CAS 测试
    └── backend/
        ├── test_avg_compiler.py                      # AVG 编译器、剧场 API 与离线缓存防误删测试
        └── test_prts_asset_resolver.py               # CSV/JSON 索引、表情差分与媒体代理 SSRF 测试
```

> **大型外部/运行时目录（不纳入版本控制）**：`data/`（运行数据）、`models/`（Qwen3 权重）、`runtime_cuda/`、`runtime_rocm/`、`runtime_mps/`、`.venv/`、`build/`、`dist/`。

---

## 4. 启动方式与运行态路径解析

| 启动方式 | 命令 | 说明 |
| :--- | :--- | :--- |
| **桌面端正常启动** | `.\.venv\Scripts\python.exe main.py`（或双击 `run_windows.bat`） | 后台起内嵌 FastAPI（绑定 `127.0.0.1` 随机端口 + 随机 `X-Session-Token`），PySide6 加载前端 |
| **运行时体检** | `.\.venv\Scripts\python.exe main.py --check` | 内存 DB 装配容器，检测硬件 GPU 后端（CUDA/ROCm/MPS/CPU）与 Qwen3 模型权重 |
| **前后端分离开发** | `.\.venv\Scripts\python.exe dev_server.py` + `frontend` Vite | 后端固定 `127.0.0.1:18765`，默认 `ARK_DEV_NO_AUTH=1`，浏览器直接联调 |
| **便携 EXE** | `dist\ArknightsTTSReader2\ArknightsTTSReader2.exe` | PyInstaller 6 `--onedir --windowed`，stdout/stderr 重定向至 `data/logs/app.log` |

**双根目录策略（`backend/config.py`）**：
- `project_root()`：可写数据根目录。可通过环境变量 `ARK_DATA_ROOT_BASE` 覆盖；打包态指向 EXE 所在目录，开发态指向仓库根目录。`data/`、`models/`、`runtime_*` 均位于此。
- `bundle_root()`：只读打包资源目录。打包态指向 `sys._MEIPASS`（`_internal/`），开发态指向仓库根目录。`frontend/dist`、`backend/db/migrations`、`assets`、`sidecar` 均位于此。

**安全约束**：
- FastAPI 与 Sidecar 均仅监听 `127.0.0.1`。
- 非开发模式下，所有受保护 API 校验 `X-Session-Token`（WebSocket 支持 `token` 查询参数），环境变量 `ARK_SESSION_TOKEN` 可覆写。
- 媒体代理 `/api/v1/theater/media/{media_id}` 强制 SSRF 域名白名单，且仅代理 `PrtsAssetResolver` 解析出的上游资源。

---

## 5. 核心领域链路与关键设计决策

### 5.1 存储布局与离线持久化

```text
data/
├── db/app.sqlite3              # SQLite (WAL) 元数据数据库（15 表 + 2 迁移）
├── cas/                        # SHA-256 内容寻址音频池（TTS 合成结果与参考音）
├── theater_assets/media/       # 永久演出媒体池（{sha1[:2]}/{sha1}.{ext}，跨章节复用）
├── cache/
│   ├── avg_index/              # PRTS & Torappu 5 个索引文件（Local-First，7 天 TTL 后台静默刷新）
│   ├── prts_http/              # PRTS 剧目页面 HTTP 缓存
│   └── audition/               # 单句试听临时音频
├── custom_ui/                  # 用户自定义侧边栏看板图片
├── exports/                    # 语音包导出目录
└── logs/app.log                # 打包态无控制台日志
```

- **防误删保护**：`StorageService.gc_cache()` 仅清理 `audition` 临时文件与无引用孤立 CAS 音频，**绝不删除** `theater_assets`、`avg_index`、`prts_http`。如需清理剧场素材，需通过独立的 `DELETE /api/v1/storage/theater-assets`（前端带二次确认）。
- **HTTP 强缓存**：`GET /api/v1/theater/media/{media_id}` 与 `GET /api/v1/assets/{sha256}` 统一附带 `Cache-Control: public, max-age=31536000, immutable`。

### 5.2 PRTS + Torappu 资产解析（`prts_asset_resolver.py`）

- **双模解析**：`Widget:Data_Char` 与 `Widget:Data_Image` 实际返回 `key,url` CSV 纯文本，`Widget:Data_Audio` 返回 JSON；统一由 `parse_widget_kv_map` 解析。
- **官方增强索引**：接入 `https://torappu.prts.wiki/assets/avg/character.json`（`character_hub.json`，提供精确表情数组与 `1280×720` `pos`/`size` 坐标）与 `metadata.json`（`avg_metadata.json`，合并 `storyVariables` 音频映射）。
- **请求头与编码红线**：PRTS WAF 会拦截裸浏览器 UA，必须固定 `User-Agent: ArknightsTTSReader/2.0`；URL 路径编码保留 `$`、`@` 等字符（如 `Avg_avgnew_112_siege_1-1$1.png`）；音频键中的 `#` 替换为 `__`。
- **Local-First**：本地已有非空索引时 0ms 直接加载；超 TTL 时仅启动后台守护线程静默刷新，不阻塞断网打开。

### 5.3 AVG 剧本编译与语音绑定（`avg_compiler.py`）

- **逐行头部剥离**：剥离 `[HEADER(...)]` 及同行尾随标题文本，避免在 `[Background]`/`[PlayMusic]` 之前生成黑屏无声 `Step 0`。
- **旧语音包 `line_uid` 兼容**：`_match_line_uid` 支持向前 8 行滑动窗口匹配，旧数据库/语音包无需重合成即可精准对齐。
- **`[Blocker]` 颜色归一化与淡入淡出**：若 `r/g/b` 中存在 `> 0` 且 `max <= 1.0`，按 Unity 浮点标准 `round(v * 255)` 归一化；否则按 `0..255` 钳制；支持 `afrom` 起点透明度；`alpha <= 0.01` 清除遮罩并在当前步附带一次性 `blocker_fadeout` 提示。
- **立绘焦点、布局与位移动画**：未传 `focus` 时双人同屏均亮；`focus=1/2` 单侧高亮；`focus=-1/"none"` 均暗。每个槽位写入 `layout: {x, y, w, h}` 供前端精确还原。支持 `[charslot]` 的 `posfrom`/`posto`/`afrom`/`ato`/`duration`/`action`（`shake`/`jump`）并保留静态偏移 `offset_x/offset_y` 与 `alpha`；无 `name` 的位移指令不会误删已有立绘；`ato=0` 时在当前步保留淡出滑出动画并于下一步清理。
- **属性解析与镜头/滤镜/幕布**：`_ATTR_KV_RE` 排除右括号 `)` 以正确解析末尾无引号参数；支持 `[BackgroundTween]` 与 `[ImageTween]` 从当前/起点到终点的完整插值，并分配递增 `tween.id` 避免跨句重复重启长镜头；支持 `[CameraEffect]`（灰阶/模糊）与 `[curtain]`（四向电影幕布）。

### 5.4 剧情剧场 UI 与三轨混音（`story-theater/`）

- **前置章节选择页（`TheaterChapterPicker.tsx`）**：切换至剧场或仅携带剧目/语音包跳转时默认停留在选章页，不自动加载时间轴或播放音频（且禁用舞台快捷键）。默认仅展示已有已完成语音包的剧目与章节（`GET /api/v1/theater/catalog?voiced_only=true`），每个章节下方标注 `🎙️ N 种语音包`，支持刷新、分类筛选、搜索与整卷离线缓存。进入章节后可在顶栏严格按当前章节的 `available_packs` 自由切换多种语音包（同章切换保留当前进度），`上一节 / 下一节` 自动跳过无语音包章节；演出页顶部栏与全屏 HUD 提供「返回选章」，返回时停止语音/音效、淡出 BGM、退出全屏并刷新目录状态。
- **`1280×720` 虚拟画布与演出图层（`TheaterStageLayers.tsx`）**：左/中/右槽位水平锚点 `SLOT_ANCHOR_X = { left: 440, center: 640, right: 840 }`，结合 `layout` 计算百分比绝对定位；焦点切换仅改变 `brightness`（`1.0` vs `0.52`）与 `z-index`，**不叠加 `scale` 缩放**。`CrossfadeBackdrop`、`CharacterStandeeLayer`、`BlockerOverlay`、`CurtainOverlay` 实现背景/CG 双层交叉淡化、立绘平滑淡入淡出与位移动画（同角色换差分不闪烁）、遮罩渐变与幕布动画。
- **吐字、震屏与滤镜**：默认开启打字机吐字（`theater_typewriter = true`，可自适应 TTS 时长并在剧场混音弹层内开关；点击/空格先补全当前句再推进，自动播放等待吐字与语音均完成）；`[CameraShake]` 基于 Web Animations API 参数化执行，不重置 `key` 卸载舞台；`[CameraEffect]` 渲染灰阶/模糊滤镜层。
- **层级顺序**：Layer 0 背景 → Layer 1 立绘 → Layer 2 CG → Layer 3 Blocker 遮罩（`z-15`）→ Layer 4 双栏底部对话框与分支选项（`z-20`，左灰右白同行基线对齐）。
- **布局与底栏**：已移除全局底部 `AudioPlayerBar`（`audioEngine.ts` 仅用于音色库/配音台/存储管理的单句试听，切页自动停止）；非全屏时剧场控制栏紧贴 `16:9` 舞台下方；`F11` 进入沉浸全屏，鼠标静止后自动淡出悬浮控件。左侧栏在主导航与「系统设置」之间提供 `flex-1 min-h-0` 自适应看板区，支持多张图片与动态 GIF 居中/裁切适配及点击切换。
- **三轨混音（`TheaterAudioMixer`）**：默认 `theater_bgm_volume = 0.80`、`theater_sfx_volume = 0.75`，人声期间 BGM Ducking 系数 `0.78`。通过 `bgmPhase`（`idle | intro | loop`）在 `syncBgm` 时检测意外暂停并自动自愈恢复，避免首次加载竞争失败后整章静音。

### 5.5 TTS 引擎与 GPU Sidecar

- **已注册引擎**：`edge-tts`（默认）、`windows-sapi`、`qwen3-tts-0.6b`、`qwen3-tts-1.7b`。
- **Sidecar IPC（`sidecar/qwen_tts_server.py`）**：`GET /health`、`POST /synthesize`、`POST /unload`、`POST /shutdown`。
- **显存管控与跨平台加速框架**：`ComputeManager` 自动探测本机加速硬件（Windows 通过 DXGI `CreateDXGIFactory1` 枚举在位显卡：NVIDIA 独显→`cuda`、AMD 独显→`rocm`、仅集显/无独显→`cpu`；macOS Apple Silicon M 系列芯片→`mps`，Intel Mac→`cpu`），并支持通过系统设置 `default_gpu_backend`（`auto` / `cuda` / `rocm` / `mps` / `cpu`）手动覆盖。按生效后端拉起对应 `runtime_*/python`（`mps` 启用 `PYTORCH_ENABLE_MPS_FALLBACK=1` 与 `float16` 推理），支持手动释放显存与 `vram_idle_unload_minutes`（默认 10 分钟）空闲自动卸载。

### 5.6 异步任务队列（`task_runner.py`）

支持 4 类后台任务：`story_download`（下载剧本后**自动预缓存**该章演出媒体）、`pack_synthesis`、`voice_bank_prefetch`、`theater_preload`（整卷离线素材补齐）。支持队列级与单任务级控制（暂停/恢复/取消）及完成后自动关机倒计时。

### 5.7 实时事件与原生桥接

- **WebSocket 事件（`/ws/events`）**：`task.updated`、`queue.state_changed`、`compute.status_updated`、`playback.sync`、`system.shutdown_countdown`。
- **Native Bridge（`window.arkNative`）**：
  - Slots：`getBootstrapInfo()`、`setWindowTheme(theme)`、`toggleFullscreen()`、`setFullscreen(enabled)`、`pickLocalFile(kind, multi)`
  - Signal：`fullscreenChanged(bool)`

---

## 6. 测试与打包规范

### 6.1 自动化验证

```powershell
# 后端单元测试（当前 10 个用例）
.\.venv\Scripts\python.exe -m pytest tests/ -v

# 前端严格类型检查与生产构建
node "C:\Users\admin\AppData\Local\Programs\nodejs\node_modules\npm\bin\npm-cli.js" --prefix frontend run build
# 或 PATH 中已有 npm 时：
npm --prefix frontend run build
```

### 6.2 打包与联接安全红线

执行 [scripts/build_windows.ps1](../scripts/build_windows.ps1) 前**务必注意**：

1. **当前脚本尚未自动化保护** `dist\ArknightsTTSReader2` 下的 `data` 目录和 NTFS Junction 联接，直接运行 `PyInstaller --noconfirm --clean --onedir` 可能清空已有数据或误触联接。
2. 手动执行前应先：
   - 用 `cmd /c rmdir "<junction>"` 解除 `models`、`runtime_cuda`、`runtime_rocm` 联接（**严禁递归删除源目录**）；
   - 将 `dist\ArknightsTTSReader2\data` 临时移至 `dist\_data_backup`，打包完成后移回。
3. 打包产物应保持 `asInvoker`（无 `requireAdministrator` 提权）。若需分发轻量 ZIP，严格排除 `models`、`runtime_cuda`、`runtime_rocm`、`data` 及一切联接点。

---

## 7. 已知技术债与维护热点

1. **无 Git 版本控制**：根目录尚未 `git init`，大改前建议优先初始化仓库并核对 `.gitignore`。
2. **打包脚本缺安全保护**：[build_windows.ps1](../scripts/build_windows.ps1) 待补充自动解绑 Junction、备份/恢复 `data/`、校验无 UAC 与可选轻量 ZIP 输出。
3. **超大单文件拆分候选**：
   - `frontend/src/modules/story-theater/StoryTheaterModule.tsx`（约 1430 行）
   - `backend/services/task_runner.py`（约 890 行）
   - `backend/app.py`（约 880 行，承载全部 59 个路由）
4. **测试警告与覆盖**：`pyproject.toml` 未显式设置 `asyncio_default_fixture_loop_scope`（产生 pytest 弃用警告）；`theaterAudioMixer`、分支跳转与断点续传可进一步补强测试。

---

## 8. 架构变更记录

| 日期 | 变更摘要 | 关联模块 |
| :--- | :--- | :--- |
| 2026-12-18 | 清理 Phase 0~4.1 过期/完工计划文档，建立本活体架构文档以反映 Phase 4.1 现行架构（内置 AVG 剧情剧场、离线永久媒体池、PRTS+Torappu 双模解析、三轨混音自愈） | `docs/`, `README.md`, `AGENTS.md` |
| 2026-12-18 | 剧情剧场新增前置章节选择页（`TheaterChapterPicker.tsx`），避免切页即自动播放，支持选章态禁用快捷键与「返回选章」清理状态 | `frontend/src/modules/story-theater/` |
| 2026-12-18 | 修复打开未下载 PRTS 章节报 HTTP 500（`download_chapters` 修正为 `download_chapter`），补充回归测试并优化选章页代号去重与返回刷新 | `backend/services/theater_service.py`, `tests/backend/test_avg_compiler.py`, `frontend/src/modules/story-theater/` |
| 2026-12-18 | 剧情剧场 AVG 演出第一阶段增强：打字机吐字（`theater_typewriter`）、`TheaterStageLayers.tsx` 过渡图层、`[charslot]` 位移/渐隐、`[BackgroundTween]`/`[ImageTween]` 完整插值、参数化 `[CameraShake]`、`[CameraEffect]` 与 `[curtain]`，并新增 `docs/BACKLOG.md` | `backend/services/avg_compiler.py`, `backend/config.py`, `frontend/src/modules/story-theater/`, `frontend/src/types/api.ts`, `docs/BACKLOG.md` |
| 2026-12-19 | 界面精简与工作流解耦：移除全局底部 `AudioPlayerBar`；剧目书架解耦为纯下载与预览；配音台重构为基于已下载章节的 5 类型统一生成入口（`CastStudioLauncher.tsx`）；按章节绑定并存多语音包，剧场默认仅展示有声章节并标注语音包数，进章切换保留进度 | `frontend/src/shell/`, `story-hub/`, `cast-studio/`, `story-theater/`, `backend/services/task_runner.py`, `theater_service.py`, `app.py` |
| 2026-12-19 | 修复干员音色库拉取试听 Torappu 404（音频路径/文件名统一小写 `cn_001.mp3`，拉取时自动回退并修正旧 DB 记录）；各工作区补充轻量本地刷新按钮；存储管理重构为「语音包管理 + 5 类资源明细」双标签布局 | `backend/services/prts_operator_sync.py`, `storage_service.py`, `frontend/src/modules/` |
| 2026-12-19 | 左侧栏左下角自定义看板升级：支持多张 PNG/JPG/WEBP/GIF 上传、时间戳防缓存、自适应尺寸/高度/透明度/标语配置及侧栏点击切换 | `backend/config.py`, `backend/app.py`, `frontend/src/shell/StudioShell.tsx`, `settings/SettingsModule.tsx` |
| 2026-12-19 | 修复跨平台 GPU 硬件自动探测与新增 Apple Silicon MPS 支持：Windows 改为 DXGI `CreateDXGIFactory1` 枚举在位显卡（N卡独显→CUDA / A卡独显→ROCm / 仅集显或无独显→CPU，移除 `runtime_cuda` 目录存在即误判 CUDA 的兜底），macOS 支持 Apple M 系列芯片自动探测为 MPS（`PYTORCH_ENABLE_MPS_FALLBACK=1` + `float16` + `torch.mps` 显存统计与释放）；在系统设置中接入 `default_gpu_backend` 手动切换（自动/CUDA/ROCm/MPS/CPU）与硬件显卡展示 | `backend/services/compute_manager.py`, `backend/engines/qwen_provider.py`, `backend/app.py`, `sidecar/qwen_tts_server.py`, `main.py`, `frontend/src/modules/settings/SettingsModule.tsx`, `frontend/src/shell/GlobalTaskDrawer.tsx`, `frontend/src/types/api.ts`, `tests/test_compute_manager.py`, `docs/` |


---

## v2.1.0 增量架构演进记录

- **CUDA / ROCm / Apple MPS / CPU 通用加速三件套**：
  1. **音色特征硬盘持久化缓存**：`sidecar/qwen_tts_server.py` 将 `VoiceClonePromptItem` 转成 CPU 张量持久化至 `data/cache/voice_prompts/`（上限 200 MB，LRU 自动淘汰），内存 LRU 扩至 `64` 槽位；缓存键与文件名严格隔离 `0.6B` 与 `1.7B`（`0.6b_*.pt` / `1.7b_*.pt`）。
  2. **统一 `SDPA` 注意力与回退**：CUDA / ROCm / MPS / CPU 统一优先使用 PyTorch 原生 `sdpa` 注意力，初始化失败时自动回退至 `eager`。
  3. **跨角色按字数分桶批量并行**：`TaskRunner._run_pack_synthesis` 在开启批量并行（`qwen_batch_enabled`，默认 `true`）时按台词字数相近自动分桶并支持跨角色混批（`qwen_batch_size` 支持 `2–12` 句，默认 `4`，CPU 自动强制 `1`），最大限度避免短句等待长句并拉高 GPU 利用率；OOM 自动回退逐句合成；`Qwen3BaseProvider.fingerprint_fields` 排除 `gpu_backend`/`batch_size`/盘符路径但严格保留 `engine_id` 与 `model_size`，实现跨章与便携目录音频去重复用。
- **长任务暂停 / 继续 / 断点续跑加固**：
  - 启动恢复同时将 `running` 与 `paused` 任务恢复为 `queued`；暂停即时同步任务与语音包状态，使用事件瞬时唤醒恢复；取消暂停中任务不再误解除队列暂停；新增 `resume_task` 一键断点续跑。
- **桌面宿主与剧场体验完善**：
  - `desktop_shell/shell_app.py` 启用 `setQuitOnLastWindowClosed(False)`，点击窗口右上角 `X` 自动最小化至系统托盘并保持后台合成任务正常运行，点击托盘图标恢复窗口，右键托盘菜单可彻底退出。
  - `StudioShell` 持久化挂载 `StoryTheaterModule`，切换至设置等其他页面再切回时完整保留当前播放章节、进度与三轨音频（仅点击「返回选章」才停止音频并退回选章页），彻底避免 BGM/语音二重奏。
  - 修复未进章直接全屏无法退出的问题（选章页全屏顶部提供「退出全屏」按钮并全局响应 `Esc` / `F11`）。
  - 剧场舞台改用 `ResizeObserver` 动态计算最大 `16:9` 视口尺寸，取消 `1240px` 硬上限并采用自适应字幕字号，兼容紧凑窗口与 4K 最大化大屏。
