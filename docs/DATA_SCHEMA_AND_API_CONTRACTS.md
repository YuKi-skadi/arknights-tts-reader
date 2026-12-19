# Arknights TTS Reader 2.0 存储模型与全链路通信契约规范

本文件为 `backend/`、`sidecar/`、`desktop_shell/` 与 `frontend/` 四层之间的**唯一权威数据与接口契约（Single Source of Truth）**。**Neon** 与 **Hydrogen** 开发时必须严格对齐本文表结构、JSON 字段名（统一 `snake_case`）与事件枚举。

---

## 1. 运行时目录规范（`data/`）

2.0 抛弃散乱嵌套路径，统一采用 `SQLite (WAL) + SHA-256 内容寻址音频池 (CAS)`：

```text
data/
├── db/
│   └── app.sqlite3                     # 核心关系型数据库（开启 WAL 与 FOREIGN KEYS）
├── cas/                                # 内容寻址音频与二进制资产池（按 sha256 前两位分桶）
│   ├── a3/
│   │   └── a3f9...81c0.mp3             # 干员参考音源、用户上传音源、合成出的台词音频统一去重存储
│   └── 7b/
│       └── 7b12...04e9.wav
├── theater_assets/
│   └── media/                          # 永久演出媒体池（按 sha1 前两位分桶，跨章节复用，gc-cache 不删除）
├── exports/                            # 用户主动导出的便携语音包或纯音频目录
├── custom_ui/                          # 用户自定义看板立绘 / 背景图资产
├── logs/                               # 打包态无控制台日志（app.log）
└── cache/                              # 缓存目录（gc-cache 仅清理 audition 临时文件与孤立 CAS）
    ├── avg_index/                      # PRTS & Torappu 5 个索引文件（Local-First，7 天 TTL 后台静默刷新）
    ├── prts_http/                      # PRTS 原始维基文本 HTTP 缓存
    └── audition/                       # 单句实时试听临时音频（可安全清理）
```

### 为什么合成音频也进入 `data/cas/`？
- 当用户对同一活动微调 2 个配角的声音重新合成时，其余 1,200 句未改动角色的台词可通过 `synthesis_cache_key = sha256(engine_id + engine_params_json + normalized_text + voice_fingerprint)` **直接命中已有音频资产，0 秒瞬间完成复用**！
- 删除语音包或替换角色音源时，通过数据库关联查询即可精准判断某 `sha256` 资产是否仍被其他语音包或配音工程引用，彻底杜绝初代“误删正在使用的音频”问题。

---

## 2. SQLite 核心表结构规范（DDL）

初始化迁移脚本 `backend/db/migrations/001_init.sql` 必须包含以下核心表（开启 `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`）：

