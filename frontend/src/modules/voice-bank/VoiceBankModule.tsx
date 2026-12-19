import React, { useEffect, useState } from 'react';
import {
  CheckSquare,
  Download,
  Pin,
  RefreshCw,
  Search,
  Square,
  Trash2,
  Upload,
  Volume2,
} from 'lucide-react';
import { apiRequest } from '../../core/apiClient';
import { audioEngine } from '../../core/audioEngine';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button, SlideOverDrawer } from '../../design-system/Primitives';
import type {
  CustomVoiceItem,
  GlobalAliasItem,
  OperatorItem,
  OperatorVoicePair,
} from '../../types/api';

function ResourcePill({ label, state }: { label: string; state: string }) {
  const tone =
    state === 'cached'
      ? 'green'
      : state === 'remote'
        ? 'cyan'
        : state === 'missing'
          ? 'neutral'
          : 'neutral';
  const sym = state === 'cached' ? '✓' : state === 'remote' ? '↓' : state === 'missing' ? '—' : '?';
  return (
    <Badge tone={tone} className="font-mono text-[10px]">
      {label}
      {sym}
    </Badge>
  );
}

export function VoiceBankModule() {
  const pushToast = useAppStore((s) => s.pushToast);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);

  const [tab, setTab] = useState<'operators' | 'custom' | 'aliases'>('operators');
  const [query, setQuery] = useState('');
  const [profFilter, setProfFilter] = useState<Set<string>>(new Set());
  const [rarityFilter, setRarityFilter] = useState<Set<number>>(new Set());
  const [cachedOnly, setCachedOnly] = useState(false);
  const [professions, setProfessions] = useState<string[]>([]);
  const [operators, setOperators] = useState<OperatorItem[]>([]);
  const [totalOps, setTotalOps] = useState(0);
  const [syncInfo, setSyncInfo] = useState<{ last_synced_at: number; is_stale: boolean }>({ last_synced_at: 0, is_stale: true });
  const [syncing, setSyncing] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [selectedOps, setSelectedOps] = useState<Set<string>>(new Set());

  // Operator Voice Table Drawer
  const [inspectOp, setInspectOp] = useState<OperatorItem | null>(null);
  const [opPairs, setOpPairs] = useState<OperatorVoicePair[]>([]);
  const [loadingPairs, setLoadingPairs] = useState(false);

  // Custom Voices & Aliases
  const [customVoices, setCustomVoices] = useState<CustomVoiceItem[]>([]);
  const [aliases, setAliases] = useState<GlobalAliasItem[]>([]);
  const [cvName, setCvName] = useState('');
  const [cvLang, setCvLang] = useState('zh-CN');
  const [cvText, setCvText] = useState('');
  const [cvFile, setCvFile] = useState<File | null>(null);

  const loadOperators = async () => {
    const params = new URLSearchParams({
      q: query,
      professions: Array.from(profFilter).join(','),
      rarities: Array.from(rarityFilter).join(','),
      cached_only: String(cachedOnly),
      page_size: '120',
    });
    const res = await apiRequest<{
      items: OperatorItem[];
      total: number;
      facets: { professions: string[] };
      sync_status: { last_synced_at: number; is_stale: boolean };
    }>(`/api/v1/voice-bank/operators?${params.toString()}`);
    setOperators(res.items);
    setTotalOps(res.total);
    setProfessions(res.facets.professions);
    setSyncInfo(res.sync_status);
  };

  useEffect(() => {
    if (tab === 'operators') loadOperators().catch(() => {});
    if (tab === 'custom') {
      apiRequest<{ items: CustomVoiceItem[] }>('/api/v1/voice-bank/custom-voices')
        .then((r) => setCustomVoices(r.items))
        .catch(() => {});
    }
    if (tab === 'aliases') {
      apiRequest<{ items: GlobalAliasItem[] }>('/api/v1/voice-bank/aliases')
        .then((r) => setAliases(r.items))
        .catch(() => {});
    }
  }, [tab, query, profFilter, rarityFilter, cachedOnly]);

  const handleRefreshLocal = async () => {
    setRefreshing(true);
    try {
      if (tab === 'operators') {
        await loadOperators();
      } else if (tab === 'custom') {
        const r = await apiRequest<{ items: CustomVoiceItem[] }>('/api/v1/voice-bank/custom-voices');
        setCustomVoices(r.items);
      } else if (tab === 'aliases') {
        const r = await apiRequest<{ items: GlobalAliasItem[] }>('/api/v1/voice-bank/aliases');
        setAliases(r.items);
      }
      pushToast('已刷新当前列表', 'info');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setRefreshing(false);
    }
  };

  const handleSync = async (force: boolean) => {
    setSyncing(true);
    try {
      const res = await apiRequest<{ total_operators: number }>('/api/v1/voice-bank/sync', {
        method: 'POST',
        body: JSON.stringify({ force }),
      });
      pushToast(`干员资料库已同步：共 ${res.total_operators} 名干员（含角色真名索引）`, 'success');
      await loadOperators();
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setSyncing(false);
    }
  };

  const openOperatorDrawer = async (op: OperatorItem) => {
    setInspectOp(op);
    setLoadingPairs(true);
    setOpPairs([]);
    try {
      const res = await apiRequest<{ pairs: OperatorVoicePair[] }>(
        `/api/v1/voice-bank/operators/${encodeURIComponent(op.operator_id)}/records`,
      );
      setOpPairs(res.pairs);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setLoadingPairs(false);
    }
  };

  const handlePinPair = async (pairId: string) => {
    if (!inspectOp) return;
    await apiRequest(`/api/v1/voice-bank/operators/${encodeURIComponent(inspectOp.operator_id)}/preference`, {
      method: 'PATCH',
      body: JSON.stringify({ preferred_pair_id: pairId }),
    });
    setInspectOp({ ...inspectOp, preferred_pair_id: pairId });
    pushToast('已固定该语音条目作为此干员的默认克隆参考', 'success');
    loadOperators().catch(() => {});
  };

  const handlePlayOrCacheRecord = async (recordId: string, label: string, transcript: string) => {
    try {
      const rec = await apiRequest<{ audio_url: string }>(`/api/v1/voice-bank/records/${encodeURIComponent(recordId)}/cache`, {
        method: 'POST',
      });
      await audioEngine.play({ url: rec.audio_url, speaker: label, text: transcript || label, source: 'preview' });
      if (inspectOp) openOperatorDrawer(inspectOp);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handlePrefetchSelected = async () => {
    if (selectedOps.size === 0) return;
    await apiRequest('/api/v1/voice-bank/prefetch', {
      method: 'POST',
      body: JSON.stringify({ operator_ids: Array.from(selectedOps), langs: ['ja', 'zh-CN'] }),
    });
    setTaskDrawerOpen(true);
    pushToast(`已添加 ${selectedOps.size} 名干员音源预取任务，请在任务中心点击「开始队列」`, 'success');
  };

  const handleUploadCustomVoice = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cvFile || !cvName.trim()) {
      pushToast('请填写样本名称并选择音频文件', 'error');
      return;
    }
    const form = new FormData();
    form.append('file', cvFile);
    form.append('display_name', cvName.trim());
    form.append('lang', cvLang);
    form.append('transcript', cvText.trim());
    try {
      await apiRequest('/api/v1/voice-bank/custom-voices', { method: 'POST', body: form });
      setCvName('');
      setCvText('');
      setCvFile(null);
      pushToast('自定义音色样本已入库', 'success');
      const r = await apiRequest<{ items: CustomVoiceItem[] }>('/api/v1/voice-bank/custom-voices');
      setCustomVoices(r.items);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Sub-tabs */}
      <div className="flex items-center justify-between border-b border-subtle bg-surface1/60 px-5 py-3">
        <div className="flex gap-1.5">
          {(
            [
              ['operators', `PRTS 干员档案 (${totalOps})`],
              ['custom', '自定义音色样本（旁白/NPC）'],
              ['aliases', '全局称呼映射记忆表'],
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              onClick={() => setTab(k)}
              className={`rounded px-3 py-1.5 text-xs font-medium transition ${
                tab === k
                  ? 'bg-amber-100 text-amber-900 border border-amber-400 dark:bg-amber-500/15 dark:text-amber-400 dark:border-amber-500/40'
                  : 'text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          {tab === 'operators' && syncInfo.is_stale && <Badge tone="amber">资料待同步 (30天周期)</Badge>}
          {tab === 'operators' && selectedOps.size > 0 && (
            <Button size="sm" variant="cyan" onClick={handlePrefetchSelected}>
              <Download className="h-3.5 w-3.5" /> 预取所选音源 ({selectedOps.size})
            </Button>
          )}
          <Button size="sm" variant="secondary" disabled={refreshing} onClick={handleRefreshLocal} title="刷新本地缓存状态与列表">
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            刷新
          </Button>
          {tab === 'operators' && (
            <Button size="sm" variant="primary" disabled={syncing} onClick={() => handleSync(true)}>
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
              {syncing ? '同步 PRTS 中…' : '同步干员库'}
            </Button>
          )}
        </div>
      </div>

      {/* Tab 1: PRTS Operators */}
      {tab === 'operators' && (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden p-4 space-y-3">
          {/* Compact PRTS Multi-Dimensional Filter Chips */}
          <div className="rhodes-card p-3 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-txtMuted" />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="搜索干员代号、真名、日/英文名或分支…"
                  className="w-full rounded border border-subtle bg-surface2 py-1.5 pl-8 pr-2.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
                />
              </div>
              <label className="flex cursor-pointer items-center gap-1.5 text-xs text-txtMuted">
                <input type="checkbox" checked={cachedOnly} onChange={(e) => setCachedOnly(e.target.checked)} className="accent-amber-500" />
                仅看已缓存本地音源
              </label>
              {(profFilter.size > 0 || rarityFilter.size > 0 || query) && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => {
                    setProfFilter(new Set());
                    setRarityFilter(new Set());
                    setQuery('');
                    setCachedOnly(false);
                  }}
                >
                  清除筛选
                </Button>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-txtMuted mr-1">职业:</span>
              {professions.map((p) => {
                const on = profFilter.has(p);
                return (
                  <button
                    key={p}
                    onClick={() => {
                      const next = new Set(profFilter);
                      if (on) next.delete(p);
                      else next.add(p);
                      setProfFilter(next);
                    }}
                    className={`rounded border px-2 py-0.5 transition ${
                      on ? 'border-amber-500 bg-amber-100 text-amber-900 font-medium dark:bg-amber-500/20 dark:text-amber-300' : 'border-subtle bg-surface2 text-txtMuted hover:text-txtPrimary'
                    }`}
                  >
                    {p}
                  </button>
                );
              })}
              <span className="text-txtMuted ml-3 mr-1">稀有度:</span>
              {[6, 5, 4, 3, 2, 1].map((r) => {
                const on = rarityFilter.has(r);
                return (
                  <button
                    key={r}
                    onClick={() => {
                      const next = new Set(rarityFilter);
                      if (on) next.delete(r);
                      else next.add(r);
                      setRarityFilter(next);
                    }}
                    className={`rounded border px-2 py-0.5 font-mono transition ${
                      on ? 'border-amber-500 bg-amber-100 text-amber-900 font-medium dark:bg-amber-500/20 dark:text-amber-300' : 'border-subtle bg-surface2 text-txtMuted hover:text-txtPrimary'
                    }`}
                  >
                    ★{r}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto rounded border border-subtle bg-surface1">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 z-10 border-b border-subtle bg-surface2 text-[11px] text-txtMuted">
                <tr>
                  <th className="w-8 px-3 py-2"></th>
                  <th className="px-3 py-2">干员代号 / 真名</th>
                  <th className="px-3 py-2">职业 / 分支</th>
                  <th className="w-16 px-3 py-2">稀有度</th>
                  <th className="px-3 py-2">四项本地资源</th>
                  <th className="w-24 px-3 py-2 text-right">语音记录</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle/60">
                {operators.map((op) => {
                  const checked = selectedOps.has(op.operator_id);
                  return (
                    <tr key={op.operator_id} className="hover:bg-surface2/50">
                      <td className="px-3 py-2">
                        <button
                          onClick={() => {
                            const next = new Set(selectedOps);
                            if (checked) next.delete(op.operator_id);
                            else next.add(op.operator_id);
                            setSelectedOps(next);
                          }}
                          className="text-amber-400"
                        >
                          {checked ? <CheckSquare className="h-3.5 w-3.5" /> : <Square className="h-3.5 w-3.5 text-txtMuted" />}
                        </button>
                      </td>
                      <td className="px-3 py-2">
                        <div className="font-medium text-txtPrimary">{op.name_zh}</div>
                        {op.real_names.length > 0 && (
                          <div className="text-[11px] text-txtMuted">真名：{op.real_names.join(' / ')}</div>
                        )}
                      </td>
                      <td className="px-3 py-2 text-txtMuted">
                        {op.profession || '—'} {op.branch ? `/ ${op.branch}` : ''}
                      </td>
                      <td className="px-3 py-2 font-mono text-amber-700 dark:text-amber-400">★{op.rarity || '—'}</td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap gap-1">
                          <ResourcePill label="中音" state={op.resources.zh_audio} />
                          <ResourcePill label="日音" state={op.resources.ja_audio} />
                          <ResourcePill label="中文" state={op.resources.zh_text} />
                          <ResourcePill label="日文" state={op.resources.ja_text} />
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right">
                        <Button size="xs" variant="secondary" onClick={() => openOperatorDrawer(op)}>
                          查看 / 试听
                        </Button>
                      </td>
                    </tr>
                  );
                })}
                {operators.length === 0 && (
                  <tr>
                    <td colSpan={6} className="py-12 text-center text-xs text-txtMuted">
                      尚无干员档案，点击右上角「同步干员库」从 PRTS 一次性拉取干员一览与真名表。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 2: Custom Voices */}
      {tab === 'custom' && (
        <div className="grid min-h-0 flex-1 grid-cols-12 gap-4 overflow-y-auto p-5">
          <form onSubmit={handleUploadCustomVoice} className="col-span-5 rhodes-card h-fit p-4 space-y-3">
            <h3 className="text-sm font-bold text-txtPrimary">上传自定义音色样本</h3>
            <p className="text-xs text-txtMuted">适用于剧情旁白、未实装 NPC、博士或原创角色的 5~12 秒清晰参考音频。</p>
            <input
              value={cvName}
              onChange={(e) => setCvName(e.target.value)}
              placeholder="样本名称（如：沉稳旁白 / 特蕾西娅参考）"
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-xs text-txtPrimary"
            />
            <select
              value={cvLang}
              onChange={(e) => setCvLang(e.target.value)}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-xs text-txtPrimary"
            >
              <option value="zh-CN">中文音频</option>
              <option value="ja">日语音频</option>
            </select>
            <textarea
              value={cvText}
              onChange={(e) => setCvText(e.target.value)}
              rows={3}
              placeholder="可选：与参考音频严格一致的原文（勾选音源+原文克隆时使用）"
              className="w-full rounded border border-subtle bg-surface2 p-2.5 text-xs text-txtPrimary"
            />
            <input
              type="file"
              accept=".wav,.mp3,.flac,.ogg,.m4a"
              onChange={(e) => setCvFile(e.target.files?.[0] || null)}
              className="w-full text-xs text-txtMuted"
            />
            <Button type="submit" variant="primary" className="w-full">
              <Upload className="h-3.5 w-3.5" /> 入库到自定义样本池
            </Button>
          </form>

          <div className="col-span-7 space-y-2.5">
            {customVoices.map((cv) => (
              <div key={cv.voice_id} className="rhodes-card flex items-center justify-between p-3.5">
                <div className="min-w-0 pr-3">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-txtPrimary">{cv.display_name}</span>
                    <Badge tone="cyan">{cv.lang}</Badge>
                  </div>
                  <p className="mt-1 truncate text-[11px] text-txtMuted">{cv.transcript || '（未填参考原文，默认仅音源克隆）'}</p>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="secondary"
                    onClick={() => audioEngine.play({ url: cv.audio_url, speaker: cv.display_name, text: cv.transcript || '样本试听', source: 'preview' })}
                  >
                    <Volume2 className="h-3.5 w-3.5" /> 试听
                  </Button>
                  <Button
                    size="xs"
                    variant="danger"
                    onClick={async () => {
                      await apiRequest(`/api/v1/voice-bank/custom-voices/${encodeURIComponent(cv.voice_id)}`, { method: 'DELETE' });
                      setCustomVoices(customVoices.filter((x) => x.voice_id !== cv.voice_id));
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            ))}
            {customVoices.length === 0 && (
              <div className="rounded border border-dashed border-subtle py-12 text-center text-xs text-txtMuted">
                暂无自定义音色样本
              </div>
            )}
          </div>
        </div>
      )}

      {/* Tab 3: Global Speaker Aliases */}
      {tab === 'aliases' && (
        <div className="flex-1 overflow-y-auto p-5">
          <div className="rhodes-card overflow-hidden">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-subtle bg-surface2 text-[11px] text-txtMuted">
                <tr>
                  <th className="px-4 py-2.5">剧情称呼</th>
                  <th className="px-4 py-2.5">绑定目标</th>
                  <th className="px-4 py-2.5">偏好语言 / 模式</th>
                  <th className="w-20 px-4 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle/60">
                {aliases.map((a) => (
                  <tr key={a.speaker_key}>
                    <td className="px-4 py-2.5 font-medium text-txtPrimary">{a.speaker_label}</td>
                    <td className="px-4 py-2.5 text-sky-800 dark:text-cyan-300">
                      {a.target_kind} · {a.target_id}
                    </td>
                    <td className="px-4 py-2.5 text-txtMuted">
                      {a.preferred_lang} / {a.clone_method}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <Button
                        size="xs"
                        variant="ghost"
                        onClick={async () => {
                          await apiRequest(`/api/v1/voice-bank/aliases/${encodeURIComponent(a.speaker_key)}`, { method: 'DELETE' });
                          setAliases(aliases.filter((x) => x.speaker_key !== a.speaker_key));
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-red-400" />
                      </Button>
                    </td>
                  </tr>
                ))}
                {aliases.length === 0 && (
                  <tr>
                    <td colSpan={4} className="py-10 text-center text-txtMuted">
                      在剧目配音台绑定角色并勾选“记住全局称呼映射”后，规则会自动沉淀在这里跨活动复用。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Operator Voice Records Detail Drawer */}
      <SlideOverDrawer
        open={inspectOp !== null}
        onClose={() => setInspectOp(null)}
        title={inspectOp ? `${inspectOp.name_zh} · PRTS 语音记录` : ''}
        subtitle="点击任意条目的「试听」会自动下载至本地 CAS 缓存；可固定某条为默认克隆参考"
        widthClass="w-[520px]"
      >
        {loadingPairs ? (
          <div className="py-12 text-center text-xs text-txtMuted">正在解析 PRTS 语音记录表…</div>
        ) : (
          <div className="space-y-3">
            {opPairs.map((pair) => {
              const pinned = inspectOp?.preferred_pair_id === pair.pair_id;
              const zh = pair.langs['zh-CN'];
              const ja = pair.langs['ja'];
              return (
                <div key={pair.pair_id} className={`rounded border p-3 ${pinned ? 'border-amber-500 bg-amber-500/10' : 'border-subtle bg-surface2/50'}`}>
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-txtPrimary">{pair.title}</span>
                    <Button size="xs" variant={pinned ? 'primary' : 'ghost'} onClick={() => handlePinPair(pair.pair_id)}>
                      <Pin className="h-3 w-3" /> {pinned ? '已设为默认参考' : '设为默认'}
                    </Button>
                  </div>
                  {zh && (
                    <div className="mt-2 flex items-start justify-between gap-2 text-[11px]">
                      <p className="text-txtMuted">
                        <Badge tone="neutral" className="mr-1.5">中</Badge>
                        {zh.transcript || '（无中文台词）'}
                      </p>
                      {(zh.remote_url || zh.audio_url) && (
                        <Button
                          size="xs"
                          variant={zh.audio_url ? 'cyan' : 'secondary'}
                          onClick={() => handlePlayOrCacheRecord(zh.record_id, `${inspectOp?.name_zh} · ${pair.title} (中)`, zh.transcript)}
                        >
                          <Volume2 className="h-3 w-3" /> {zh.audio_url ? '播放' : '拉取试听'}
                        </Button>
                      )}
                    </div>
                  )}
                  {ja && (
                    <div className="mt-2 flex items-start justify-between gap-2 text-[11px]">
                      <p className="text-txtMuted">
                        <Badge tone="neutral" className="mr-1.5">日</Badge>
                        {ja.transcript || '（无日文台词）'}
                      </p>
                      {(ja.remote_url || ja.audio_url) && (
                        <Button
                          size="xs"
                          variant={ja.audio_url ? 'cyan' : 'secondary'}
                          onClick={() => handlePlayOrCacheRecord(ja.record_id, `${inspectOp?.name_zh} · ${pair.title} (日)`, ja.transcript)}
                        >
                          <Volume2 className="h-3 w-3" /> {ja.audio_url ? '播放' : '拉取试听'}
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </SlideOverDrawer>
    </div>
  );
}
