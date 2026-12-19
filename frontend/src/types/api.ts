export interface StoryCollection {
  collection_id: string;
  source_type: 'prts' | 'custom';
  category: 'maintheme' | 'sidestory' | 'storyset' | 'custom';
  event_code: string;
  title: string;
  chapter_count: number;
  downloaded_count: number;
  total_lines: number;
  sort_order: number;
  updated_at: number;
  quick_packs?: number;
  immersive_packs?: number;
}

export interface StoryChapter {
  chapter_id: string;
  collection_id: string;
  story_code: string;
  story_name: string;
  phase_tag: string;
  prts_page: string;
  sort_order: number;
  is_downloaded: number;
  speakable_count: number;
  downloaded_at: number | null;
}

export interface DialogueLineItem {
  line_uid: string;
  seq: number;
  line_type: string;
  speaker_raw: string;
  speaker_key: string;
  speaker_label: string;
  raw_text: string;
  display_text: string;
}

export interface EngineParamSchema {
  key: string;
  label: string;
  type: 'select' | 'slider' | 'text' | 'boolean';
  default: unknown;
  min?: number;
  max?: number;
  step?: number;
  options?: { value: string; label: string }[];
}

export interface EngineDescriptor {
  engine_id: string;
  label: string;
  description: string;
  capabilities: {
    supports_quick: boolean;
    supports_immersive_clone: boolean;
    requires_gpu_sidecar: boolean;
    requires_network: boolean;
  };
  parameter_schema: EngineParamSchema[];
}

export interface OperatorItem {
  operator_id: string;
  name_zh: string;
  name_ja: string;
  name_en: string;
  real_names: string[];
  profession: string;
  branch: string;
  rarity: number;
  position: string;
  gender: string;
  obtain_method: string;
  tags: string[];
  sort_id: number;
  preferred_pair_id: string;
  resources: {
    zh_audio: 'cached' | 'remote' | 'missing' | 'unchecked';
    ja_audio: 'cached' | 'remote' | 'missing' | 'unchecked';
    zh_text: 'cached' | 'missing' | 'unchecked';
    ja_text: 'cached' | 'missing' | 'unchecked';
  };
}

export interface OperatorVoicePair {
  pair_id: string;
  voice_index: number;
  title: string;
  langs: Record<
    string,
    {
      record_id: string;
      remote_url: string;
      transcript: string;
      fetch_status: string;
      audio_sha256: string;
      audio_url: string;
    }
  >;
}

export interface CustomVoiceItem {
  voice_id: string;
  display_name: string;
  lang: string;
  transcript: string;
  audio_sha256: string;
  audio_url: string;
  notes: string;
  created_at: number;
}

export interface GlobalAliasItem {
  speaker_key: string;
  speaker_label: string;
  target_kind: 'operator' | 'custom_voice';
  target_id: string;
  preferred_lang: 'ja' | 'zh-CN';
  clone_method: 'audio_only' | 'audio_text';
  updated_at: number;
}

export interface CastBinding {
  project_id: string;
  speaker_key: string;
  speaker_label: string;
  line_count: number;
  sample_text: string;
  match_source: 'auto_exact' | 'global_alias' | 'manual' | 'ambiguous' | 'unassigned' | 'narrator';
  target_kind: string;
  target_id: string;
  target_name: string;
  override_pair_id: string;
  requested_lang: 'ja' | 'zh-CN';
  clone_method: 'audio_only' | 'audio_text';
  effective_lang: string;
  fallback_reason: string;
  resolved_audio_sha256: string | null;
  resolved_transcript: string;
}

export interface CastProject {
  project_id: string;
  collection_id: string;
  collection_title: string;
  collection_category: string;
  name: string;
  chapter_ids: string[];
  engine_id: string;
  engine_options: Record<string, unknown>;
  default_lang: 'ja' | 'zh-CN';
  default_clone_method: 'audio_only' | 'audio_text';
  narrator_target_kind: string;
  narrator_target_id: string;
  total_speakers: number;
  assigned_speakers: number;
  total_lines: number;
  updated_at: number;
  bindings?: CastBinding[];
}