```sql
-- 1. 内容寻址音频资产表
CREATE TABLE IF NOT EXISTS audio_assets (
    sha256          TEXT PRIMARY KEY,
    ext             TEXT NOT NULL,              -- '.wav' | '.mp3' | '.flac'
    mime_type       TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    duration_ms     INTEGER,
    sample_rate     INTEGER,
    source_kind     TEXT NOT NULL,              -- 'prts_ref' | 'user_upload' | 'synthesized'
    synthesis_key   TEXT UNIQUE,                -- 仅 synthesized 非空，用于跨包秒级去重复用
    created_at      INTEGER NOT NULL
);

-- 2. 剧目集合表（PRTS 活动 / 主线章节组 / 本地自定义文集）
CREATE TABLE IF NOT EXISTS story_collections (
    collection_id   TEXT PRIMARY KEY,           -- 如 'prts:maintheme:main_14' 或 'custom:uuid'
    source_type     TEXT NOT NULL,              -- 'prts' | 'custom'
    category        TEXT NOT NULL,              -- 'maintheme' | 'sidestory' | 'storyset' | 'custom'
    event_code      TEXT,                       -- PRTS 活动原始标识
    title           TEXT NOT NULL,
    chapter_count   INTEGER NOT NULL DEFAULT 0,
    downloaded_count INTEGER NOT NULL DEFAULT 0,
    total_lines     INTEGER NOT NULL DEFAULT 0,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    updated_at      INTEGER NOT NULL
);

-- 3. 剧目章节表
CREATE TABLE IF NOT EXISTS story_chapters (
    chapter_id      TEXT PRIMARY KEY,           -- 如 'prts:act33side:01' 或 'custom:uuid:ch1'
    collection_id   TEXT NOT NULL REFERENCES story_collections(collection_id) ON DELETE CASCADE,
    story_code      TEXT NOT NULL,              -- 如 'CW-ST-1' / '14-1'
    story_name      TEXT NOT NULL,              -- 如 '孤星 - 启程'
    phase_tag       TEXT NOT NULL DEFAULT '',   -- '行动前' | '行动后' | '幕间' | ''
    prts_page       TEXT,                       -- PRTS 原始页面标题
    sort_order      INTEGER NOT NULL DEFAULT 0,
    is_downloaded   INTEGER NOT NULL DEFAULT 0, -- 0 | 1
    speakable_count INTEGER NOT NULL DEFAULT 0,
    content_sha256  TEXT,
    downloaded_at   INTEGER
);

-- 4. 章节台词明细表（含归一化匹配键）
CREATE TABLE IF NOT EXISTS dialogue_lines (
    line_uid        TEXT PRIMARY KEY,           -- '{chapter_id}#{seq}'
    chapter_id      TEXT NOT NULL REFERENCES story_chapters(chapter_id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,           -- 章节内严格递增序号 (0, 1, 2...)
    line_type       TEXT NOT NULL,              -- 'dialogue' | 'narration' | 'subtitle'
    speaker_raw     TEXT NOT NULL DEFAULT '',   -- 原始称呼（旁白为空串）
    speaker_key     TEXT NOT NULL,              -- 归一化称呼键（旁白统一为 '__narration__'）
    raw_text        TEXT NOT NULL,              -- 保留 {@nickname} 的清洗后台词
    match_template  TEXT NOT NULL,              -- 去标点模板（运行时注入 nickname 后即得最终 match_text）
    should_speak    INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_lines_chapter_seq ON dialogue_lines(chapter_id, seq);
CREATE INDEX IF NOT EXISTS idx_lines_speaker_key ON dialogue_lines(chapter_id, speaker_key);

-- 5. PRTS 干员档案表
CREATE TABLE IF NOT EXISTS operators (
    operator_id     TEXT PRIMARY KEY,
    name_zh         TEXT NOT NULL,
    name_ja         TEXT NOT NULL DEFAULT '',
    name_en         TEXT NOT NULL DEFAULT '',
    real_names_json TEXT NOT NULL DEFAULT '[]', -- JSON 数组，来自 PRTS《角色真名》
    profession      TEXT NOT NULL DEFAULT '',
    branch          TEXT NOT NULL DEFAULT '',
    rarity          INTEGER NOT NULL DEFAULT 0, -- 1..6
    position        TEXT NOT NULL DEFAULT '',
    gender          TEXT NOT NULL DEFAULT '',
    obtain_method   TEXT NOT NULL DEFAULT '',
    tags_json       TEXT NOT NULL DEFAULT '[]',
    sort_id         INTEGER NOT NULL DEFAULT 0,
    preferred_pair_id TEXT,                     -- 用户手工指定的默认克隆语音条目 pair_id（为空则走自动优选）
    voice_synced_at INTEGER,                    -- 该干员语音表最近解析时间
    updated_at      INTEGER NOT NULL
);

-- 6. 干员语音记录表（对齐同一条目的中日多语种版本）
CREATE TABLE IF NOT EXISTS operator_voice_records (
    record_id       TEXT PRIMARY KEY,           -- '{operator_id}:{voice_index}:{lang}'
    pair_id         TEXT NOT NULL,              -- '{operator_id}:{voice_index}'
    operator_id     TEXT NOT NULL REFERENCES operators(operator_id) ON DELETE CASCADE,
    voice_index     INTEGER NOT NULL,
    title           TEXT NOT NULL,              -- 如 '任命助理' / '交谈1'
    lang            TEXT NOT NULL,              -- 'zh-CN' | 'ja' | 'en' | 'ko'
    remote_url      TEXT NOT NULL DEFAULT '',
    transcript      TEXT NOT NULL DEFAULT '',
    audio_sha256    TEXT REFERENCES audio_assets(sha256) ON DELETE SET NULL,
    fetch_status    TEXT NOT NULL DEFAULT 'remote_available'
                    -- 'cached' | 'remote_available' | 'missing_official' | 'failed'
);
CREATE INDEX IF NOT EXISTS idx_voice_records_op_pair ON operator_voice_records(operator_id, pair_id);

-- 7. 用户自定义音色样本表（用于旁白、原创 NPC、自录参考音频）
CREATE TABLE IF NOT EXISTS custom_voices (
    voice_id        TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    lang            TEXT NOT NULL DEFAULT 'zh-CN',
    transcript      TEXT NOT NULL DEFAULT '',
    audio_sha256    TEXT NOT NULL REFERENCES audio_assets(sha256) ON DELETE RESTRICT,
    notes           TEXT NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL
);

-- 8. 全局角色称呼映射记忆表（跨活动复用的用户确认别名 -> 音色目标）
CREATE TABLE IF NOT EXISTS global_speaker_aliases (
    speaker_key     TEXT PRIMARY KEY,
    speaker_label   TEXT NOT NULL,
    target_kind     TEXT NOT NULL,              -- 'operator' | 'custom_voice'
    target_id       TEXT NOT NULL,              -- operator_id 或 custom_voices.voice_id
    preferred_lang  TEXT NOT NULL DEFAULT 'ja', -- 'ja' | 'zh-CN'
    clone_method    TEXT NOT NULL DEFAULT 'audio_only', -- 'audio_only' | 'audio_text'
    updated_at      INTEGER NOT NULL
);

-- 9. 剧目配音台工程表（Cast Studio Project）
CREATE TABLE IF NOT EXISTS cast_projects (
    project_id      TEXT PRIMARY KEY,
    collection_id   TEXT NOT NULL REFERENCES story_collections(collection_id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    chapter_ids_json TEXT NOT NULL,             -- JSON 数组，选中的 chapter_id 列表
    engine_id       TEXT NOT NULL DEFAULT 'qwen3-tts-0.6b',
    engine_options_json TEXT NOT NULL DEFAULT '{}',
    default_lang    TEXT NOT NULL DEFAULT 'ja',
    default_clone_method TEXT NOT NULL DEFAULT 'audio_only',
    narrator_target_kind TEXT NOT NULL DEFAULT 'custom_voice', -- 'operator' | 'custom_voice' | 'preset_voice'
    narrator_target_id   TEXT NOT NULL DEFAULT '',
    updated_at      INTEGER NOT NULL
);

-- 10. 配音工程角色绑定明细表
CREATE TABLE IF NOT EXISTS cast_bindings (
    project_id      TEXT NOT NULL REFERENCES cast_projects(project_id) ON DELETE CASCADE,
    speaker_key     TEXT NOT NULL,
    speaker_label   TEXT NOT NULL,
    line_count      INTEGER NOT NULL DEFAULT 0,
    match_source    TEXT NOT NULL,              -- 'auto_exact' | 'global_alias' | 'manual' | 'ambiguous' | 'unassigned' | 'narrator'
    target_kind     TEXT,                       -- 'operator' | 'custom_voice' | 'narrator_default'
    target_id       TEXT,
    override_pair_id TEXT,                      -- 可选：仅为本剧目指定特定语音记录（如战损/精英化语音）
    requested_lang  TEXT NOT NULL DEFAULT 'ja',
    clone_method    TEXT NOT NULL DEFAULT 'audio_only',
    effective_lang  TEXT,                       -- 经资源校验回退后的实际生效语言
    fallback_reason TEXT NOT NULL DEFAULT '',   -- 如 '缺日文原文，自动回退为中文音源+原文'
    resolved_audio_sha256 TEXT REFERENCES audio_assets(sha256) ON DELETE SET NULL,
    resolved_transcript   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (project_id, speaker_key)
);

-- 11. 合成产出的语音包表（Voice Packs）
CREATE TABLE IF NOT EXISTS voice_packs (
    pack_id         TEXT PRIMARY KEY,
    collection_id   TEXT NOT NULL REFERENCES story_collections(collection_id) ON DELETE CASCADE,
    cast_project_id TEXT REFERENCES cast_projects(project_id) ON DELETE SET NULL,
    title           TEXT NOT NULL,
    mode            TEXT NOT NULL,              -- 'quick' | 'immersive'
    engine_id       TEXT NOT NULL,
    voice_summary   TEXT NOT NULL,              -- 如 'Edge · 晓晓' 或 'Qwen3-1.7B · 18名角色分声'
    nickname_used   TEXT NOT NULL DEFAULT '博士',
    chapter_ids_json TEXT NOT NULL,
    total_lines     INTEGER NOT NULL DEFAULT 0,
    completed_lines INTEGER NOT NULL DEFAULT 0,
    failed_lines    INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL,              -- 'Queued' | 'generating' | 'completed' | 'partial' | 'stopped' | 'failed'
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL
);

-- 12. 语音包逐句映射表（供剧场 line_uid 绑定与失败补跑）
CREATE TABLE IF NOT EXISTS voice_pack_lines (
    pack_id         TEXT NOT NULL REFERENCES voice_packs(pack_id) ON DELETE CASCADE,
    seq_global      INTEGER NOT NULL,           -- 包内跨章节全局连续序号
    line_uid        TEXT NOT NULL REFERENCES dialogue_lines(line_uid) ON DELETE CASCADE,
    chapter_id      TEXT NOT NULL,
    speaker_label   TEXT NOT NULL DEFAULT '',
    spoken_text     TEXT NOT NULL,              -- 已替换 {@nickname} 的朗读文本
    match_text      TEXT NOT NULL,              -- 预计算好的归一化匹配键
    status          TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'completed' | 'failed'
    audio_sha256    TEXT REFERENCES audio_assets(sha256) ON DELETE SET NULL,
    error_message   TEXT NOT NULL DEFAULT '',
    updated_at      INTEGER NOT NULL,
    PRIMARY KEY (pack_id, seq_global)
);
CREATE INDEX IF NOT EXISTS idx_pack_lines_status ON voice_pack_lines(pack_id, status);

-- 13. 统一异步任务队列表
CREATE TABLE IF NOT EXISTS tasks (
    task_id         TEXT PRIMARY KEY,
    task_type       TEXT NOT NULL,              -- 'story_download' | 'voice_bank_prefetch' | 'pack_synthesis'
    title           TEXT NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 100,
    status          TEXT NOT NULL DEFAULT 'queued',
                    -- 'queued' | 'running' | 'paused' | 'completed' | 'partial' | 'failed' | 'cancelled'
    progress_done   INTEGER NOT NULL DEFAULT 0,
    progress_total  INTEGER NOT NULL DEFAULT 0,
    current_step    TEXT NOT NULL DEFAULT '',
    payload_json    TEXT NOT NULL,              -- 不可变任务执行快照 JSON
    result_ref_id   TEXT,                       -- 如关联的 collection_id 或 pack_id
    error_summary   TEXT NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL,
    started_at      INTEGER,
    finished_at     INTEGER
);

-- 14. 系统键值设置表
CREATE TABLE IF NOT EXISTS app_settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    updated_at      INTEGER NOT NULL
);
```

