import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Clapperboard,
  Database as DbIcon,
  Film,
  FolderOutput,
  HardDrive,
  ListMusic,
  Lock,
  Mic,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { apiRequest } from '../../core/apiClient';
import { audioEngine } from '../../core/audioEngine';
import { nativeBridge } from '../../core/nativeBridge';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button, SlideOverDrawer, formatBytes } from '../../design-system/Primitives';
import type { VoicePackItem, VoicePackLineItem } from '../../types/api';

interface StorageBreakdown {
  voice_packs: {
    bytes: number;
    pack_count: number;
    asset_count: number;
    by_type: {
      immersive: number;
      edge_tts: number;
      windows_sapi: number;
      qwen_quick: number;
    };
  };
  reference_audio: {
    bytes: number;
    prts_ref_bytes: number;
    prts_ref_count: number;
    cached_operators: number;
    custom_voice_bytes: number;
    custom_voice_count: number;
  };
  theater_assets: {
    bytes: number;
    image_bytes: number;
    image_count: number;
    audio_bytes: number;
    audio_count: number;
    total_files: number;
  };
  stories_and_index: {
    bytes: number;
    db_bytes: number;
    downloaded_collections: number;
    downloaded_chapters: number;
    prts_http_bytes: number;
    prts_http_count: number;
    avg_index_bytes: number;
    avg_index_count: number;
  };
  temp_and_exports: {
    audition_bytes: number;
    audition_count: number;
    exports_bytes: number;
    exports_count: number;
  };
}

interface StorageOverview {
  disk_usage: {
    voice_packs_bytes: number;
    reference_audio_bytes: number;
    database_bytes: number;
    theater_assets_bytes: number;
    cache_bytes: number;
    exports_bytes?: number;
    total_bytes: number;
  };
  breakdown?: StorageBreakdown;
  packs: VoicePackItem[];
}

type PackFilter = 'all' | 'immersive' | 'edge-tts' | 'windows-sapi' | 'qwen-quick';

function packCategory(pack: VoicePackItem): Exclude<PackFilter, 'all'> {
  if (pack.mode === 'immersive') return 'immersive';
  if (pack.engine_id === 'edge-tts') return 'edge-tts';
  if (pack.engine_id === 'windows-sapi') return 'windows-sapi';
  return 'qwen-quick';
}

function packBadgeInfo(pack: VoicePackItem): { label: string; tone: 'purple' | 'cyan' | 'neutral' | 'amber' } {
  if (pack.mode === 'immersive') {
    const tag = pack.engine_id === 'qwen3-tts-1.7b' ? '1.7B' : '0.6B';
    return { label: `🎭 多角色 · ${tag}`, tone: 'purple' };
  }
  if (pack.engine_id === 'edge-tts') return { label: '⚡ Edge-TTS', tone: 'cyan' };
  if (pack.engine_id === 'windows-sapi') return { label: '🔊 Windows 自带', tone: 'neutral' };
  if (pack.engine_id === 'qwen3-tts-1.7b') return { label: '⚡ Qwen3 1.7B', tone: 'amber' };
  if (pack.engine_id === 'qwen3-tts-0.6b') return { label: '⚡ Qwen3 0.6B', tone: 'amber' };
  return { label: `⚡ ${pack.engine_id}`, tone: 'cyan' };
}