export interface TaskItem {
  task_id: string;
  task_type: 'story_download' | 'voice_bank_prefetch' | 'pack_synthesis';
  title: string;
  priority: number;
  status: 'queued' | 'running' | 'paused' | 'completed' | 'partial' | 'failed' | 'cancelled';
  progress_done: number;
  progress_total: number;
  current_step: string;
  result_ref_id: string;
  error_summary: string;
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  deleted?: boolean;
}

export interface DetectedGpuItem {
  name: string;
  vendor: 'nvidia' | 'amd' | 'intel' | 'apple' | 'other' | string;
  vendor_id?: number;
  device_id?: number;
  vram_mb: number;
  is_discrete: boolean;
}

export interface ComputeStatus {
  state: 'idle' | 'loading' | 'ready' | 'busy' | 'unloading';
  loaded_model: string;
  backend: string;
  vram_used_mb: number;
  vram_total_mb: number;
  cached_prompts: number;
  max_cached_prompts?: number;
  disk_cached_prompts?: number;
  attn_implementation?: string;
  diagnostics: {
    detected_backend: string;
    configured_backend?: 'auto' | 'cuda' | 'rocm' | 'mps' | 'cpu' | string;
    effective_backend?: 'cuda' | 'rocm' | 'mps' | 'cpu' | string;
    detected_gpus?: DetectedGpuItem[];
    cuda_runtime_ready: boolean;
    cuda_python_path: string;
    rocm_runtime_ready: boolean;
    rocm_python_path: string;
    mps_runtime_ready?: boolean;
    mps_python_path?: string;
    models_dir: string;
    model_06b_ready: boolean;
    model_17b_ready: boolean;
    tokenizer_ready: boolean;
  };
}

export interface VoicePackItem {
  pack_id: string;
  collection_id: string;
  cast_project_id: string | null;
  title: string;
  mode: 'quick' | 'immersive';
  engine_id: string;
  voice_summary: string;
  nickname_used: string;
  chapter_ids: string[];
  total_lines: number;
  completed_lines: number;
  failed_lines: number;
  status: string;
  size_bytes?: number;
  in_use_by_task?: boolean;
  updated_at: number;
}

export interface VoicePackLineItem {
  seq_global: number;
  chapter_id: string;
  speaker_label: string;
  spoken_text: string;
  match_text: string;
  audio_sha256: string;
  audio_url: string;
  status: string;
  is_decision_point?: boolean;
  error_message?: string;
}

export interface TheaterCatalogChapter {
  chapter_id: string;
  collection_id: string;
  story_code: string;
  story_name: string;
  phase_tag: string;
  prts_page: string;
  sort_order: number;
  is_downloaded: number;
  speakable_count: number;
  has_wikitext: number;
  voice_pack_count?: number;
  voice_packs?: TheaterCatalogPack[];
}

export interface TheaterCatalogPack {
  pack_id: string;
  collection_id: string;
  title: string;
  mode: 'quick' | 'immersive';
  engine_id: string;
  voice_summary?: string;
  completed_lines: number;
  total_lines: number;
  status: string;
  updated_at: number;
  chapter_completed_lines?: number;
}

export interface TheaterCatalogCollection {
  collection_id: string;
  source_type: 'prts' | 'custom';
  category: string;
  title: string;
  chapter_count: number;
  downloaded_count: number;
  voiced_chapter_count?: number;
  total_lines: number;
  chapters: TheaterCatalogChapter[];
  voice_packs: TheaterCatalogPack[];
}

export interface TheaterImageTween {
  id?: number;
  x_from: number;
  x_to: number;
  y_from: number;
  y_to: number;
  x_scale_from: number;
  x_scale_to: number;
  y_scale_from: number;
  y_scale_to: number;
  duration: number;
}