---

## 3. 核心 REST API 契约（`/api/v1`）

所有请求需携带 Header `X-Session-Token: <boot_token>`（开发态可通过环境变量 `ARK_DEV_NO_AUTH=1` 豁免以便浏览器调试）。统一错误响应结构：

```json
{
  "error": {
    "code": "RESOURCE_IN_USE",
    "message": "该语音包当前正挂载在朗读监听台中，请先切换监听语音包后再删除。",
    "details": {}
  }
}
```

### 3.1 剧目书架（Stories & Custom Texts）
- `GET /api/v1/stories/collections?category=maintheme|sidestory|storyset|custom&q=...`
  - 返回活动列表（含本地下载进度、已关联的极速/沉浸语音包数量摘要）。
- `POST /api/v1/stories/catalog/sync`
  - 异步刷新 PRTS 线上剧情导航目录，更新 `story_collections` 与 `story_chapters` 目录树。
- `GET /api/v1/stories/collections/{collection_id}`
  - 返回该活动的完整章节列表、每章状态及说话人统计概览。
- `GET /api/v1/stories/chapters/{chapter_id}/lines`
  - 返回章节内清洗后的台词序列（供书架内联剧本阅读器与监听台歌词流使用）。
- `POST /api/v1/stories/custom/import`
  - Multipart 或路径导入 `.txt/.md/.log`，支持同名自动递增后缀并创建 `source_type='custom'` 剧目。