export function StorageModule() {
  const pushToast = useAppStore((s) => s.pushToast);
  const openStoryTheater = useAppStore((s) => s.openStoryTheater);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);

  const [data, setData] = useState<StorageOverview | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [activeTab, setActiveTab] = useState<'packs' | 'resources'>('packs');
  const [packFilter, setPackFilter] = useState<PackFilter>('all');
  const [packQuery, setPackQuery] = useState('');

  const [inspectPack, setInspectPack] = useState<VoicePackItem | null>(null);
  const [packLines, setPackLines] = useState<VoicePackLineItem[]>([]);
  const [lineFilter, setLineFilter] = useState<'all' | 'failed'>('all');

  const loadOverview = useCallback(async (showToast = false) => {
    setRefreshing(true);
    try {
      const res = await apiRequest<StorageOverview>('/api/v1/storage/overview');
      setData(res);
      if (showToast) pushToast('已刷新存储与资源统计', 'info');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setRefreshing(false);
    }
  }, [pushToast]);

  useEffect(() => {
    loadOverview(false);
  }, [loadOverview]);

  const openInspect = async (pack: VoicePackItem, status: 'all' | 'failed' = 'all') => {
    setInspectPack(pack);
    setLineFilter(status);
    const res = await apiRequest<{ items: VoicePackLineItem[] }>(
      `/api/v1/storage/packs/${encodeURIComponent(pack.pack_id)}/lines?status=${status}`,
    );
    setPackLines(res.items);
  };

  const handleExport = async (pack: VoicePackItem) => {
    const chosenDir = await nativeBridge.pickLocalDirectory();
    try {
      const res = await apiRequest<{ export_path: string; exported_files: number }>(
        `/api/v1/storage/packs/${encodeURIComponent(pack.pack_id)}/export`,
        { method: 'POST', body: JSON.stringify({ destination_dir: chosenDir }) },
      );
      pushToast(`已导出 ${res.exported_files} 条音频至：${res.export_path}`, 'success');
      await loadOverview(false);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handleDelete = async (pack: VoicePackItem) => {
    if (!window.confirm(`确定要删除语音包「${pack.title}」吗？未被引用的底层音频将自动回收。`)) return;
    try {
      const res = await apiRequest<{ removed_files: number; freed_bytes: number }>(
        `/api/v1/storage/packs/${encodeURIComponent(pack.pack_id)}`,
        { method: 'DELETE' },
      );
      pushToast(`已删除语音包并回收 ${formatBytes(res.freed_bytes)} 空间`, 'success');
      await loadOverview(false);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handleGcCache = async () => {
    const res = await apiRequest<{ cache_freed_bytes: number; freed_bytes: number }>('/api/v1/storage/gc-cache', {
      method: 'POST',
    });
    pushToast(
      `已清理临时试听与孤立音频（${formatBytes(res.cache_freed_bytes + res.freed_bytes)}），剧场演出素材与剧本完整保留`,
      'success',
    );
    await loadOverview(false);
  };

  const handleClearTheaterAssets = async () => {
    if (!window.confirm('确定要清空已离线缓存的剧场立绘、背景与 BGM 吗？清空后再次观演需重新从 PRTS 下载。')) return;
    const res = await apiRequest<{ freed_bytes: number }>('/api/v1/storage/theater-assets', {
      method: 'DELETE',
    });
    pushToast(`已清空剧场演出素材缓存（释放 ${formatBytes(res.freed_bytes)}）`, 'success');
    await loadOverview(false);
  };

  const usage = data?.disk_usage;
  const bd = data?.breakdown;
  const total = Math.max(1, usage?.total_bytes || 1);
  const allPacks = data?.packs || [];

  const filteredPacks = useMemo(() => {
    const q = packQuery.trim().toLowerCase();
    return allPacks.filter((p) => {
      if (packFilter !== 'all' && packCategory(p) !== packFilter) return false;
      if (!q) return true;
      return (
        p.title.toLowerCase().includes(q) ||
        (p.voice_summary || '').toLowerCase().includes(q) ||
        p.engine_id.toLowerCase().includes(q)
      );
    });
  }, [allPacks, packFilter, packQuery]);

  const filterCounts = useMemo(() => {
    const counts = { all: allPacks.length, immersive: 0, 'edge-tts': 0, 'windows-sapi': 0, 'qwen-quick': 0 };
    for (const p of allPacks) {
      counts[packCategory(p)] += 1;
    }
    return counts;
  }, [allPacks]);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Top Overview & Segmented Bar */}
      <div className="shrink-0 border-b border-subtle bg-surface1/60 px-5 py-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-txtPrimary">存储与资源管理（SHA-256 去重资产池）</h2>
            <p className="text-xs text-txtMuted tabular-nums">
              本地总占用：<span className="font-mono font-semibold text-txtPrimary">{formatBytes(usage?.total_bytes || 0)}</span>
              {bd && (
                <span className="ml-2">
                  · {bd.voice_packs.pack_count} 个语音包 · {bd.stories_and_index.downloaded_chapters} 章已下载剧情 · {bd.theater_assets.total_files} 个演出素材
                </span>
              )}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="secondary" disabled={refreshing} onClick={() => loadOverview(true)}>
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} /> 刷新
            </Button>
            <Button size="sm" variant="secondary" onClick={handleGcCache}>
              <Sparkles className="h-3.5 w-3.5 text-amber-400" /> 清理临时缓存
            </Button>
          </div>
        </div>

        {/* Segmented Bar */}
        <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface2">
          <div className="bg-amber-500" style={{ width: `${((usage?.voice_packs_bytes || 0) / total) * 100}%` }} title="合成语音包" />
          <div className="bg-cyan-400" style={{ width: `${((usage?.reference_audio_bytes || 0) / total) * 100}%` }} title="参考音源" />
          <div className="bg-emerald-500" style={{ width: `${((usage?.theater_assets_bytes || 0) / total) * 100}%` }} title="剧场演出素材" />
          <div className="bg-violet-400" style={{ width: `${(((usage?.database_bytes || 0) + (bd?.stories_and_index.prts_http_bytes || 0) + (bd?.stories_and_index.avg_index_bytes || 0)) / total) * 100}%` }} title="剧情库与索引" />
          <div className="bg-sky-400" style={{ width: `${((usage?.exports_bytes || 0) / total) * 100}%` }} title="导出文件" />
          <div className="bg-slate-500" style={{ width: `${((bd?.temp_and_exports.audition_bytes || 0) / total) * 100}%` }} title="临时试听" />
        </div>

        {/* Compact Legend + Tab Switch */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-3 text-[11px] text-txtMuted tabular-nums">
            <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-amber-500" /> 语音包 {formatBytes(usage?.voice_packs_bytes || 0)}</span>
            <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-cyan-400" /> 参考音源 {formatBytes(usage?.reference_audio_bytes || 0)}</span>
            <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-emerald-500" /> 演出素材 {formatBytes(usage?.theater_assets_bytes || 0)}</span>
            <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-violet-400" /> 剧情与索引 {formatBytes(bd?.stories_and_index.bytes ?? ((usage?.database_bytes || 0) + (usage?.cache_bytes || 0)))}</span>
            {(usage?.exports_bytes || 0) > 0 && (
              <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-sky-400" /> 导出 {formatBytes(usage?.exports_bytes || 0)}</span>
            )}
          </div>

          <div className="flex items-center gap-1 rounded border border-subtle bg-surface2 p-0.5 text-xs">
            <button
              onClick={() => setActiveTab('packs')}
              className={`rounded px-2.5 py-1 font-medium transition ${
                activeTab === 'packs' ? 'bg-amber-500 text-slate-950' : 'text-txtMuted hover:text-txtPrimary'
              }`}
            >
              语音包管理 ({allPacks.length})
            </button>
            <button
              onClick={() => setActiveTab('resources')}
              className={`rounded px-2.5 py-1 font-medium transition ${
                activeTab === 'resources' ? 'bg-amber-500 text-slate-950' : 'text-txtMuted hover:text-txtPrimary'
              }`}
            >
              资源分类明细
            </button>
          </div>
        </div>
      </div>

      {/* Main Content Area */}
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {activeTab === 'packs' ? (
          <div className="space-y-3">
            {/* Compact Filter + Search */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    ['all', `全部 (${filterCounts.all})`],
                    ['immersive', `多角色沉浸 (${filterCounts.immersive})`],
                    ['edge-tts', `Edge-TTS (${filterCounts['edge-tts']})`],
                    ['windows-sapi', `Windows 自带 (${filterCounts['windows-sapi']})`],
                    ['qwen-quick', `Qwen3 单音色 (${filterCounts['qwen-quick']})`],
                  ] as const
                ).map(([k, label]) => (
                  <button
                    key={k}
                    onClick={() => setPackFilter(k)}
                    className={`rounded px-2.5 py-1 text-xs font-medium transition ${
                      packFilter === k
                        ? 'border border-amber-400 bg-amber-100 text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-400'
                        : 'text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-txtMuted" />
                <input
                  value={packQuery}
                  onChange={(e) => setPackQuery(e.target.value)}
                  placeholder="搜索语音包名称或音色…"
                  className="w-48 rounded border border-subtle bg-surface2 py-1.5 pl-8 pr-2.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
                />
              </div>
            </div>

            {/* Packs List */}
            <div className="space-y-2.5">
              {filteredPacks.map((pack) => {
                const locked = Boolean(pack.in_use_by_task);
                const badge = packBadgeInfo(pack);
                return (
                  <div key={pack.pack_id} className="rhodes-card flex flex-wrap items-center justify-between gap-3 p-4">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={badge.tone}>{badge.label}</Badge>
                        <span className="text-sm font-semibold text-txtPrimary">{pack.title}</span>
                        {locked && (
                          <Badge tone="amber">
                            <Lock className="h-3 w-3" /> 队列使用中
                          </Badge>
                        )}
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-3 text-xs text-txtMuted tabular-nums">
                        <span>{pack.voice_summary}</span>
                        <span>覆盖：{pack.chapter_ids.length} 章 · {pack.completed_lines} / {pack.total_lines} 句</span>
                        {pack.failed_lines > 0 && <span className="text-red-400">失败：{pack.failed_lines} 句</span>}
                        <span>大小：{formatBytes(pack.size_bytes || 0)}</span>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        size="xs"
                        variant="primary"
                        disabled={pack.completed_lines === 0}
                        onClick={() => openStoryTheater({ collectionId: pack.collection_id, packId: pack.pack_id })}
                      >
                        <Clapperboard className="h-3.5 w-3.5" /> 在剧场播放
                      </Button>
                      <Button size="xs" variant="secondary" onClick={() => openInspect(pack, 'all')}>
                        <ListMusic className="h-3.5 w-3.5" /> 明细试听
                      </Button>
                      {pack.failed_lines > 0 && (
                        <Button
                          size="xs"
                          variant="cyan"
                          onClick={async () => {
                            await apiRequest(`/api/v1/storage/packs/${encodeURIComponent(pack.pack_id)}/retry-failed`, { method: 'POST' });
                            setTaskDrawerOpen(true);
                            pushToast('已将失败句加入重试队列，请在任务中心点击「开始队列」', 'success');
                          }}
                        >
                          <RotateCcw className="h-3.5 w-3.5" /> 补跑失败句
                        </Button>
                      )}
                      <Button size="xs" variant="secondary" onClick={() => handleExport(pack)}>
                        <FolderOutput className="h-3.5 w-3.5" /> 导出
                      </Button>
                      <Button size="xs" variant="danger" disabled={locked} onClick={() => handleDelete(pack)}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                );
              })}
              {filteredPacks.length === 0 && (
                <div className="rounded border border-dashed border-subtle py-12 text-center text-xs text-txtMuted">
                  {allPacks.length === 0
                    ? '尚未生成任何语音包，请前往「剧目配音台」为已下载章节生成语音。'
                    : '没有匹配当前筛选条件的语音包。'}
                </div>
              )}
            </div>
          </div>
        ) : (
          /* Tab 2: Detailed Resource Breakdown Grid */
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* 1. Synthesized Voice Packs */}
            <div className="rhodes-card flex flex-col justify-between p-4 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-md bg-amber-500/15 text-amber-500">
                    <ListMusic className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-xs font-bold text-txtPrimary">合成语音包音频（CAS 去重）</h3>
                    <p className="text-[11px] text-txtMuted">已生成的各类型章节语音，按 SHA-256 跨包去重</p>
                  </div>
                </div>
                <span className="font-mono text-sm font-bold text-txtPrimary tabular-nums">
                  {formatBytes(bd?.voice_packs.bytes ?? usage?.voice_packs_bytes ?? 0)}
                </span>
              </div>
              <div className="space-y-1.5 rounded bg-surface2/50 p-3 text-xs tabular-nums">
                <div className="flex justify-between text-txtMuted">
                  <span>语音包总数 / 底层音频数</span>
                  <span className="font-mono text-txtPrimary">
                    {bd?.voice_packs.pack_count ?? allPacks.length} 包 / {bd?.voice_packs.asset_count ?? 0} 条音频
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  <Badge tone="purple">多角色沉浸 ×{bd?.voice_packs.by_type.immersive ?? 0}</Badge>
                  <Badge tone="cyan">Edge-TTS ×{bd?.voice_packs.by_type.edge_tts ?? 0}</Badge>
                  <Badge tone="neutral">Windows 自带 ×{bd?.voice_packs.by_type.windows_sapi ?? 0}</Badge>
                  <Badge tone="amber">Qwen3 单音色 ×{bd?.voice_packs.by_type.qwen_quick ?? 0}</Badge>
                </div>
              </div>
              <div className="flex justify-end">
                <Button size="xs" variant="secondary" onClick={() => setActiveTab('packs')}>
                  管理语音包
                </Button>
              </div>
            </div>

            {/* 2. Reference Audio */}
            <div className="rhodes-card flex flex-col justify-between p-4 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-md bg-cyan-500/15 text-cyan-400">
                    <Mic className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-xs font-bold text-txtPrimary">声音克隆参考音源</h3>
                    <p className="text-[11px] text-txtMuted">干员原声缓存与用户上传的自定义样本</p>
                  </div>
                </div>
                <span className="font-mono text-sm font-bold text-txtPrimary tabular-nums">
                  {formatBytes(bd?.reference_audio.bytes ?? usage?.reference_audio_bytes ?? 0)}
                </span>
              </div>
              <div className="space-y-1.5 rounded bg-surface2/50 p-3 text-xs tabular-nums">
                <div className="flex justify-between text-txtMuted">
                  <span>PRTS 干员参考音（{bd?.reference_audio.cached_operators ?? 0} 名干员 / {bd?.reference_audio.prts_ref_count ?? 0} 条）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.reference_audio.prts_ref_bytes ?? 0)}</span>
                </div>
                <div className="flex justify-between text-txtMuted">
                  <span>自定义音色样本（{bd?.reference_audio.custom_voice_count ?? 0} 个样本）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.reference_audio.custom_voice_bytes ?? 0)}</span>
                </div>
              </div>
              <div className="flex items-center justify-between text-[11px] text-txtMuted">
                <span>可在「干员音色库」管理自定义样本</span>
                <Badge tone="green">受保护</Badge>
              </div>
            </div>

            {/* 3. Theater Offline Assets */}
            <div className="rhodes-card flex flex-col justify-between p-4 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-md bg-emerald-500/15 text-emerald-400">
                    <Film className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-xs font-bold text-txtPrimary">剧场离线演出素材</h3>
                    <p className="text-[11px] text-txtMuted">本地永久缓存的 AVG 立绘、背景、CG 与 BGM/SFX</p>
                  </div>
                </div>
                <span className="font-mono text-sm font-bold text-txtPrimary tabular-nums">
                  {formatBytes(bd?.theater_assets.bytes ?? usage?.theater_assets_bytes ?? 0)}
                </span>
              </div>
              <div className="space-y-1.5 rounded bg-surface2/50 p-3 text-xs tabular-nums">
                <div className="flex justify-between text-txtMuted">
                  <span>图像素材（背景 / 立绘 / CG · {bd?.theater_assets.image_count ?? 0} 个）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.theater_assets.image_bytes ?? 0)}</span>
                </div>
                <div className="flex justify-between text-txtMuted">
                  <span>音频素材（BGM / SFX · {bd?.theater_assets.audio_count ?? 0} 个）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.theater_assets.audio_bytes ?? 0)}</span>
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[11px] text-txtMuted">常规清理不删除，支持断网观演</span>
                {(bd?.theater_assets.bytes ?? usage?.theater_assets_bytes ?? 0) > 0 && (
                  <Button size="xs" variant="danger" onClick={handleClearTheaterAssets}>
                    <Trash2 className="h-3.5 w-3.5" /> 清空演出素材
                  </Button>
                )}
              </div>
            </div>

            {/* 4. Stories DB & Indexes */}
            <div className="rhodes-card flex flex-col justify-between p-4 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-md bg-violet-500/15 text-violet-400">
                    <DbIcon className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-xs font-bold text-txtPrimary">剧情数据库与 PRTS 索引</h3>
                    <p className="text-[11px] text-txtMuted">已下载章节台词、工程配置与本地优先资产索引</p>
                  </div>
                </div>
                <span className="font-mono text-sm font-bold text-txtPrimary tabular-nums">
                  {formatBytes(bd?.stories_and_index.bytes ?? usage?.database_bytes ?? 0)}
                </span>
              </div>
              <div className="space-y-1.5 rounded bg-surface2/50 p-3 text-xs tabular-nums">
                <div className="flex justify-between text-txtMuted">
                  <span>SQLite 主库（{bd?.stories_and_index.downloaded_collections ?? 0} 部剧目 / {bd?.stories_and_index.downloaded_chapters ?? 0} 章已下载）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.stories_and_index.db_bytes ?? usage?.database_bytes ?? 0)}</span>
                </div>
                <div className="flex justify-between text-txtMuted">
                  <span>PRTS 剧本页面缓存（{bd?.stories_and_index.prts_http_count ?? 0} 个文件）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.stories_and_index.prts_http_bytes ?? 0)}</span>
                </div>
                <div className="flex justify-between text-txtMuted">
                  <span>AVG 资产索引表（{bd?.stories_and_index.avg_index_count ?? 0} 个文件）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.stories_and_index.avg_index_bytes ?? 0)}</span>
                </div>
              </div>
              <div className="flex items-center justify-between text-[11px] text-txtMuted">
                <span>Local-First 离线核心数据</span>
                <Badge tone="green">受保护</Badge>
              </div>
            </div>

            {/* 5. Temp Audition & Exports */}
            <div className="rhodes-card flex flex-col justify-between p-4 space-y-3 lg:col-span-2">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-md bg-slate-500/15 text-txtMuted">
                    <HardDrive className="h-4 w-4" />
                  </span>
                  <div>
                    <h3 className="text-xs font-bold text-txtPrimary">临时试听缓存与导出目录</h3>
                    <p className="text-[11px] text-txtMuted">单句克隆试听产生的临时文件（可随时安全清理）及用户导出的音频包</p>
                  </div>
                </div>
                <span className="font-mono text-sm font-bold text-txtPrimary tabular-nums">
                  {formatBytes((bd?.temp_and_exports.audition_bytes ?? 0) + (bd?.temp_and_exports.exports_bytes ?? 0))}
                </span>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div className="flex items-center justify-between rounded bg-surface2/50 px-3 py-2.5 text-xs tabular-nums">
                  <span className="text-txtMuted">临时试听缓存（{bd?.temp_and_exports.audition_count ?? 0} 个文件）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.temp_and_exports.audition_bytes ?? 0)}</span>
                </div>
                <div className="flex items-center justify-between rounded bg-surface2/50 px-3 py-2.5 text-xs tabular-nums">
                  <span className="text-txtMuted">已导出目录 data/exports（{bd?.temp_and_exports.exports_count ?? 0} 个文件）</span>
                  <span className="font-mono text-txtPrimary">{formatBytes(bd?.temp_and_exports.exports_bytes ?? 0)}</span>
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[11px] text-txtMuted">清理操作同时回收零引用孤立 CAS 音频，不影响任何正在使用的语音包</span>
                <Button size="xs" variant="secondary" onClick={handleGcCache}>
                  <Sparkles className="h-3.5 w-3.5 text-amber-400" /> 清理临时缓存与孤立音频
                </Button>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Pack Lines Inspector Drawer */}
      <SlideOverDrawer
        open={inspectPack !== null}
        onClose={() => setInspectPack(null)}
        title={inspectPack ? `语音包明细 · ${inspectPack.title}` : ''}
        widthClass="w-[540px]"
      >
        <div className="mb-3 flex gap-2">
          <Button size="xs" variant={lineFilter === 'all' ? 'primary' : 'secondary'} onClick={() => inspectPack && openInspect(inspectPack, 'all')}>
            全部句
          </Button>
          <Button size="xs" variant={lineFilter === 'failed' ? 'danger' : 'secondary'} onClick={() => inspectPack && openInspect(inspectPack, 'failed')}>
            仅看失败句
          </Button>
        </div>
        <div className="space-y-1.5">
          {packLines.map((l) => (
            <div key={l.seq_global} className="flex items-center justify-between gap-2 rounded border border-subtle bg-surface2/50 px-3 py-2 text-xs">
              <div className="min-w-0 flex-1">
                <span className="mr-1.5 font-semibold text-amber-700 dark:text-amber-400">[{l.speaker_label}]</span>
                <span className="text-txtPrimary">{l.spoken_text}</span>
                {l.error_message && <p className="mt-1 text-[11px] text-red-400">{l.error_message}</p>}
              </div>
              {l.audio_url && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => audioEngine.play({ url: l.audio_url, speaker: l.speaker_label, text: l.spoken_text, source: 'preview' })}
                >
                  <Play className="h-3.5 w-3.5 text-amber-400" />
                </Button>
              )}
            </div>
          ))}
        </div>
      </SlideOverDrawer>
    </div>
  );
}