export interface TheaterSpriteLayout {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface TheaterSlotMotion {
  x_from: number;
  y_from: number;
  x_to: number;
  y_to: number;
  a_from: number;
  a_to: number;
  duration: number;
  action: string;
}

export interface TheaterSlotSprite {
  char_key: string;
  url: string;
  focus: boolean;
  fadetime: number;
  layout?: TheaterSpriteLayout | null;
  offset_x?: number;
  offset_y?: number;
  alpha?: number;
}

export interface TheaterBgmCue {
  key: string;
  intro_url: string;
  loop_url: string;
  volume: number;
  crossfade: number;
}

export interface TheaterSfxCue {
  key: string;
  url: string;
  volume: number;
  delay: number;
}

export interface TheaterBackdropLayer {
  key: string;
  url: string;
  fadetime: number;
  x?: number;
  y?: number;
  x_scale?: number;
  y_scale?: number;
  tween?: TheaterImageTween | null;
}

export interface TheaterSceneSnapshot {
  background: TheaterBackdropLayer | null;
  cg: TheaterBackdropLayer | null;
  slots: Partial<Record<'left' | 'center' | 'right', TheaterSlotSprite>>;
  slot_motions?: Partial<Record<'left' | 'center' | 'right', TheaterSlotMotion>>;
  blocker: { r: number; g: number; b: number; a: number; afrom?: number | null; fadetime: number } | null;
  blocker_fadeout?: { r: number; g: number; b: number; afrom: number; fadetime: number } | null;
  camera_shake: { duration: number; xstrength: number; ystrength: number; vibrato: number } | null;
  camera_effect?: { grayscale: number; blur: number; fadetime: number } | null;
  curtains?: Partial<Record<'top' | 'bottom' | 'left' | 'right', { fill: number; fill_from: number; fadetime: number }>>;
  bgm: TheaterBgmCue | null;
  sfx: TheaterSfxCue[];
}

export interface TheaterTimelineStep {
  step_index: number;
  step_type: 'dialogue' | 'narration' | 'subtitle' | 'decision' | 'stage_effect';
  speaker: string;
  text: string;
  line_uid: string | null;
  predicate_refs: string[];
  options: { label: string; value: string }[] | null;
  scene: TheaterSceneSnapshot;
  voice: {
    url: string;
    source: string;
    pack_id: string;
    speaker_matched: string;
    duration_ms: number | null;
  };
}

export interface TheaterTimelineResponse {
  chapter: {
    chapter_id: string;
    collection_id: string;
    story_code: string;
    story_name: string;
    phase_tag: string;
    sort_order: number;
    has_avg_visuals: boolean;
  };
  collection: {
    collection_id: string;
    source_type: string;
    category: string;
    title: string;
  };
  prev_chapter_id: string | null;
  next_chapter_id: string | null;
  pack_id_resolved: string;
  available_packs: TheaterCatalogPack[];
  voice_coverage: {
    voiced: number;
    total: number;
    ratio: number;
  };
  media_cache_status?: {
    cached: number;
    total: number;
    all_cached: boolean;
  };
  preload_media_urls: string[];
  steps: TheaterTimelineStep[];
}

export interface AppSettings {
  doctor_nickname: string;
  theme: 'dark' | 'light';
  default_engine_id: string;
  default_gpu_backend: 'auto' | 'cuda' | 'rocm' | 'mps' | 'cpu';
  vram_idle_unload_minutes: number;
  prompt_disk_cache_enabled?: boolean;
  prompt_disk_cache_max_mb?: number;
  qwen_batch_enabled?: boolean;
  qwen_batch_size?: number;
  playback_rate: number;
  playback_volume: number;
  theater_bgm_volume: number;
  theater_sfx_volume: number;
  theater_auto_play: boolean;
  theater_auto_delay_ms: number;
  theater_auto_no_voice_base_ms: number;
  theater_bgm_ducking: boolean;
  theater_fast_forward_rate: number;
  theater_typewriter?: boolean;
  custom_sidebar_image: string;
  sidebar_image_fit?: 'contain' | 'cover';
  sidebar_image_height?: number;
  sidebar_image_opacity?: number;
  sidebar_image_caption?: string;
}