- `POST /api/v1/stories/collections/{collection_id}/download`
  - Body: `{"chapter_ids": ["..."] | null}`（`null` 表示整活动全部章节），向统一队列投递 `story_download` 任务并返回 `task_id`。

### 3.2 引擎能力注册表与极速合成（Engines & Quick Synthesis）
- `GET /api/v1/engines`
  - 返回所有已注册 TTS 引擎的声明式能力与动态表单 Schema（前端据此自动渲染配置控件，无需硬编码引擎分支）：
  ```json
  {
    "engines": [
      {
        "engine_id": "edge-tts",
        "label": "Edge-TTS 在线神经语音",
        "capabilities": {
          "supports_quick": true,
          "supports_immersive_clone": false,
          "requires_gpu_sidecar": false,
          "requires_network": true
        },
        "parameter_schema": [
          {
            "key": "voice",
            "label": "预设音色",
            "type": "select",
            "default": "zh-CN-XiaoxiaoNeural",
            "options": [
              {"value": "zh-CN-XiaoxiaoNeural", "label": "晓晓（通用女声）"},
              {"value": "zh-CN-YunxiNeural", "label": "云希（年轻男声）"},
              {"value": "zh-CN-YunjianNeural", "label": "云健（沉稳男声）"}
            ]
          },
          {
            "key": "rate",
            "label": "合成语速",
            "type": "slider",
            "min": 0.5,
            "max": 2.0,
            "step": 0.1,
            "default": 1.0
          }
        ]
      },
      {
        "engine_id": "qwen3-tts-0.6b",
        "label": "Qwen3-TTS 0.6B（本地声音克隆 · 省显存）",
        "capabilities": {
          "supports_quick": true,
          "supports_immersive_clone": true,
          "requires_gpu_sidecar": true,
          "requires_network": false
        },
        "parameter_schema": [
          {"key": "gpu_backend", "label": "推理后端", "type": "select", "default": "auto", "options": [{"value": "auto", "label": "跟随系统设置 / 自动检测"}, {"value": "cuda", "label": "NVIDIA CUDA"}, {"value": "rocm", "label": "AMD ROCm"}, {"value": "mps", "label": "Apple MPS (M 系列芯片)"}, {"value": "cpu", "label": "仅 CPU（不使用 GPU 加速）"}]},
          {"key": "speed", "label": "合成语速", "type": "slider", "min": 0.5, "max": 2.0, "step": 0.1, "default": 1.0}
        ]
      }
    ]
  }
  ```
