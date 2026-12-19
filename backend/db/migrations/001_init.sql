PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version         INTEGER PRIMARY KEY,
    applied_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audio_assets (
    sha256          TEXT PRIMARY KEY,
    ext             TEXT NOT NULL,
    mime_type       TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    duration_ms     INTEGER,
    sample_rate     INTEGER,
    source_kind     TEXT NOT NULL,
    synthesis_key   TEXT UNIQUE,
    created_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS story_collections (
    collection_id    TEXT PRIMARY KEY,
    source_type      TEXT NOT NULL,
    category         TEXT NOT NULL,
    event_code       TEXT NOT NULL DEFAULT '',
    title            TEXT NOT NULL,
    chapter_count    INTEGER NOT NULL DEFAULT 0,
    downloaded_count INTEGER NOT NULL DEFAULT 0,
    total_lines      INTEGER NOT NULL DEFAULT 0,
    sort_order       INTEGER NOT NULL DEFAULT 0,
    updated_at       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS story_chapters (
    chapter_id      TEXT PRIMARY KEY,
    collection_id   TEXT NOT NULL REFERENCES story_collections(collection_id) ON DELETE CASCADE,
    story_code      TEXT NOT NULL,
    story_name      TEXT NOT NULL,
    phase_tag       TEXT NOT NULL DEFAULT '',
    prts_page       TEXT NOT NULL DEFAULT '',
    sort_order      INTEGER NOT NULL DEFAULT 0,
    is_downloaded   INTEGER NOT NULL DEFAULT 0,
    speakable_count INTEGER NOT NULL DEFAULT 0,
    content_sha256  TEXT NOT NULL DEFAULT '',
    downloaded_at   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_chapters_collection ON story_chapters(collection_id, sort_order);

CREATE TABLE IF NOT EXISTS dialogue_lines (
    line_uid        TEXT PRIMARY KEY,
    chapter_id      TEXT NOT NULL REFERENCES story_chapters(chapter_id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    line_type       TEXT NOT NULL,
    speaker_raw     TEXT NOT NULL DEFAULT '',
    speaker_key     TEXT NOT NULL,
    raw_text        TEXT NOT NULL,
    match_template  TEXT NOT NULL,
    should_speak    INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_lines_chapter_seq ON dialogue_lines(chapter_id, seq);
CREATE INDEX IF NOT EXISTS idx_lines_speaker_key ON dialogue_lines(chapter_id, speaker_key);

CREATE TABLE IF NOT EXISTS operators (
    operator_id       TEXT PRIMARY KEY,
    name_zh           TEXT NOT NULL,
    name_ja           TEXT NOT NULL DEFAULT '',
    name_en           TEXT NOT NULL DEFAULT '',
    real_names_json   TEXT NOT NULL DEFAULT '[]',
    profession        TEXT NOT NULL DEFAULT '',
    branch            TEXT NOT NULL DEFAULT '',
    rarity            INTEGER NOT NULL DEFAULT 0,
    position          TEXT NOT NULL DEFAULT '',
    gender            TEXT NOT NULL DEFAULT '',
    obtain_method     TEXT NOT NULL DEFAULT '',
    tags_json         TEXT NOT NULL DEFAULT '[]',
    sort_id           INTEGER NOT NULL DEFAULT 0,
    preferred_pair_id TEXT NOT NULL DEFAULT '',
    voice_synced_at   INTEGER,
    updated_at        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS operator_voice_records (
    record_id       TEXT PRIMARY KEY,
    pair_id         TEXT NOT NULL,
    operator_id     TEXT NOT NULL REFERENCES operators(operator_id) ON DELETE CASCADE,
    voice_index     INTEGER NOT NULL,
    title           TEXT NOT NULL,
    lang            TEXT NOT NULL,
    remote_url      TEXT NOT NULL DEFAULT '',
    transcript      TEXT NOT NULL DEFAULT '',
    audio_sha256    TEXT REFERENCES audio_assets(sha256) ON DELETE SET NULL,
    fetch_status    TEXT NOT NULL DEFAULT 'remote_available'
);
CREATE INDEX IF NOT EXISTS idx_voice_records_op_pair ON operator_voice_records(operator_id, pair_id);

CREATE TABLE IF NOT EXISTS custom_voices (
    voice_id        TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    lang            TEXT NOT NULL DEFAULT 'zh-CN',
    transcript      TEXT NOT NULL DEFAULT '',
    audio_sha256    TEXT NOT NULL REFERENCES audio_assets(sha256) ON DELETE RESTRICT,
    notes           TEXT NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS global_speaker_aliases (
    speaker_key     TEXT PRIMARY KEY,
    speaker_label   TEXT NOT NULL,
    target_kind     TEXT NOT NULL,
    target_id       TEXT NOT NULL,
    preferred_lang  TEXT NOT NULL DEFAULT 'ja',
    clone_method    TEXT NOT NULL DEFAULT 'audio_only',
    updated_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS cast_projects (
    project_id           TEXT PRIMARY KEY,
    collection_id        TEXT NOT NULL REFERENCES story_collections(collection_id) ON DELETE CASCADE,
    name                 TEXT NOT NULL,
    chapter_ids_json     TEXT NOT NULL,
    engine_id            TEXT NOT NULL DEFAULT 'qwen3-tts-0.6b',
    engine_options_json  TEXT NOT NULL DEFAULT '{}',
    default_lang         TEXT NOT NULL DEFAULT 'ja',
    default_clone_method TEXT NOT NULL DEFAULT 'audio_only',
    narrator_target_kind TEXT NOT NULL DEFAULT 'preset_voice',
    narrator_target_id   TEXT NOT NULL DEFAULT '',
    updated_at           INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS cast_bindings (
    project_id            TEXT NOT NULL REFERENCES cast_projects(project_id) ON DELETE CASCADE,
    speaker_key           TEXT NOT NULL,
    speaker_label         TEXT NOT NULL,
    line_count            INTEGER NOT NULL DEFAULT 0,
    sample_text           TEXT NOT NULL DEFAULT '',
    match_source          TEXT NOT NULL,
    target_kind           TEXT NOT NULL DEFAULT '',
    target_id             TEXT NOT NULL DEFAULT '',
    override_pair_id      TEXT NOT NULL DEFAULT '',
    requested_lang        TEXT NOT NULL DEFAULT 'ja',
    clone_method          TEXT NOT NULL DEFAULT 'audio_only',
    effective_lang        TEXT NOT NULL DEFAULT '',
    fallback_reason       TEXT NOT NULL DEFAULT '',
    resolved_audio_sha256 TEXT REFERENCES audio_assets(sha256) ON DELETE SET NULL,
    resolved_transcript   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (project_id, speaker_key)
);

CREATE TABLE IF NOT EXISTS voice_packs (
    pack_id          TEXT PRIMARY KEY,
    collection_id    TEXT NOT NULL REFERENCES story_collections(collection_id) ON DELETE CASCADE,
    cast_project_id  TEXT REFERENCES cast_projects(project_id) ON DELETE SET NULL,
    title            TEXT NOT NULL,
    mode             TEXT NOT NULL,
    engine_id        TEXT NOT NULL,
    voice_summary    TEXT NOT NULL,
    nickname_used    TEXT NOT NULL DEFAULT '博士',
    chapter_ids_json TEXT NOT NULL,
    total_lines      INTEGER NOT NULL DEFAULT 0,
    completed_lines  INTEGER NOT NULL DEFAULT 0,
    failed_lines     INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL,
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_pack_lines (
    pack_id         TEXT NOT NULL REFERENCES voice_packs(pack_id) ON DELETE CASCADE,
    seq_global      INTEGER NOT NULL,
    line_uid        TEXT NOT NULL REFERENCES dialogue_lines(line_uid) ON DELETE CASCADE,
    chapter_id      TEXT NOT NULL,
    speaker_label   TEXT NOT NULL DEFAULT '',
    spoken_text     TEXT NOT NULL,
    match_text      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    audio_sha256    TEXT REFERENCES audio_assets(sha256) ON DELETE SET NULL,
    error_message   TEXT NOT NULL DEFAULT '',
    updated_at      INTEGER NOT NULL,
    PRIMARY KEY (pack_id, seq_global)
);
CREATE INDEX IF NOT EXISTS idx_pack_lines_status ON voice_pack_lines(pack_id, status);

CREATE TABLE IF NOT EXISTS tasks (
    task_id         TEXT PRIMARY KEY,
    task_type       TEXT NOT NULL,
    title           TEXT NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 100,
    status          TEXT NOT NULL DEFAULT 'queued',
    progress_done   INTEGER NOT NULL DEFAULT 0,
    progress_total  INTEGER NOT NULL DEFAULT 0,
    current_step    TEXT NOT NULL DEFAULT '',
    payload_json    TEXT NOT NULL,
    result_ref_id   TEXT NOT NULL DEFAULT '',
    error_summary   TEXT NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL,
    started_at      INTEGER,
    finished_at     INTEGER
);

CREATE TABLE IF NOT EXISTS app_settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    updated_at      INTEGER NOT NULL
);
