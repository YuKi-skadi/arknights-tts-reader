import { useMemo, useState } from 'react';
import {
  BookOpen,
  CheckCircle2,
  Clapperboard,
  CloudDownload,
  Package,
  Play,
  RefreshCw,
  Search,
  Sparkles,
} from 'lucide-react';
import { Badge, Button } from '../../design-system/Primitives';
import type { TheaterCatalogCollection } from '../../types/api';

const CATEGORIES = [
  { key: 'all', label: '全部剧目' },
  { key: 'maintheme', label: '主题曲' },
  { key: 'sidestory', label: '别传 / 插曲' },
  { key: 'storyset', label: '故事集' },
  { key: 'custom', label: '本地文本' },
] as const;

const CATEGORY_LABEL: Record<string, string> = {
  maintheme: '主题曲',
  sidestory: '别传 / 插曲',
  storyset: '故事集',
  custom: '本地文本',
};

interface TheaterChapterPickerProps {
  catalog: TheaterCatalogCollection[];
  catalogLoaded: boolean;
  selectedCollectionId: string;
  onSelectCollection: (collectionId: string) => void;
  onEnterChapter: (chapterId: string, collectionId: string) => void;
  onPreloadCollection: (collectionId: string) => void;
  onRefresh: () => void | Promise<void>;
  onGoToCastStudio: () => void;
}