- `POST /api/v1/packs/quick-synthesize`
  - Body: `{"collection_id": "...", "chapter_ids": [...], "engine_id": "...", "engine_options": {...}, "voice_source": {"kind": "preset|operator|custom_voice", "id": "..."}}`
  - 创建 `mode='quick'` 的 `voice_packs` 记录并投递 `pack_synthesis` 任务。

### 3.3 干员音色库（Voice Bank）
- `GET /api/v1/voice-bank/operators`
  - 支持查询参数：`q`（代号/中日英/真名模糊搜索）、`professions`、`branches`、`rarities`、`positions`、`gender`、`resource_filter`（如已缓存音源）、`page`、`page_size`。
  - 返回分页干员列表及四项本地资源徽标状态（`zh_audio`, `ja_audio`, `zh_text`, `ja_text`）与目录同步状态（`last_synced_at`, `is_stale`）。
- `POST /api/v1/voice-bank/sync`
  - Body: `{"force": true}`，触发后台更新 PRTS 干员一览与角色真名表。
- `GET /api/v1/voice-bank/operators/{operator_id}/records`
  - 按需拉取并解析该干员的语音记录表，返回按 `pair_id` 聚合的中日对照条目及当前选中的默认参考条目。
- `PATCH /api/v1/voice-bank/operators/{operator_id}/preference`
  - Body: `{"preferred_pair_id": "..."}`，固定该干员默认用于克隆的语音条目。
- `POST /api/v1/voice-bank/prefetch`
  - Body: `{"operator_ids": [...], "langs": ["ja", "zh-CN"]}`，投递批量预取干员参考音源任务。
- `GET /api/v1/voice-bank/custom-voices` / `POST /api/v1/voice-bank/custom-voices` / `DELETE /api/v1/voice-bank/custom-voices/{voice_id}`
  - 管理用户上传的自定义参考音色样本（旁白/NPC 音源）。
- `GET /api/v1/voice-bank/aliases` / `PUT /api/v1/voice-bank/aliases/{speaker_key}` / `DELETE /api/v1/voice-bank/aliases/{speaker_key}`
  - 管理跨活动复用的全局剧情称呼 -> 角色音色映射规则。

