import React, { useEffect, useRef, useState } from 'react';
import {
  BookOpen,
  CheckSquare,
  Download,
  FilePlus2,
  RefreshCw,
  Search,
  Square,
} from 'lucide-react';
import { apiRequest } from '../../core/apiClient';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button } from '../../design-system/Primitives';
import type {
  DialogueLineItem,
  StoryChapter,
  StoryCollection,
} from '../../types/api';

const CATEGORIES = [
  { key: 'all', label: '全部剧目' },
  { key: 'maintheme', label: '主题曲' },
  { key: 'sidestory', label: '别传 / 插曲' },
  { key: 'storyset', label: '故事集' },
  { key: 'custom', label: '本地文本' },
] as const;

export function StoryHubModule() {
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const pushToast = useAppStore((s) => s.pushToast);

  const [category, setCategory] = useState<string>('all');
  const [query, setQuery] = useState('');
  const [collections, setCollections] = useState<StoryCollection[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<{
    collection: StoryCollection;
    chapters: StoryChapter[];
    speakers: { speaker_key: string; speaker_label: string; line_count: number }[];
  } | null>(null);
  const [checkedChapters, setCheckedChapters] = useState<Set<string>>(new Set());
  const [previewChapterId, setPreviewChapterId] = useState<string | null>(null);
  const [previewLines, setPreviewLines] = useState<DialogueLineItem[]>([]);
  const [syncing, setSyncing] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const loadCollections = async () => {
    try {
      const res = await apiRequest<{ items: StoryCollection[] }>(
        `/api/v1/stories/collections?category=${encodeURIComponent(category)}&q=${encodeURIComponent(query)}`,
      );
      setCollections(res.items);
      if (!selectedId && res.items.length > 0) {
        setSelectedId(res.items[0].collection_id);
      }
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  useEffect(() => {
    loadCollections();
  }, [category, query]);

  const loadDetail = async (colId: string) => {
    try {
      const res = await apiRequest<NonNullable<typeof detail>>(`/api/v1/stories/collections/${encodeURIComponent(colId)}`);
      setDetail(res);
      const undownloadedIds = res.chapters.filter((c) => c.is_downloaded !== 1).map((c) => c.chapter_id);
      setCheckedChapters(new Set(undownloadedIds.length ? undownloadedIds : res.chapters.map((c) => c.chapter_id)));
      setPreviewChapterId(null);
      setPreviewLines([]);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  useEffect(() => {
    if (selectedId) loadDetail(selectedId);
  }, [selectedId]);

  const handleRefreshLocal = async () => {
    setRefreshing(true);
    try {
      await loadCollections();
      if (selectedId) {
        await loadDetail(selectedId);
      }
      pushToast('已刷新本地剧目与下载状态', 'info');
    } finally {
      setRefreshing(false);
    }
  };

  const handleSyncCatalog = async () => {
    setSyncing(true);
    try {
      const res = await apiRequest<{ collections: number; chapters: number }>('/api/v1/stories/catalog/sync', {
        method: 'POST',
      });
      pushToast(`PRTS 剧情目录已更新：${res.collections} 个活动 / ${res.chapters} 个章节`, 'success');
      await loadCollections();
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setSyncing(false);
    }
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    try {
      const res = await apiRequest<{ collection_id: string; title: string; line_count: number }>(
        '/api/v1/stories/custom/import',
        { method: 'POST', body: form },
      );
      pushToast(`已导入「${res.title}」（${res.line_count} 句台词）`, 'success');
      setCategory('custom');
      await loadCollections();
      setSelectedId(res.collection_id);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      e.target.value = '';
    }
  };

  const handleDownloadSelected = async () => {
    if (!detail) return;
    const ids = Array.from(checkedChapters);
    try {
      await apiRequest(`/api/v1/stories/collections/${encodeURIComponent(detail.collection.collection_id)}/download`, {
        method: 'POST',
        body: JSON.stringify({ chapter_ids: ids.length ? ids : null }),
      });
      pushToast('已加入下载队列，请在任务中心点击「开始队列」统一执行', 'success');
      setTaskDrawerOpen(true);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handlePreviewChapter = async (chId: string) => {
    setPreviewChapterId(chId);
    try {
      const res = await apiRequest<{ items: DialogueLineItem[] }>(`/api/v1/stories/chapters/${encodeURIComponent(chId)}/lines`);
      setPreviewLines(res.items);
    } catch {
      setPreviewLines([]);
    }
  };

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle bg-surface1/60 px-5 py-3">
        <div className="flex items-center gap-1.5">
          {CATEGORIES.map((c) => (
            <button
              key={c.key}
              onClick={() => setCategory(c.key)}
              className={`rounded px-3 py-1.5 text-xs font-medium transition ${
                category === c.key
                  ? 'bg-amber-100 text-amber-900 border border-amber-400 dark:bg-amber-500/15 dark:text-amber-400 dark:border-amber-500/40'
                  : 'text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
              }`}
            >
              {c.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-txtMuted" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索活动或文本名称…"
              className="w-48 rounded border border-subtle bg-surface2 py-1.5 pl-8 pr-2.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
            />
          </div>
          <input ref={fileInputRef} type="file" accept=".txt,.md,.log" className="hidden" onChange={handleImportFile} />
          <Button size="sm" variant="secondary" onClick={() => fileInputRef.current?.click()}>
            <FilePlus2 className="h-3.5 w-3.5" /> 导入本地文本
          </Button>
          <Button size="sm" variant="secondary" disabled={refreshing} onClick={handleRefreshLocal} title="刷新本地已下载章节与句数状态">
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            刷新
          </Button>
          <Button size="sm" variant="primary" disabled={syncing} onClick={handleSyncCatalog}>
            <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? '同步中…' : '刷新 PRTS 目录'}
          </Button>
        </div>
      </div>

      {/* Master-Detail Workspace */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left Collection List */}
        <div className="w-[310px] shrink-0 overflow-y-auto border-r border-subtle bg-canvas/40 p-3 space-y-2">
          {collections.length === 0 ? (
            <div className="rounded border border-dashed border-subtle p-6 text-center text-xs text-txtMuted">
              <BookOpen className="mx-auto mb-2 h-6 w-6 opacity-40" />
              暂无剧目，点击右上角「刷新 PRTS 目录」获取《明日方舟》全部剧情，或导入本地 TXT/MD 文本。
            </div>
          ) : (
            collections.map((col) => {
              const selected = col.collection_id === selectedId;
              const dlDone = col.downloaded_count > 0 && col.downloaded_count >= col.chapter_count;
              return (
                <button
                  key={col.collection_id}
                  onClick={() => setSelectedId(col.collection_id)}
                  className={`w-full rounded-md border p-3 text-left transition ${
                    selected
                      ? 'border-amber-500/70 bg-amber-500/10'
                      : 'border-subtle bg-surface1 hover:border-amber-500/40'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-xs font-semibold text-txtPrimary line-clamp-1">{col.title}</span>
                    <Badge tone={dlDone ? 'green' : col.downloaded_count > 0 ? 'amber' : 'neutral'}>
                      {col.downloaded_count}/{col.chapter_count} 章
                    </Badge>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-txtMuted">
                    <span>{col.total_lines > 0 ? `${col.total_lines} 句` : '未下载'}</span>
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Right Detail & Inline Script Preview */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden p-5">
          {!detail ? (
            <div className="flex flex-1 items-center justify-center text-xs text-txtMuted">请在左侧选择一个剧目</div>
          ) : (
            <>
              <div className="rhodes-card mb-4 p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h2 className="text-base font-bold text-txtPrimary">{detail.collection.title}</h2>
                      <Badge tone="amber">{detail.collection.category}</Badge>
                    </div>
                    <p className="mt-1 text-xs text-txtMuted">
                      共 {detail.chapters.length} 章节 · 已下载 {detail.collection.downloaded_count} 章 ·{' '}
                      {detail.collection.total_lines} 句可朗读台词
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {detail.collection.source_type === 'prts' && (
                      <Button size="sm" variant="primary" onClick={handleDownloadSelected}>
                        <Download className="h-3.5 w-3.5" /> 下载选中章节 ({checkedChapters.size})
                      </Button>
                    )}
                  </div>
                </div>
              </div>

              {/* Chapters + Script Preview split */}
              <div className="grid min-h-0 flex-1 grid-cols-12 gap-4 overflow-hidden">
                <div className="col-span-6 flex min-h-0 flex-col rounded border border-subtle bg-surface1">
                  <div className="flex items-center justify-between border-b border-subtle px-3 py-2 text-xs">
                    <span className="font-semibold text-txtPrimary">章节列表（勾选用于下载）</span>
                    <div className="flex gap-2">
                      <button
                        onClick={() => setCheckedChapters(new Set(detail.chapters.map((c) => c.chapter_id)))}
                        className="text-amber-700 dark:text-amber-400 hover:underline"
                      >
                        全选
                      </button>
                      <button onClick={() => setCheckedChapters(new Set())} className="text-txtMuted hover:underline">
                        清空
                      </button>
                    </div>
                  </div>
                  <div className="flex-1 overflow-y-auto divide-y divide-subtle/60">
                    {detail.chapters.map((ch) => {
                      const checked = checkedChapters.has(ch.chapter_id);
                      const active = previewChapterId === ch.chapter_id;
                      return (
                        <div
                          key={ch.chapter_id}
                          onClick={() => ch.is_downloaded === 1 && handlePreviewChapter(ch.chapter_id)}
                          className={`flex cursor-pointer items-center justify-between px-3 py-2 text-xs transition ${
                            active ? 'bg-amber-500/10' : 'hover:bg-surface2/60'
                          }`}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                const next = new Set(checkedChapters);
                                if (checked) next.delete(ch.chapter_id);
                                else next.add(ch.chapter_id);
                                setCheckedChapters(next);
                              }}
                              className="text-amber-400"
                            >
                              {checked ? <CheckSquare className="h-3.5 w-3.5" /> : <Square className="h-3.5 w-3.5 text-txtMuted" />}
                            </button>
                            <span className="truncate text-txtPrimary">{ch.story_name}</span>
                            {ch.phase_tag && <Badge tone="neutral">{ch.phase_tag}</Badge>}
                          </div>
                          <div className="shrink-0 pl-2">
                            {ch.is_downloaded === 1 ? (
                              <Badge tone="green">{ch.speakable_count} 句</Badge>
                            ) : (
                              <Badge tone="neutral">未下载</Badge>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* Inline Script Preview */}
                <div className="col-span-6 flex min-h-0 flex-col rounded border border-subtle bg-surface1">
                  <div className="flex items-center justify-between border-b border-subtle px-3 py-2 text-xs">
                    <span className="font-semibold text-txtPrimary">内联剧本与角色分布预览</span>
                    <span className="text-txtMuted">{previewLines.length ? `${previewLines.length} 句` : '点击已下载章节预览'}</span>
                  </div>
                  <div className="flex-1 overflow-y-auto p-3 space-y-2">
                    {previewLines.length === 0 ? (
                      <div className="space-y-2">
                        <p className="text-xs text-txtMuted">本剧目主要登场说话人统计：</p>
                        <div className="flex flex-wrap gap-1.5">
                          {detail.speakers.map((s) => (
                            <Badge key={s.speaker_key} tone="neutral">
                              {s.speaker_label} · {s.line_count}
                            </Badge>
                          ))}
                          {detail.speakers.length === 0 && (
                            <span className="text-xs text-txtMuted">下载章节后即可自动分析登场角色。</span>
                          )}
                        </div>
                      </div>
                    ) : (
                      previewLines.slice(0, 300).map((line) => (
                        <div key={line.line_uid} className="rounded bg-surface2/50 px-2.5 py-1.5 text-xs">
                          <span className="mr-2 font-semibold text-amber-700 dark:text-amber-400">[{line.speaker_label}]</span>
                          <span className="text-txtPrimary">{line.display_text}</span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>
            </>
          )}
        </div>
      </div>

    </div>
  );
}