export function TheaterChapterPicker({
  catalog,
  catalogLoaded,
  selectedCollectionId,
  onSelectCollection,
  onEnterChapter,
  onPreloadCollection,
  onRefresh,
  onGoToCastStudio,
}: TheaterChapterPickerProps) {
  const [category, setCategory] = useState<string>('all');
  const [query, setQuery] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setRefreshing(false);
    }
  };

  const trimmedQuery = query.trim().toLowerCase();

  const filteredCollections = useMemo(() => {
    return catalog.filter((col) => {
      if (category !== 'all' && col.category !== category) {
        return false;
      }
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
    return (
      filteredCollections.find((c) => c.collection_id === selectedCollectionId) ||
      filteredCollections[0]
    );
  }, [filteredCollections, selectedCollectionId]);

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

  if (!catalogLoaded) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 bg-canvas text-xs text-txtMuted">
        <Sparkles className="h-5 w-5 animate-spin text-amber-400" />
        <span>正在加载剧情剧场目录…</span>
      </div>
    );
  }

  if (catalog.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 bg-canvas text-center text-txtMuted">
        <Clapperboard className="h-10 w-10 text-amber-400/70" />
        <p className="text-sm font-medium text-txtPrimary">暂无已配音的章节</p>
        <p className="text-xs">
          剧情剧场仅展示已生成语音包资源的章节。请先前往「剧目配音台」为已下载章节生成语音包。
        </p>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="secondary" disabled={refreshing} onClick={handleRefresh}>
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} /> 刷新
          </Button>
          <Button size="sm" variant="primary" onClick={onGoToCastStudio}>
            前往剧目配音台
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col overflow-hidden bg-canvas">
      {/* Top Filter & Search Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle bg-surface1/60 px-5 py-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {CATEGORIES.map((c) => (
            <button
              key={c.key}
              onClick={() => setCategory(c.key)}
              className={`rounded px-3 py-1.5 text-xs font-medium transition ${
                category === c.key
                  ? 'border border-amber-400 bg-amber-100 text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-400'
                  : 'text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
              }`}
            >
              {c.label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2.5">
          <span className="hidden text-[11px] text-txtMuted md:inline">
            仅展示有语音包的章节 · 进入章节后可切换多种配音
          </span>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-txtMuted" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索剧目或关卡代号…"
              className="w-52 rounded border border-subtle bg-surface2 py-1.5 pl-8 pr-2.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
            />
          </div>
          <Button size="sm" variant="secondary" disabled={refreshing} onClick={handleRefresh} title="刷新已配音章节列表">
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            刷新
          </Button>
        </div>
      </div>

      {/* Master-Detail Chapter Picker */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left Collection List */}
        <div className="w-[300px] shrink-0 space-y-2 overflow-y-auto border-r border-subtle bg-canvas/40 p-3">
          {filteredCollections.length === 0 ? (
            <div className="rounded border border-dashed border-subtle p-6 text-center text-xs text-txtMuted">
              <BookOpen className="mx-auto mb-2 h-6 w-6 opacity-40" />
              没有匹配的剧目或章节，请调整筛选条件。
            </div>
          ) : (
            filteredCollections.map((col) => {
              const selected = activeCollection?.collection_id === col.collection_id;
              return (
                <button
                  key={col.collection_id}
                  onClick={() => onSelectCollection(col.collection_id)}
                  className={`w-full rounded-md border p-3 text-left transition ${
                    selected
                      ? 'border-amber-500/70 bg-amber-500/10 shadow-sm'
                      : 'border-subtle bg-surface1/70 hover:border-amber-500/40 hover:bg-surface2/70'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="line-clamp-1 text-xs font-semibold text-txtPrimary">
                      {col.title}
                    </span>
                    <span className="shrink-0 text-[10px] text-txtMuted">
                      {CATEGORY_LABEL[col.category] || col.category}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <Badge tone="green">
                      <span className="font-mono tabular-nums">{col.chapters.length} 章有配音</span>
                    </Badge>
                    <span className="text-[10px] text-txtMuted font-mono tabular-nums">
                      共 {col.chapter_count} 章
                    </span>
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Right Chapter List */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
          {!activeCollection ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 text-xs text-txtMuted">
              <Clapperboard className="h-8 w-8 opacity-40" />
              <span>请在左侧选择一部剧目</span>
            </div>
          ) : (
            <>
              {/* Collection Header & Voice Pack Selector */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle bg-surface1/40 px-5 py-3.5">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="truncate text-sm font-semibold text-txtPrimary">
                      {activeCollection.title}
                    </h2>
                    <Badge tone="neutral">
                      {CATEGORY_LABEL[activeCollection.category] || activeCollection.category}
                    </Badge>
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-txtMuted tabular-nums">
                    {activeCollection.chapters.length} 节有配音（全卷 {activeCollection.chapter_count} 节）· 进入章节后可在顶部切换语音包
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {activeCollection.source_type === 'prts' && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => onPreloadCollection(activeCollection.collection_id)}
                      title="将整卷所有章节的立绘、背景与 BGM 一次性离线缓存在本地"
                    >
                      <Package className="h-3.5 w-3.5" /> 离线缓存本卷
                    </Button>
                  )}
                </div>
              </div>

              {/* Chapters List */}
              <div className="flex-1 overflow-y-auto px-5 py-4">
                {visibleChapters.length === 0 ? (
                  <div className="rounded border border-dashed border-subtle p-8 text-center text-xs text-txtMuted">
                    该剧目暂无匹配的章节。
                  </div>
                ) : (
                  <div className="space-y-2">
                    {visibleChapters.map((ch) => {
                      const downloaded = ch.is_downloaded === 1;
                      const hasAvg = activeCollection.source_type === 'prts' && ch.has_wikitext === 1;
                      const packCount = ch.voice_pack_count ?? ch.voice_packs?.length ?? 0;
                      return (
                        <div
                          key={ch.chapter_id}
                          onClick={() => onEnterChapter(ch.chapter_id, activeCollection.collection_id)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              onEnterChapter(ch.chapter_id, activeCollection.collection_id);
                            }
                          }}
                          className="group flex flex-wrap items-center justify-between gap-3 rounded-md border border-subtle bg-surface1/80 px-4 py-3 text-left transition hover:border-amber-500/65 hover:bg-surface2/80 focus:border-amber-500 focus:outline-none cursor-pointer"
                        >
                          <div className="flex min-w-0 flex-1 items-center gap-3">
                            {ch.story_code && ch.story_code !== ch.story_name && (
                              <span className="w-[88px] shrink-0 font-mono text-xs font-semibold text-amber-600 tabular-nums dark:text-amber-400">
                                {ch.story_code}
                              </span>
                            )}
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="truncate text-xs font-medium text-txtPrimary">
                                  {ch.story_name}
                                </span>
                                {ch.phase_tag && (
                                  <Badge tone="neutral">{ch.phase_tag}</Badge>
                                )}
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-txtMuted">
                                <Badge tone="cyan">
                                  <span className="font-mono tabular-nums">🎙️ {packCount} 种语音包</span>
                                </Badge>
                              </div>
                            </div>
                          </div>

                          <div className="flex shrink-0 items-center gap-2">
                            {downloaded ? (
                              <Badge tone="green">
                                <CheckCircle2 className="h-3 w-3" /> 已下载
                              </Badge>
                            ) : (
                              <Badge tone="neutral">
                                <CloudDownload className="h-3 w-3" /> 进入后拉取
                              </Badge>
                            )}
                            {hasAvg && <Badge tone="amber">AVG</Badge>}
                            {ch.speakable_count > 0 && (
                              <span className="w-16 text-right font-mono text-[11px] text-txtMuted tabular-nums">
                                {ch.speakable_count} 句
                              </span>
                            )}
                            <Button
                              size="xs"
                              variant="primary"
                              onClick={(e) => {
                                e.stopPropagation();
                                onEnterChapter(ch.chapter_id, activeCollection.collection_id);
                              }}
                            >
                              <Play className="h-3 w-3" /> 进入播放
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
