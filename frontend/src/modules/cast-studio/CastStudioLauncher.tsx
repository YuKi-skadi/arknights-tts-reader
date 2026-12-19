import { useCallback, useEffect, useMemo, useState, type ComponentType } from 'react';
import {
  ArrowRight,
  BookOpen,
  CheckSquare,
  Cpu,
  Globe,
  RefreshCw,
  Search,
  Sparkles,
  Square,
  Theater,
  Trash2,
  Users,
  Volume2,
} from 'lucide-react';
import { apiRequest } from '../../core/apiClient';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button } from '../../design-system/Primitives';
import { EngineSchemaForm } from '../../design-system/EngineSchemaForm';
import type {
  CastProject,
  CustomVoiceItem,
  OperatorItem,
  TheaterCatalogCollection,
  TheaterCatalogPack,
} from '../../types/api';

const CATEGORIES = [
  { key: 'all', label: '全部剧目' },
  { key: 'maintheme', label: '主题曲' },
  { key: 'sidestory', label: '别传 / 插曲' },
  { key: 'storyset', label: '故事集' },
  { key: 'custom', label: '本地文本' },
] as const;

type GenMode = 'windows-sapi' | 'edge-tts' | 'qwen3-tts-0.6b' | 'qwen3-tts-1.7b' | 'immersive';

const GEN_MODES: {
  key: GenMode;
  label: string;
  desc: string;
  icon: ComponentType<{ className?: string }>;
  tone: string;
}[] = [
  {
    key: 'windows-sapi',
    label: 'Windows 自带',
    desc: '本机离线系统语音，零显存',
    icon: Volume2,
    tone: 'neutral',
  },
  {
    key: 'edge-tts',
    label: 'Edge-TTS',
    desc: '在线微软神经语音，极速生成',
    icon: Globe,
    tone: 'cyan',
  },
  {
    key: 'qwen3-tts-0.6b',
    label: 'Qwen3 0.6B',
    desc: '单音色声音克隆 · 省显存',
    icon: Cpu,
    tone: 'amber',
  },
  {
    key: 'qwen3-tts-1.7b',
    label: 'Qwen3 1.7B',
    desc: '单音色声音克隆 · 高表现力',
    icon: Cpu,
    tone: 'amber',
  },
  {
    key: 'immersive',
    label: '角色音色库配音',
    desc: '多角色沉浸分声 · 逐人绑定音色',
    icon: Users,
    tone: 'purple',
  },
];

function packTypeLabel(pack: TheaterCatalogPack): string {
  if (pack.mode === 'immersive') {
    const tag = pack.engine_id === 'qwen3-tts-1.7b' ? '1.7B' : '0.6B';
    return `多角色 · ${tag}`;
  }
  switch (pack.engine_id) {
    case 'windows-sapi':
      return 'Windows 自带';
    case 'edge-tts':
      return 'Edge-TTS';
    case 'qwen3-tts-0.6b':
      return 'Qwen3 0.6B';
    case 'qwen3-tts-1.7b':
      return 'Qwen3 1.7B';
    default:
      return pack.engine_id;
  }
}

interface CastStudioLauncherProps {
  projects: CastProject[];
  customVoices: CustomVoiceItem[];
  onRefreshProjects: () => Promise<void>;
  onOpenProject: (projectId: string) => void;
  onDeleteProject: (projectId: string, name: string) => void;
  onGoToStoryHub: () => void;
}