### 3.4 剧目配音台（Cast Studio）
- `GET /api/v1/cast-studio/projects?collection_id=...`
- `POST /api/v1/cast-studio/projects`
  - 根据选定的 `collection_id` 与 `chapter_ids` 创建配音工程，自动扫描选中章节的全部说话人、运行 `speaker_resolver` 精确匹配与 `global_speaker_aliases` 记忆回填，生成初始 `cast_bindings`。
- `GET /api/v1/cast-studio/projects/{project_id}`
  - 返回工程详情、章节范围、旁白配置与全部说话人绑定行（含示例台词、台词句数、匹配来源与回退说明）。
- `PATCH /api/v1/cast-studio/projects/{project_id}`
  - 更新工程基础配置或调整章节范围（新增章节自动增量提取新角色，保留已有角色的手工绑定）。
- `PUT /api/v1/cast-studio/projects/{project_id}/bindings/batch`
  - 单条或批量更新说话人的目标干员/自定义样本、`override_pair_id`、`requested_lang`、`clone_method`，以及可选 `save_to_global_alias: bool`。
- `POST /api/v1/cast-studio/projects/{project_id}/prepare-and-enqueue`
  - 自动拉取缺失的角色远端参考音频、校验全部非旁白/旁白音源就绪、锁定实际语言回退结果并投递 `pack_synthesis` 任务。
- `POST /api/v1/cast-studio/audition`
  - **单句实时克隆试听接口**：Body `{"text": "博士，你还不能休息哦。", "engine_id": "qwen3-tts-0.6b", "engine_options": {...}, "binding": {...}}` -> 直接合成单句并返回 `{"audio_url": "/api/v1/cache/audition/xxx.wav", "duration_ms": 3100}`。

### 3.5 全局任务队列与 GPU 算力中心（Tasks & Compute）
- `GET /api/v1/tasks?status=...&task_type=...`
- `POST /api/v1/tasks/queue/control`
  - Body: `{"action": "start" | "pause" | "resume" | "stop_all"}`
- `POST /api/v1/tasks/{task_id}/control`
  - Body: `{"action": "cancel" | "retry_failed" | "move_top" | "delete_record"}`
- `PUT /api/v1/tasks/auto-shutdown`
  - Body: `{"enabled": true}` 或 `{"cancel_countdown": true}`（取消正在倒计时的 60 秒自动关机）。
- `GET /api/v1/compute/status`
  - 返回硬件 GPU 枚举与探测结果（`diagnostics.detected_gpus`、`detected_backend`、`configured_backend`、`effective_backend`、`cuda_runtime_ready`、`rocm_runtime_ready`、`mps_runtime_ready` 等）、Sidecar 当前状态（`idle` | `loading` | `ready` | `busy` | `unloading`）、当前后端（`cuda` | `rocm` | `mps` | `cpu`）、驻留模型、显存占用（已分配/总显存 MB）、Prompt 缓存数。
- `POST /api/v1/compute/release-vram`
  - 立即安全卸载 Qwen3 模型并关闭 Sidecar 释放显存（若有合成任务运行中则返回 `409 Conflict` 提示先暂停队列）。

### 3.6 剧情剧场、资产流、存储管理与设置（Theater, Assets, Storage & Settings）
- `GET /api/v1/theater/catalog?voiced_only=true&downloaded_only=false`
  - 返回剧目与章节目录，每章附带按 `voice_pack_lines` 统计的 `voice_pack_count` 与 `voice_packs` 摘要，剧目附带 `voiced_chapter_count`。默认 `voiced_only=true` 仅返回有已完成语音包的章节与剧目；配音台以 `voiced_only=false&downloaded_only=true` 拉取已下载章节列表。
- `GET /api/v1/theater/chapters/{chapter_id}/timeline`
  - 编译并返回章节 AVG 时间轴（`steps`、`scene`（含 `background`/`cg`/`tween`、`slots`/`slot_motions`、`blocker`/`blocker_fadeout`、`camera_effect`、`curtains`）、`layout`、分支选项、智能匹配后的 `line_uid` 语音绑定及 `media_cache_status`）。
- `POST /api/v1/theater/chapters/{chapter_id}/preload`
  - 预缓存单章演出媒体至 `data/theater_assets/media/`。
- `POST /api/v1/theater/collections/{collection_id}/preload`
  - 提交 `theater_preload` 异步任务，补齐整卷离线演出资源。
- `GET /api/v1/theater/media/{media_id}`
  - 经过 SSRF 白名单校验的本地/上游演出媒体代理流，附带 `Cache-Control: public, max-age=31536000, immutable`。
- `POST /api/v1/playback/sync`
  - 同步全局播放状态并通过 WebSocket 广播 `playback.sync`。
- `GET /api/v1/native/status` / `POST /api/v1/native/theme` / `POST /api/v1/native/fullscreen`
  - 浏览器开发态或 HTTP 降级下的原生宿主状态探测、主题与全屏控制接口。
- `GET /api/v1/assets/{sha256}`
  - 支持 HTTP `Range` 的本地音频二进制流接口，附带 `Cache-Control: public, max-age=31536000, immutable`。
- `GET /api/v1/storage/overview`
  - 返回各类别磁盘空间统计（含独立的 `theater_assets_bytes`、`exports_bytes`）、细化资源明细 `breakdown`（语音包按类型分布、PRTS 干员参考音 vs 自定义样本、剧场素材图像 vs 音频、SQLite/剧本缓存/AVG 索引、临时试听与导出目录）与语音包列表。
- `GET /api/v1/storage/packs/{pack_id}/lines` / `POST /api/v1/storage/packs/{pack_id}/retry-failed`
  - 查看语音包逐句详情或对失败句一键补跑。
- `POST /api/v1/storage/packs/{pack_id}/export`
  - 将语音包按可读章节/序号文件名导出至用户选定的外部目录，附带便携 `pack.json`。
- `DELETE /api/v1/storage/packs/{pack_id}` & `POST /api/v1/storage/gc-cache`
  - 安全删除语音包并回收零引用 CAS 孤立音频，或清理 `audition` 临时文件与孤立 CAS（**不删除** `theater_assets`、`avg_index` 与 `prts_http`）。
- `DELETE /api/v1/storage/theater-assets`
  - 显式清空 `data/theater_assets/media/` 演出素材缓存（前端带二次确认）。
- `GET /api/v1/settings` / `PATCH /api/v1/settings` & `GET /api/v1/settings/sidebar-images` & `POST|DELETE|GET /api/v1/settings/sidebar-image`
  - 读写全局配置（`DEFAULT_SETTINGS`，含 `sidebar_image_fit`/`sidebar_image_height`/`sidebar_image_opacity`/`sidebar_image_caption`）与多张自定义侧栏图片/动态 GIF（`DELETE` 与 `/file` 支持可选 `name` 查询参数按单张删除或读取）。

> 补充：数据库迁移 `002_theater_and_decisions.sql` 在 `story_chapters` 新增 `raw_wikitext TEXT NOT NULL DEFAULT ''`，在 `dialogue_lines` 新增 `is_decision_point INTEGER NOT NULL DEFAULT 0`。

---

## 4. 统一实时事件流契约（WebSocket `/ws/events`）

主窗口（`/`）连接 `ws://127.0.0.1:<port>/ws/events?token=<boot_token>`。所有服务端推送报文统一采用信封格式：

```json
{
  "event": "task.updated",
  "ts": 1796361200123,
  "payload": { ... }
}
```

### 核心事件枚举表

| `event` 名称 | 触发时机 | `payload` 关键字段 |
| --- | --- | --- |
| `compute.status_updated` | 模型加载/卸载/显存心跳变化 | `state`, `loaded_model`, `backend`, `vram_used_mb`, `vram_total_mb`, `cached_prompts` |
| `task.updated` | 任务入队、进度递增、状态流转 | `task_id`, `task_type`, `status`, `progress_done`, `progress_total`, `current_step`, `error_summary` |
| `queue.state_changed` | 任务队列启动/暂停/恢复/停止 | `paused`, `running_task_id`, `pending_count` |
| `playback.sync` | 同步全局播放动作（暂停/重播/倍速/音量） | `action`, `seq_global`, `playback_rate`, `volume` |
| `system.shutdown_countdown` | 队列跑完触发 60 秒自动关机倒计时或被取消 | `active: bool`, `remaining_seconds: int` |

---

## 5. Native Bridge 契约（`desktop_shell/bridge.py`）

通过 `QWebChannel` 注入全局对象 `window.arkNative`（前端封装于 `src/core/nativeBridge.ts`，若不存在则处于纯浏览器开发模式，自动通过 HTTP 降级接口 `/api/v1/native/*` 探测）：