export function CastStudioLauncher({
  projects,
  customVoices,
  onRefreshProjects,
  onOpenProject,
  onDeleteProject,
  onGoToStoryHub,
}: CastStudioLauncherProps) {
  const engines = useAppStore((s) => s.engines);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const pushToast = useAppStore((s) => s.pushToast);

  const [tab, setTab] = useState<'chapters' | 'projects'>('chapters');
  const [catalog, setCatalog] = useState<TheaterCatalogCollection[]>([]);
  const [loading, setLoading] = useState(false);
  const [category, setCategory] = useState<string>('all');
  const [query, setQuery] = useState('');
  const [selectedColId, setSelectedColId] = useState<string>('');
  const [checkedChapterIds, setCheckedChapterIds] = useState<Set<string>>(new Set());

  // Generation mode & options
  const [genMode, setGenMode] = useState<GenMode>('edge-tts');
  const [engineOptions, setEngineOptions] = useState<Record<string, unknown>>({});
  const [cloneKind, setCloneKind] = useState<'operator' | 'custom_voice'>('operator');
  const [cloneId, setCloneId] = useState('');
  const [cloneLang, setCloneLang] = useState<'ja' | 'zh-CN'>('ja');
  const [opSearch, setOpSearch] = useState('');
  const [opCandidates, setOpCandidates] = useState<OperatorItem[]>([]);
  const [immersiveEngine, setImmersiveEngine] = useState<'qwen3-tts-0.6b' | 'qwen3-tts-1.7b'>('qwen3-tts-0.6b');
  const [submitting, setSubmitting] = useState(false);

  const loadCatalog = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiRequest<{ items: TheaterCatalogCollection[] }>(
        '/api/v1/theater/catalog?voiced_only=false&downloaded_only=true',
      );
      setCatalog(res.items);
      setSelectedColId((prev) => {
        if (prev && res.items.some((c) => c.collection_id === prev)) return prev;
        return res.items[0]?.collection_id || '';
      });
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    loadCatalog();
  }, [loadCatalog]);

  const handleRefreshAll = async () => {
    await Promise.all([loadCatalog(), onRefreshProjects().catch(() => {})]);
    pushToast('已刷新已下载章节与配音工程', 'info');
  };

  // Sync default engine options when switching quick engine or engines list loads
  const activeEngine = useMemo(
    () => (genMode === 'immersive' ? undefined : engines.find((e) => e.engine_id === genMode)),
    [engines, genMode],
  );

  useEffect(() => {
    if (!activeEngine) return;
    const defaults: Record<string, unknown> = {};
    activeEngine.parameter_schema.forEach((f) => {
      defaults[f.key] = f.default;
    });
    setEngineOptions(defaults);
  }, [activeEngine]);

  // Operator search for single-voice Qwen3 clone
  useEffect(() => {
    if (genMode !== 'qwen3-tts-0.6b' && genMode !== 'qwen3-tts-1.7b') return;
    if (cloneKind !== 'operator') return;
    const t = window.setTimeout(() => {
      apiRequest<{ items: OperatorItem[] }>(
        `/api/v1/voice-bank/operators?q=${encodeURIComponent(opSearch)}&page_size=25`,
      )
        .then((r) => setOpCandidates(r.items))
        .catch(() => {});
    }, 150);
    return () => window.clearTimeout(t);
  }, [genMode, cloneKind, opSearch]);

  const trimmedQuery = query.trim().toLowerCase();

  const filteredCollections = useMemo(() => {
    return catalog.filter((col) => {
      if (category !== 'all' && col.category !== category) return false;
      if (!trimmedQuery) return true;
      if (col.title.toLowerCase().includes(trimmedQuery)) return true;
      return col.chapters.some(
        (ch) =>
          ch.story_name.toLowerCase().includes(trimmedQuery) ||
          ch.story_code.toLowerCase().includes(trimmedQuery) ||
          ch.phase_tag.toLowerCase().includes(trimmedQuery),
      );
    });
  }, [catalog, category, trimmedQuery]);

  const activeCollection = useMemo(() => {
    if (filteredCollections.length === 0) return null;
    return filteredCollections.find((c) => c.collection_id === selectedColId) || filteredCollections[0];
  }, [filteredCollections, selectedColId]);

  const visibleChapters = useMemo(() => {
    if (!activeCollection) return [];
    if (!trimmedQuery || activeCollection.title.toLowerCase().includes(trimmedQuery)) {
      return activeCollection.chapters;
    }
    return activeCollection.chapters.filter(
      (ch) =>
        ch.story_name.toLowerCase().includes(trimmedQuery) ||
        ch.story_code.toLowerCase().includes(trimmedQuery) ||
        ch.phase_tag.toLowerCase().includes(trimmedQuery),
    );
  }, [activeCollection, trimmedQuery]);

  // Keep checkedChapterIds scoped to activeCollection
  useEffect(() => {
    if (!activeCollection) {
      setCheckedChapterIds(new Set());
      return;
    }
    setCheckedChapterIds((prev) => {
      const valid = new Set(activeCollection.chapters.map((c) => c.chapter_id));
      const kept = Array.from(prev).filter((id) => valid.has(id));
      if (kept.length > 0) return new Set(kept);
      return activeCollection.chapters[0] ? new Set([activeCollection.chapters[0].chapter_id]) : new Set();
    });
  }, [activeCollection]);

  const checkedChapters = useMemo(() => {
    if (!activeCollection) return [];
    return activeCollection.chapters.filter((c) => checkedChapterIds.has(c.chapter_id));
  }, [activeCollection, checkedChapterIds]);

  const totalSelectedLines = useMemo(
    () => checkedChapters.reduce((sum, c) => sum + (c.speakable_count || 0), 0),
    [checkedChapters],
  );

  // Aggregate unique existing packs across checked chapters
  const existingPacks = useMemo(() => {
    const map = new Map<string, TheaterCatalogPack>();
    for (const ch of checkedChapters) {
      for (const p of ch.voice_packs || []) {
        if (!map.has(p.pack_id)) map.set(p.pack_id, p);
      }
    }
    return Array.from(map.values());
  }, [checkedChapters]);

  const handleSubmitQuick = async () => {
    if (!activeCollection || checkedChapters.length === 0) {
      pushToast('请先勾选至少一个已下载章节', 'error');
      return;
    }
    if (!activeEngine) {
      pushToast('未找到对应的语音引擎，请刷新后重试', 'error');
      return;
    }
    const needsClone = activeEngine.capabilities.requires_gpu_sidecar;
    if (needsClone && !cloneId) {
      pushToast('请先选择一名干员或自定义样本作为克隆参考音', 'error');
      return;
    }
    setSubmitting(true);
    try {
      await apiRequest('/api/v1/packs/quick-synthesize', {
        method: 'POST',
        body: JSON.stringify({
          collection_id: activeCollection.collection_id,
          chapter_ids: checkedChapters.map((c) => c.chapter_id),
          engine_id: activeEngine.engine_id,
          engine_options: engineOptions,
          voice_source: needsClone
            ? { kind: cloneKind, id: cloneId, lang: cloneLang }
            : { kind: 'preset', id: String(engineOptions.voice || '') },
        }),
      });
      setTaskDrawerOpen(true);
      pushToast('已加入合成队列，请在任务中心点击「开始队列」统一执行', 'success');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleCreateImmersive = async () => {
    if (!activeCollection || checkedChapters.length === 0) {
      pushToast('请先勾选至少一个已下载章节', 'error');
      return;
    }
    setSubmitting(true);
    try {
      const chIds = checkedChapters.map((c) => c.chapter_id);
      const name =
        checkedChapters.length === 1
          ? `${checkedChapters[0].story_name}${checkedChapters[0].phase_tag ? ` (${checkedChapters[0].phase_tag})` : ''}`
          : `${activeCollection.title} · ${checkedChapters.length}章`;
      const proj = await apiRequest<{ project_id: string }>('/api/v1/cast-studio/projects', {
        method: 'POST',
        body: JSON.stringify({
          collection_id: activeCollection.collection_id,
          chapter_ids: chIds,
          name,
          engine_id: immersiveEngine,
        }),
      });
      await onRefreshProjects().catch(() => {});
      pushToast('已创建配音工程并自动匹配角色称呼', 'success');
      onOpenProject(proj.project_id);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const filteredProjects = projects.filter(
    (p) =>
      !trimmedQuery ||
      p.name.toLowerCase().includes(trimmedQuery) ||
      p.collection_title.toLowerCase().includes(trimmedQuery),
  );

  const toggleChapter = (chapterId: string) => {
    setCheckedChapterIds((prev) => {
      const next = new Set(prev);
      if (next.has(chapterId)) next.delete(chapterId);
      else next.add(chapterId);
      return next;
    });
  };

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle bg-surface1/60 px-5 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <div>
            <h2 className="text-sm font-bold text-txtPrimary">剧目配音台</h2>
            <p className="text-[11px] text-txtMuted">选择已下载章节，按需叠加生成多种类型的语音包</p>
          </div>
          <div className="flex items-center gap-1 rounded border border-subtle bg-surface2 p-0.5 text-xs">
            <button
              onClick={() => setTab('chapters')}
              className={`rounded px-2.5 py-1 font-medium transition ${
                tab === 'chapters'
                  ? 'bg-amber-500 text-slate-950'
                  : 'text-txtMuted hover:text-txtPrimary'
              }`}
            >
              已下载章节配音
            </button>
            <button
              onClick={() => setTab('projects')}
              className={`rounded px-2.5 py-1 font-medium transition ${
                tab === 'projects'
                  ? 'bg-amber-500 text-slate-950'
                  : 'text-txtMuted hover:text-txtPrimary'
              }`}
            >
              已有沉浸工程 ({projects.length})
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-txtMuted" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={tab === 'chapters' ? '搜索剧目或章节…' : '搜索配音工程…'}
              className="w-48 rounded border border-subtle bg-surface2 py-1.5 pl-8 pr-2.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
            />
          </div>
          <Button size="sm" variant="secondary" disabled={loading} onClick={handleRefreshAll}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            刷新
          </Button>
        </div>
      </div>

      {tab === 'projects' ? (
        <div className="flex-1 overflow-y-auto p-5">
          {filteredProjects.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center">
              <Theater className="mb-3 h-10 w-10 text-amber-500/70" />
              <h3 className="text-base font-bold text-txtPrimary">暂无多角色沉浸配音工程</h3>
              <p className="mt-1.5 max-w-md text-xs text-txtMuted">
                可在「已下载章节配音」中勾选章节并选择「角色音色库配音」创建新的多角色工程。
              </p>
              <Button className="mt-4" variant="primary" onClick={() => setTab('chapters')}>
                去选择已下载章节
              </Button>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-3">
              {filteredProjects.map((p) => {
                const ratio = p.total_speakers > 0 ? Math.round((p.assigned_speakers / p.total_speakers) * 100) : 0;
                return (
                  <div
                    key={p.project_id}
                    onClick={() => onOpenProject(p.project_id)}
                    className="rhodes-card group flex cursor-pointer flex-col justify-between p-4 transition hover:border-amber-500"
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="text-sm font-bold text-txtPrimary group-hover:text-amber-700 dark:group-hover:text-amber-400">
                          {p.name}
                        </h3>
                        <Badge tone="cyan">{p.engine_id === 'qwen3-tts-1.7b' ? 'Qwen3 1.7B' : 'Qwen3 0.6B'}</Badge>
                      </div>
                      <p className="mt-1 text-xs text-txtMuted">
                        剧目：{p.collection_title} · {p.chapter_ids.length} 章节 · {p.total_lines} 句台词
                      </p>
                      <div className="mt-3">
                        <div className="mb-1 flex items-center justify-between text-[11px] text-txtMuted tabular-nums">
                          <span>角色绑定进度</span>
                          <span className="font-mono font-semibold text-txtPrimary">
                            {p.assigned_speakers} / {p.total_speakers} ({ratio}%)
                          </span>
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface2">
                          <div className="h-full bg-amber-500 transition-all" style={{ width: `${ratio}%` }} />
                        </div>
                      </div>
                    </div>

                    <div className="mt-4 flex items-center justify-between border-t border-subtle pt-3">
                      <Button
                        size="xs"
                        variant="ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteProject(p.project_id, p.name);
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-red-500" /> 移除
                      </Button>
                      <span className="inline-flex items-center gap-1 text-xs font-semibold text-amber-700 dark:text-amber-400">
                        进入配音工作台 <ArrowRight className="h-3.5 w-3.5" />
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          {/* Category Filter Strip */}
          <div className="flex items-center gap-1.5 border-b border-subtle bg-canvas/30 px-5 py-2">
            {CATEGORIES.map((c) => (
              <button
                key={c.key}
                onClick={() => setCategory(c.key)}
                className={`rounded px-2.5 py-1 text-xs font-medium transition ${
                  category === c.key
                    ? 'bg-amber-100 text-amber-900 border border-amber-400 dark:bg-amber-500/15 dark:text-amber-400 dark:border-amber-500/40'
                    : 'text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
                }`}
              >
                {c.label}
              </button>
            ))}
          </div>

          {catalog.length === 0 && !loading ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <BookOpen className="mb-3 h-10 w-10 text-amber-500/70" />
              <h3 className="text-base font-bold text-txtPrimary">暂无已下载的章节</h3>
              <p className="mt-1.5 max-w-md text-xs text-txtMuted">
                请先前往「剧目书架」下载《明日方舟》剧情章节或导入本地文本，下载完成后点击本页右上角「刷新」即可开始配音。
              </p>
              <Button className="mt-4" variant="primary" onClick={onGoToStoryHub}>
                前往剧目书架下载
              </Button>
            </div>
          ) : (
            <div className="grid min-h-0 flex-1 grid-cols-12 overflow-hidden">
              {/* Column 1: Downloaded Collections */}
              <div className="col-span-3 flex min-h-0 flex-col border-r border-subtle bg-canvas/40">
                <div className="border-b border-subtle px-3 py-2 text-[11px] font-semibold text-txtMuted">
                  已下载剧目 ({filteredCollections.length})
                </div>
                <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
                  {filteredCollections.map((col) => {
                    const selected = activeCollection?.collection_id === col.collection_id;
                    const voicedCnt = col.voiced_chapter_count ?? 0;
                    return (
                      <button
                        key={col.collection_id}
                        onClick={() => setSelectedColId(col.collection_id)}
                        className={`w-full rounded-md border p-2.5 text-left transition ${
                          selected
                            ? 'border-amber-500/70 bg-amber-500/10'
                            : 'border-subtle bg-surface1 hover:border-amber-500/40'
                        }`}
                      >
                        <div className="truncate text-xs font-semibold text-txtPrimary">{col.title}</div>
                        <div className="mt-1.5 flex items-center justify-between text-[11px] text-txtMuted">
                          <span>{col.chapters.length} 章已下载</span>
                          {voicedCnt > 0 && <Badge tone="green">{voicedCnt} 章有配音</Badge>}
                        </div>
                      </button>
                    );
                  })}
                  {filteredCollections.length === 0 && (
                    <div className="p-4 text-center text-xs text-txtMuted">无匹配剧目</div>
                  )}
                </div>
              </div>

              {/* Column 2: Downloaded Chapters */}
              <div className="col-span-4 flex min-h-0 flex-col border-r border-subtle bg-surface1/40">
                <div className="flex items-center justify-between border-b border-subtle px-3 py-2 text-[11px]">
                  <span className="font-semibold text-txtPrimary">
                    已下载章节 ({visibleChapters.length})
                  </span>
                  <div className="flex gap-2">
                    <button
                      onClick={() => setCheckedChapterIds(new Set(visibleChapters.map((c) => c.chapter_id)))}
                      className="text-amber-700 hover:underline dark:text-amber-400"
                    >
                      全选
                    </button>
                    <button
                      onClick={() => setCheckedChapterIds(new Set())}
                      className="text-txtMuted hover:underline"
                    >
                      清空
                    </button>
                  </div>
                </div>
                <div className="flex-1 overflow-y-auto divide-y divide-subtle/60">
                  {visibleChapters.map((ch) => {
                    const checked = checkedChapterIds.has(ch.chapter_id);
                    const packCount = ch.voice_pack_count ?? ch.voice_packs?.length ?? 0;
                    return (
                      <div
                        key={ch.chapter_id}
                        onClick={() => toggleChapter(ch.chapter_id)}
                        className={`flex cursor-pointer items-start gap-2.5 px-3 py-2.5 text-xs transition ${
                          checked ? 'bg-amber-500/10' : 'hover:bg-surface2/60'
                        }`}
                      >
                        <div className="mt-0.5 shrink-0 text-amber-500">
                          {checked ? (
                            <CheckSquare className="h-3.5 w-3.5" />
                          ) : (
                            <Square className="h-3.5 w-3.5 text-txtMuted" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate font-medium text-txtPrimary">{ch.story_name}</span>
                            {ch.phase_tag && <Badge tone="neutral">{ch.phase_tag}</Badge>}
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-txtMuted">
                            <span>{ch.speakable_count} 句</span>
                            {packCount > 0 ? (
                              <Badge tone="green">🎙️ {packCount} 种语音包</Badge>
                            ) : (
                              <Badge tone="neutral">未配音</Badge>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                  {visibleChapters.length === 0 && (
                    <div className="p-6 text-center text-xs text-txtMuted">该剧目暂无匹配的已下载章节</div>
                  )}
                </div>
              </div>

              {/* Column 3: Voice Generation Panel */}
              <div className="col-span-5 flex min-h-0 flex-col bg-canvas/20">
                <div className="flex-1 overflow-y-auto p-4 space-y-4">
                  {/* Selection Summary */}
                  <div className="rhodes-card p-3.5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-txtPrimary">
                        已勾选 {checkedChapters.length} 个章节 · {totalSelectedLines} 句台词
                      </span>
                      {activeCollection && (
                        <span className="truncate max-w-[180px] text-[11px] text-txtMuted">
                          {activeCollection.title}
                        </span>
                      )}
                    </div>
                    {existingPacks.length > 0 ? (
                      <div className="mt-2.5 border-t border-subtle pt-2">
                        <div className="mb-1.5 text-[11px] text-txtMuted">
                          所选章节已有语音包（可继续叠加生成其他类型，互不覆盖）：
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {existingPacks.map((p) => (
                            <Badge key={p.pack_id} tone={p.mode === 'immersive' ? 'purple' : 'cyan'}>
                              {packTypeLabel(p)}
                              {(() => {
                                const rest = p.voice_summary?.split('·').slice(1).join('·').trim();
                                return rest ? ` · ${rest}` : '';
                              })()}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    ) : (
                      <p className="mt-1.5 text-[11px] text-txtMuted">
                        所选章节尚未生成语音包。同一章节可多次生成不同类型，并在剧情剧场中自由切换。
                      </p>
                    )}
                  </div>

                  {/* 5 Generation Modes */}
                  <div>
                    <span className="mb-2 block text-xs font-semibold text-txtPrimary">1. 选择生成类型</span>
                    <div className="grid grid-cols-2 gap-2">
                      {GEN_MODES.map((m) => {
                        const Icon = m.icon;
                        const active = genMode === m.key;
                        return (
                          <button
                            key={m.key}
                            onClick={() => setGenMode(m.key)}
                            className={`flex items-start gap-2 rounded-md border p-2.5 text-left transition ${
                              m.key === 'immersive' ? 'col-span-2' : ''
                            } ${
                              active
                                ? 'border-amber-500 bg-amber-500/10'
                                : 'border-subtle bg-surface1 hover:border-amber-500/40'
                            }`}
                          >
                            <Icon
                              className={`mt-0.5 h-4 w-4 shrink-0 ${
                                active ? 'text-amber-500' : 'text-txtMuted'
                              }`}
                            />
                            <div className="min-w-0">
                              <div className="text-xs font-semibold text-txtPrimary">{m.label}</div>
                              <div className="text-[11px] text-txtMuted">{m.desc}</div>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {/* Mode-specific Configuration */}
                  {genMode === 'immersive' ? (
                    <div className="rounded-md border border-purple-400/40 bg-purple-500/5 p-3.5 space-y-2.5">
                      <div className="text-xs font-semibold text-txtPrimary">2. 多角色沉浸配音模型</div>
                      <p className="text-[11px] text-txtMuted">
                        创建配音工程后将自动扫描所选章节的全部说话人并匹配干员音色库，你可在工作台中微调每个角色的音色与试听后再入队。
                      </p>
                      <select
                        value={immersiveEngine}
                        onChange={(e) => setImmersiveEngine(e.target.value as 'qwen3-tts-0.6b' | 'qwen3-tts-1.7b')}
                        className="w-full rounded border border-subtle bg-surface1 px-2.5 py-2 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
                      >
                        <option value="qwen3-tts-0.6b">Qwen3-TTS 0.6B（省显存）</option>
                        <option value="qwen3-tts-1.7b">Qwen3-TTS 1.7B（高表现力）</option>
                      </select>
                    </div>
                  ) : (
                    <>
                      <div className="rounded-md border border-subtle bg-surface1/70 p-3.5">
                        <span className="mb-2 block text-xs font-semibold text-txtPrimary">2. 引擎参数</span>
                        <EngineSchemaForm engine={activeEngine} values={engineOptions} onChange={setEngineOptions} />
                      </div>

                      {activeEngine?.capabilities.requires_gpu_sidecar && (
                        <div className="rounded-md border border-sky-300 bg-sky-50/80 p-3.5 space-y-2.5 dark:border-cyan-500/30 dark:bg-cyan-950/20">
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-semibold text-sky-900 dark:text-cyan-300">
                              3. 单角色声音克隆参考源
                            </span>
                            <div className="flex gap-1 text-[11px]">
                              <button
                                onClick={() => setCloneKind('operator')}
                                className={`rounded px-2 py-0.5 ${
                                  cloneKind === 'operator'
                                    ? 'bg-sky-600 font-semibold text-white dark:bg-cyan-500 dark:text-slate-950'
                                    : 'bg-surface2 text-txtMuted'
                                }`}
                              >
                                PRTS 干员
                              </button>
                              <button
                                onClick={() => setCloneKind('custom_voice')}
                                className={`rounded px-2 py-0.5 ${
                                  cloneKind === 'custom_voice'
                                    ? 'bg-sky-600 font-semibold text-white dark:bg-cyan-500 dark:text-slate-950'
                                    : 'bg-surface2 text-txtMuted'
                                }`}
                              >
                                自定义样本
                              </button>
                            </div>
                          </div>
                          {cloneKind === 'operator' ? (
                            <>
                              <div className="flex gap-2">
                                <input
                                  value={opSearch}
                                  onChange={(e) => setOpSearch(e.target.value)}
                                  placeholder="搜索干员代号或真名…"
                                  className="flex-1 rounded border border-subtle bg-surface1 px-2.5 py-1.5 text-xs text-txtPrimary"
                                />
                                <select
                                  value={cloneLang}
                                  onChange={(e) => setCloneLang(e.target.value as 'ja' | 'zh-CN')}
                                  className="rounded border border-subtle bg-surface1 px-2.5 py-1.5 text-xs text-txtPrimary"
                                >
                                  <option value="ja">日语参考</option>
                                  <option value="zh-CN">中文参考</option>
                                </select>
                              </div>
                              <div className="max-h-36 overflow-y-auto divide-y divide-subtle/50 rounded border border-subtle bg-surface1">
                                {opCandidates.map((op) => (
                                  <button
                                    key={op.operator_id}
                                    onClick={() => setCloneId(op.operator_id)}
                                    className={`flex w-full items-center justify-between px-2.5 py-1.5 text-left text-xs ${
                                      cloneId === op.operator_id
                                        ? 'bg-sky-100 font-semibold text-sky-900 dark:bg-cyan-500/20 dark:text-cyan-200'
                                        : 'hover:bg-surface2'
                                    }`}
                                  >
                                    <span>{op.name_zh}</span>
                                    <span className="text-[11px] text-txtMuted">
                                      {op.profession} · ★{op.rarity}
                                    </span>
                                  </button>
                                ))}
                                {opCandidates.length === 0 && (
                                  <div className="p-3 text-center text-[11px] text-txtMuted">
                                    请先在「干员音色库」同步 PRTS 干员目录
                                  </div>
                                )}
                              </div>
                            </>
                          ) : (
                            <select
                              value={cloneId}
                              onChange={(e) => setCloneId(e.target.value)}
                              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-xs text-txtPrimary"
                            >
                              <option value="">-- 选择自定义参考样本 --</option>
                              {customVoices.map((cv) => (
                                <option key={cv.voice_id} value={cv.voice_id}>
                                  {cv.display_name} ({cv.lang})
                                </option>
                              ))}
                            </select>
                          )}
                        </div>
                      )}
                    </>
                  )}
                </div>

                {/* Sticky Footer Action */}
                <div className="border-t border-subtle bg-surface1/80 px-4 py-3 flex items-center justify-between">
                  <span className="text-xs text-txtMuted">
                    {checkedChapters.length > 0 ? `${checkedChapters.length} 章 · ${totalSelectedLines} 句` : '未选择章节'}
                  </span>
                  {genMode === 'immersive' ? (
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={submitting || checkedChapters.length === 0}
                      onClick={handleCreateImmersive}
                    >
                      <Theater className="h-3.5 w-3.5" />
                      {submitting ? '创建中…' : '创建并进入角色配音工作台'}
                    </Button>
                  ) : (
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={submitting || checkedChapters.length === 0}
                      onClick={handleSubmitQuick}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      {submitting ? '提交中…' : '加入合成队列'}
                    </Button>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