| 成员签名 | 类型 | 说明 |
| --- | --- | --- |
| `getBootstrapInfo(): str` | Slot | 返回 JSON `{apiBaseUrl, sessionToken, isDesktopShell}` |
| `setWindowTheme(theme: str): void` | Slot | 同步 Windows 原生标题栏深浅色 |
| `toggleFullscreen(): bool` | Slot | 切换主窗口全屏状态并返回当前状态 |
| `setFullscreen(enabled: bool): bool` | Slot | 显式设置主窗口全屏状态并返回当前状态 |
| `pickLocalFile(kind: str, multi: bool = False): str` | Slot | 调用系统原生文件/目录选择框，返回绝对路径 JSON 数组 |
| `fullscreenChanged(bool)` | Signal | 主窗口全屏状态变化时通知前端 |

---

## 6. Qwen3-TTS Sidecar 内部 IPC 契约（`sidecar/qwen_tts_server.py`）

仅由 `backend/services/compute_manager.py` 在 `127.0.0.1:<random_free_port>` 拉起并调用，不对前端直接暴露：

- `GET /health`
  - 返回 `{"ok": true, "model_loaded": true, "model_dir": "...", "backend": "rocm", "vram_allocated_mb": 3840, "vram_total_mb": 16384, "cached_prompts": 3}`
- `POST /synthesize`
  - Request JSON: `{"text": "...", "speed": 1.0, "clone_method": "audio_only" | "audio_text", "reference_audio_path": "D:/.../cas/a3/xxx.mp3", "reference_text": "..."}`
  - Response: `200 OK` (`Content-Type: audio/wav` 二进制 PCM WAV 字节流) 或 `500 application/json` (`{"ok": false, "error": "..."}`)
- `POST /unload`
  - 清空模型权重与 Prompt LRU 缓存并执行 `gc.collect()` + 对应后端缓存释放（CUDA/ROCm 执行 `torch.cuda.empty_cache()`，Apple MPS 执行 `torch.mps.empty_cache()`），保持进程存活待命。
- `POST /shutdown`
  - 卸载资源并优雅退出 Sidecar 进程（确保 100% 归还驱动层显存）。


---

## v2.1.0 契约补充

- **Sidecar IPC 新增与扩展**：
  - 启动参数新增 `--model-size <0.6B|1.7B>`、`--prompt-cache-dir <data/cache/voice_prompts>`（仅在开启硬盘缓存时传入）与 `--prompt-cache-max-mb <>=200>`。
  - `GET /health` 新增返回字段：`model_size`、`attn_implementation`（`sdpa` / `eager`）、`max_cached_prompts`（默认 `64`）、`disk_cached_prompts`。
  - 新增 `POST /synthesize_batch`：请求体 `{"items": [{text, speed, clone_method, reference_audio_path, reference_text}, ...]}`，返回 `{"ok": true, "audios_b64": [...]}`；若批量推理发生 OOM 或兼容异常，自动清理显存并逐句回退。
  - 新增 `POST /prompt_cache_config`：热更新音色硬盘缓存开关与上限（最小 `200 MB`，最大 `4096 MB`），无需卸载模型。
- **Settings & Storage 扩展**：
  - `AppSettings` 新增 `prompt_disk_cache_enabled`（默认 `true`）、`prompt_disk_cache_max_mb`（默认/最小 `200`，最大 `4096`）、`qwen_batch_enabled`（默认 `true`）与 `qwen_batch_size`（默认 `4`，范围 `2–12`）。
  - 新增 `DELETE /api/v1/storage/prompt-cache` 一键清空 `data/cache/voice_prompts/`。
- **Task Control API 扩展**：
  - `POST /api/v1/tasks/{task_id}/control` 新增 `action: "resume_task"`，保留所有已完成台词、重置失败台词为 `pending` 并自动拉起队列实现一键断点续跑。
- **ComputeStatus 扩展**：
  - `GET /api/v1/compute/status` 与 `compute.status_updated` 事件新增 `max_cached_prompts`、`disk_cached_prompts`、`attn_implementation` 字段。
- **CAS 合成去重键规范**：
  - `Qwen3BaseProvider.fingerprint_fields()` 仅纳入 `engine_id`、`model_size`（严格隔离 `0.6B` / `1.7B`）、`speed`、`clone_method`、`ref_text`，排除执行态参数（`gpu_backend`、`batch_size`）与本机绝对路径。
