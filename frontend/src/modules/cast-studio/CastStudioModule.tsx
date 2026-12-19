import { useEffect, useState } from 'react';
import {
  ArrowLeft,
  Check,
  CheckSquare,
  Play,
  RefreshCw,
  Rocket,
  Search,
  Sparkles,
  Square,
  Volume2,
} from 'lucide-react';
import { apiRequest } from '../../core/apiClient';
import { audioEngine } from '../../core/audioEngine';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button } from '../../design-system/Primitives';
import { CastStudioLauncher } from './CastStudioLauncher';
import type {
  CastBinding,
  CastProject,
  CustomVoiceItem,
  OperatorItem,
  OperatorVoicePair,
} from '../../types/api';

const SOURCE_BADGE: Record<
  CastBinding['match_source'],
  { label: string; tone: 'green' | 'cyan' | 'amber' | 'red' | 'purple' | 'neutral' }
> = {
  auto_exact: { label: '自动匹配', tone: 'green' },
  global_alias: { label: '全局记忆', tone: 'cyan' },
  manual: { label: '手动指定', tone: 'cyan' },
  ambiguous: { label: '有歧义', tone: 'amber' },
  unassigned: { label: '待指定', tone: 'red' },
  narrator: { label: '旁白', tone: 'purple' },
};

export function CastStudioModule() {
  const activeCastProjectId = useAppStore((s) => s.activeCastProjectId);
  const clearActiveCastProject = useAppStore((s) => s.clearActiveCastProject);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const settings = useAppStore((s) => s.settings);
  const pushToast = useAppStore((s) => s.pushToast);

  const [projects, setProjects] = useState<CastProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(activeCastProjectId);
  const [project, setProject] = useState<CastProject | null>(null);
  const [filter, setFilter] = useState<'all' | 'unassigned' | 'matched' | 'narrator'>('all');
  const [search, setSearch] = useState('');
  const [checkedKeys, setCheckedKeys] = useState<Set<string>>(new Set());
  const [activeSpeakerKey, setActiveSpeakerKey] = useState<string | null>(null);

  // Right Inspector states
  const [targetTab, setTargetTab] = useState<'operator' | 'custom_voice'>('operator');
  const [opQuery, setOpQuery] = useState('');
  const [opList, setOpList] = useState<OperatorItem[]>([]);
  const [customVoices, setCustomVoices] = useState<CustomVoiceItem[]>([]);
  const [opPairs, setOpPairs] = useState<OperatorVoicePair[]>([]);
  const [saveAlias, setSaveAlias] = useState(true);
  const [auditioningKey, setAuditioningKey] = useState<string | null>(null);
  const [enqueuing, setEnqueuing] = useState(false);

  const nickname = settings?.doctor_nickname || '博士';
  const formatLine = (text: string) => (text || '').replace(/\{@nickname\}/gi, nickname);

  const loadProjects = async () => {
    const res = await apiRequest<{ items: CastProject[] }>('/api/v1/cast-studio/projects');
    setProjects(res.items);
  };

  useEffect(() => {
    if (activeCastProjectId) {
      setSelectedProjectId(activeCastProjectId);
    }
  }, [activeCastProjectId]);

  useEffect(() => {
    loadProjects().catch(() => {});
    apiRequest<{ items: CustomVoiceItem[] }>('/api/v1/voice-bank/custom-voices')
      .then((r) => setCustomVoices(r.items))
      .catch(() => {});
  }, []);

  const loadProjectDetail = async (pid: string) => {
    try {
      const detail = await apiRequest<CastProject>(`/api/v1/cast-studio/projects/${encodeURIComponent(pid)}`);
      setProject(detail);
      if (detail.bindings && detail.bindings.length > 0) {
        setActiveSpeakerKey((prev) =>
          prev && detail.bindings?.some((b) => b.speaker_key === prev) ? prev : detail.bindings![0].speaker_key,
        );
      } else {
        setActiveSpeakerKey(null);
      }
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  useEffect(() => {
    if (selectedProjectId) {
      loadProjectDetail(selectedProjectId);
    } else {
      setProject(null);
      setActiveSpeakerKey(null);
      setCheckedKeys(new Set());
    }
  }, [selectedProjectId]);

  useEffect(() => {
    if (!selectedProjectId) return;
    const t = window.setTimeout(() => {
      apiRequest<{ items: OperatorItem[] }>(
        `/api/v1/voice-bank/operators?q=${encodeURIComponent(opQuery)}&page_size=30`,
      )
        .then((r) => setOpList(r.items))
        .catch(() => {});
    }, 150);
    return () => window.clearTimeout(t);
  }, [selectedProjectId, opQuery]);

  const activeBinding = project?.bindings?.find((b) => b.speaker_key === activeSpeakerKey) || null;

  useEffect(() => {
    if (activeBinding?.target_kind === 'operator' && activeBinding.target_id) {
      apiRequest<{ pairs: OperatorVoicePair[] }>(
        `/api/v1/voice-bank/operators/${encodeURIComponent(activeBinding.target_id)}/records`,
      )
        .then((r) => setOpPairs(r.pairs))
        .catch(() => setOpPairs([]));
    } else {
      setOpPairs([]);
    }
  }, [activeBinding?.target_kind, activeBinding?.target_id]);

  const patchBinding = async (items: Record<string, unknown>[]) => {
    if (!project) return;
    try {
      const updated = await apiRequest<CastProject>(
        `/api/v1/cast-studio/projects/${encodeURIComponent(project.project_id)}/bindings/batch`,
        {
          method: 'PUT',
          body: JSON.stringify({ items }),
        },
      );
      setProject(updated);
      loadProjects().catch(() => {});
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handleEngineChange = async (engineId: string) => {
    if (!project) return;
    const updated = await apiRequest<CastProject>(
      `/api/v1/cast-studio/projects/${encodeURIComponent(project.project_id)}`,
      { method: 'PATCH', body: JSON.stringify({ engine_id: engineId }) },
    );
    setProject(updated);
    loadProjects().catch(() => {});
  };

  const handleDeleteProject = async (pid: string, name: string) => {
    if (!window.confirm(`确定要移除配音工程「${name}」吗？（不会删除已下载剧情或已生成语音包）`)) return;
    try {
      await apiRequest(`/api/v1/cast-studio/projects/${encodeURIComponent(pid)}`, { method: 'DELETE' });
      if (selectedProjectId === pid) {
        setSelectedProjectId(null);
        clearActiveCastProject();
      }
      await loadProjects();
      pushToast('已移除配音工程', 'success');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handleAudition = async (binding: CastBinding) => {
    if (!project) return;
    if (!binding.target_id && binding.target_kind !== 'narrator_default') {
      pushToast('请先为该角色绑定干员或自定义样本再试听', 'error');
      return;
    }
    setAuditioningKey(binding.speaker_key);
    try {
      const tk = binding.target_kind === 'narrator_default' ? project.narrator_target_kind : binding.target_kind;
      const tid = binding.target_kind === 'narrator_default' ? project.narrator_target_id : binding.target_id;
      const rawSample = formatLine(binding.sample_text).trim();
      const testText = rawSample.length >= 4 && !/^[…—.\-!！?？\s]+$/.test(rawSample)
        ? rawSample
        : `${nickname}，罗德岛的舰桥已经准备就绪。`;
      const res = await apiRequest<{ audio_url: string; spoken_text: string }>('/api/v1/cast-studio/audition', {
        method: 'POST',
        body: JSON.stringify({
          text: testText,
          engine_id: project.engine_id,
          engine_options: project.engine_options,
          target_kind: tk,
          target_id: tid,
          override_pair_id: binding.override_pair_id,
          requested_lang: binding.requested_lang,
          clone_method: binding.clone_method,
        }),
      });
      await audioEngine.play({
        url: res.audio_url,
        speaker: `${binding.speaker_label}（试听）`,
        text: res.spoken_text,
        source: 'audition',
      });
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setAuditioningKey(null);
    }
  };

  const handleEnqueue = async () => {
    if (!project) return;
    setEnqueuing(true);
    try {
      await apiRequest(`/api/v1/cast-studio/projects/${encodeURIComponent(project.project_id)}/prepare-and-enqueue`, {
        method: 'POST',
      });
      pushToast('角色素材校验完成并已入队，请在任务中心点击「开始队列」开始合成', 'success');
      setTaskDrawerOpen(true);
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setEnqueuing(false);
    }
  };

  // =========================================================================
  // LEVEL 1: Unified Cast Studio Launcher (Downloaded Chapters + Projects)
  // =========================================================================
  if (!selectedProjectId) {
    return (
      <CastStudioLauncher
        projects={projects}
        customVoices={customVoices}
        onRefreshProjects={loadProjects}
        onOpenProject={(pid) => setSelectedProjectId(pid)}
        onDeleteProject={handleDeleteProject}
        onGoToStoryHub={() => setActiveModule('story-hub')}
      />
    );
  }

  // =========================================================================
  // LEVEL 2: Active Cast Workbench (Speaker Table + Contextual Voice Inspector)
  // =========================================================================
  const bindings = (project?.bindings || []).filter((b) => {
    if (filter === 'unassigned' && !['unassigned', 'ambiguous'].includes(b.match_source)) return false;
    if (filter === 'matched' && !['auto_exact', 'global_alias', 'manual'].includes(b.match_source)) return false;
    if (filter === 'narrator' && b.match_source !== 'narrator') return false;
    if (search.trim() && !b.speaker_label.toLowerCase().includes(search.trim().toLowerCase())) return false;
    return true;
  });

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Workbench Header with Back to Project List */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle bg-surface1/70 px-5 py-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setSelectedProjectId(null);
              clearActiveCastProject();
            }}
          >
            <ArrowLeft className="h-3.5 w-3.5" /> 返回配音台
          </Button>
          {project && (
            <>
              <span className="text-sm font-bold text-txtPrimary">{project.name}</span>
              <Badge tone="neutral">
                {project.chapter_ids.length} 章节 · {project.total_lines} 句 · {project.assigned_speakers}/{project.total_speakers} 角色
              </Badge>
              <select
                value={project.engine_id}
                onChange={(e) => handleEngineChange(e.target.value)}
                className="rounded border border-sky-400 bg-sky-50 px-2.5 py-1.5 text-xs font-medium text-sky-900 focus:border-sky-600 focus:outline-none dark:border-cyan-500/40 dark:bg-surface2 dark:text-cyan-300"
              >
                <option value="qwen3-tts-0.6b">Qwen3-TTS 0.6B（省显存）</option>
                <option value="qwen3-tts-1.7b">Qwen3-TTS 1.7B（高表现力）</option>
              </select>
            </>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            disabled={!project}
            onClick={() => project && loadProjectDetail(project.project_id)}
            title="刷新当前配音工程"
          >
            <RefreshCw className="h-3.5 w-3.5" /> 刷新
          </Button>
          <Button variant="primary" size="sm" disabled={enqueuing || !project} onClick={handleEnqueue}>
            <Rocket className="h-3.5 w-3.5" />
            {enqueuing ? '自动补齐素材并入队中…' : `准备素材并提交合成 (${project?.total_lines ?? 0} 句)`}
          </Button>
        </div>
      </div>

      {/* Main Split: Speaker Table (Left) + Contextual Voice Inspector (Right) */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left Speaker Cast Table */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden border-r border-subtle">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-subtle bg-surface1/40 px-4 py-2">
            <div className="flex items-center gap-1 text-xs">
              {(
                [
                  ['all', '全部'],
                  ['unassigned', '待指定/歧义'],
                  ['matched', '已绑定'],
                  ['narrator', '旁白'],
                ] as const
              ).map(([k, label]) => (
                <button
                  key={k}
                  onClick={() => setFilter(k)}
                  className={`rounded px-2.5 py-1 transition ${
                    filter === k
                      ? 'bg-amber-100 text-amber-900 font-semibold dark:bg-amber-500/15 dark:text-amber-400'
                      : 'text-txtMuted hover:bg-surface2'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2 top-1.5 h-3.5 w-3.5 text-txtMuted" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="筛查剧情称呼…"
                  className="w-36 rounded border border-subtle bg-surface2 py-1 pl-7 pr-2 text-xs text-txtPrimary"
                />
              </div>
              {checkedKeys.size > 0 && (
                <Button
                  size="xs"
                  variant="cyan"
                  onClick={() =>
                    patchBinding(
                      Array.from(checkedKeys).map((k) => ({
                        speaker_key: k,
                        requested_lang: 'ja',
                        clone_method: 'audio_only',
                      })),
                    )
                  }
                >
                  批量设为 日音·仅音源 ({checkedKeys.size})
                </Button>
              )}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 z-10 border-b border-subtle bg-surface2 text-[11px] text-txtMuted">
                <tr>
                  <th className="w-8 px-3 py-2"></th>
                  <th className="px-3 py-2">剧情称呼</th>
                  <th className="w-16 px-2 py-2 text-right">句数</th>
                  <th className="px-3 py-2">配音绑定</th>
                  <th className="px-3 py-2">克隆策略</th>
                  <th className="w-24 px-3 py-2 text-right">试听</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle/60">
                {bindings.map((b) => {
                  const selected = b.speaker_key === activeSpeakerKey;
                  const checked = checkedKeys.has(b.speaker_key);
                  const badge = SOURCE_BADGE[b.match_source] || SOURCE_BADGE.unassigned;
                  return (
                    <tr
                      key={b.speaker_key}
                      onClick={() => setActiveSpeakerKey(b.speaker_key)}
                      className={`cursor-pointer transition ${
                        selected ? 'bg-amber-500/15 dark:bg-amber-500/10' : 'hover:bg-surface2/50'
                      }`}
                    >
                      <td className="px-3 py-2.5">
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            const next = new Set(checkedKeys);
                            if (checked) next.delete(b.speaker_key);
                            else next.add(b.speaker_key);
                            setCheckedKeys(next);
                          }}
                          className="text-amber-600 dark:text-amber-400"
                        >
                          {checked ? <CheckSquare className="h-3.5 w-3.5" /> : <Square className="h-3.5 w-3.5 text-txtMuted" />}
                        </button>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-txtPrimary">{b.speaker_label}</div>
                        <div className="max-w-[260px] truncate text-[11px] text-txtMuted">{formatLine(b.sample_text)}</div>
                      </td>
                      <td className="px-2 py-2.5 text-right font-mono text-txtMuted tabular-nums">{b.line_count}</td>
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-1.5">
                          <Badge tone={badge.tone}>{badge.label}</Badge>
                          <span className="text-txtPrimary">{b.target_name || '未绑定'}</span>
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap items-center gap-1">
                          <Badge tone="neutral">
                            {(b.effective_lang || b.requested_lang) === 'ja' ? '日音' : '中音'} ·{' '}
                            {b.clone_method === 'audio_text' ? '音源+原文' : '仅音源'}
                          </Badge>
                          {b.fallback_reason && (
                            <span title={b.fallback_reason} className="text-[10px] font-medium text-amber-700 dark:text-amber-400">
                              ⚠ 回退
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <Button
                          size="xs"
                          variant="ghost"
                          className="whitespace-nowrap"
                          disabled={auditioningKey === b.speaker_key}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleAudition(b);
                          }}
                        >
                          <Play className="h-3 w-3 shrink-0 text-amber-600 dark:text-amber-400" />
                          <span>{auditioningKey === b.speaker_key ? '…' : '试听'}</span>
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right Contextual Voice Picker & Audition Inspector */}
        <aside className="flex w-[390px] shrink-0 flex-col overflow-y-auto bg-surface1 p-4">
          {!activeBinding ? (
            <div className="flex flex-1 items-center justify-center text-xs text-txtMuted">点击左侧任意说话人行进行配音指派</div>
          ) : (
            <div className="space-y-4">
              <div className="border-b border-subtle pb-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-txtPrimary">{activeBinding.speaker_label}</h3>
                  <span className="font-mono text-xs font-semibold text-amber-700 dark:text-amber-400">
                    {activeBinding.line_count} 句台词
                  </span>
                </div>
                <p className="mt-1.5 rounded bg-surface2/80 p-2 text-xs text-txtMuted">
                  “{formatLine(activeBinding.sample_text) || '（示例台词）'}”
                </p>
              </div>

              {/* Target source selector */}
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-txtPrimary">绑定声线来源</span>
                  <div className="flex gap-1 text-[11px]">
                    <button
                      onClick={() => setTargetTab('operator')}
                      className={`rounded px-2 py-0.5 ${targetTab === 'operator' ? 'bg-amber-500 text-slate-950 font-semibold' : 'bg-surface2 text-txtMuted'}`}
                    >
                      PRTS 干员库
                    </button>
                    <button
                      onClick={() => setTargetTab('custom_voice')}
                      className={`rounded px-2 py-0.5 ${targetTab === 'custom_voice' ? 'bg-amber-500 text-slate-950 font-semibold' : 'bg-surface2 text-txtMuted'}`}
                    >
                      自定义样本
                    </button>
                  </div>
                </div>

                {targetTab === 'operator' ? (
                  <>
                    <input
                      value={opQuery}
                      onChange={(e) => setOpQuery(e.target.value)}
                      placeholder="搜索干员代号、真名或英文名…"
                      className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
                    />
                    <div className="max-h-44 overflow-y-auto divide-y divide-subtle/60 rounded border border-subtle bg-canvas/40">
                      {opList.map((op) => {
                        const isBound = activeBinding.target_kind === 'operator' && activeBinding.target_id === op.operator_id;
                        return (
                          <button
                            key={op.operator_id}
                            onClick={() =>
                              patchBinding([
                                {
                                  speaker_key: activeBinding.speaker_key,
                                  target_kind: 'operator',
                                  target_id: op.operator_id,
                                  save_to_global_alias: saveAlias,
                                },
                              ])
                            }
                            className={`flex w-full items-center justify-between px-2.5 py-1.5 text-left text-xs transition ${
                              isBound
                                ? 'bg-amber-100 text-amber-900 font-semibold dark:bg-amber-500/20 dark:text-amber-300'
                                : 'hover:bg-surface2'
                            }`}
                          >
                            <span className="flex items-center gap-1.5">
                              {isBound && <Check className="h-3 w-3" />}
                              {op.name_zh}
                            </span>
                            <span className="text-[11px] text-txtMuted">
                              {op.profession} · ★{op.rarity}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </>
                ) : (
                  <div className="max-h-44 overflow-y-auto divide-y divide-subtle/60 rounded border border-subtle bg-canvas/40">
                    {customVoices.map((cv) => {
                      const isBound = activeBinding.target_kind === 'custom_voice' && activeBinding.target_id === cv.voice_id;
                      return (
                        <div
                          key={cv.voice_id}
                          onClick={() =>
                            patchBinding([
                              {
                                speaker_key: activeBinding.speaker_key,
                                target_kind: 'custom_voice',
                                target_id: cv.voice_id,
                                save_to_global_alias: saveAlias,
                              },
                            ])
                          }
                          className={`flex cursor-pointer items-center justify-between px-2.5 py-2 text-xs ${
                            isBound
                              ? 'bg-amber-100 text-amber-900 font-semibold dark:bg-amber-500/20 dark:text-amber-300'
                              : 'hover:bg-surface2'
                          }`}
                        >
                          <span>{cv.display_name}</span>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              audioEngine.play({
                                url: cv.audio_url,
                                speaker: cv.display_name,
                                text: cv.transcript || '原声试听',
                                source: 'preview',
                              });
                            }}
                            className="text-sky-700 dark:text-cyan-400 hover:underline"
                          >
                            <Volume2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      );
                    })}
                    {customVoices.length === 0 && (
                      <div className="p-3 text-center text-[11px] text-txtMuted">可在「干员音色库」上传旁白/NPC自定义音频</div>
                    )}
                  </div>
                )}
              </div>

              {/* Specific PRTS Voice Clip Picker */}
              {activeBinding.target_kind === 'operator' && opPairs.length > 0 && (
                <label className="block">
                  <span className="mb-1 block text-xs text-txtMuted">参考语音条目（可挑拣特定语气）</span>
                  <select
                    value={activeBinding.override_pair_id}
                    onChange={(e) =>
                      patchBinding([{ speaker_key: activeBinding.speaker_key, override_pair_id: e.target.value }])
                    }
                    className="w-full rounded border border-subtle bg-surface2 px-2 py-1.5 text-xs text-txtPrimary"
                  >
                    <option value="">自动优选（18~75字中文清晰条目）</option>
                    {opPairs.map((p) => (
                      <option key={p.pair_id} value={p.pair_id}>
                        {p.title} · {(p.langs['zh-CN']?.transcript || '').slice(0, 18)}…
                      </option>
                    ))}
                  </select>
                </label>
              )}

              {/* Language & Clone Method */}
              <div className="grid grid-cols-2 gap-2.5">
                <label className="block">
                  <span className="mb-1 block text-xs text-txtMuted">参考音源语言</span>
                  <select
                    value={activeBinding.requested_lang}
                    onChange={(e) =>
                      patchBinding([{ speaker_key: activeBinding.speaker_key, requested_lang: e.target.value }])
                    }
                    className="w-full rounded border border-subtle bg-surface2 px-2 py-1.5 text-xs text-txtPrimary"
                  >
                    <option value="ja">日语优先（输出仍为中文）</option>
                    <option value="zh-CN">中文配音</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-xs text-txtMuted">克隆方式</span>
                  <select
                    value={activeBinding.clone_method}
                    onChange={(e) =>
                      patchBinding([{ speaker_key: activeBinding.speaker_key, clone_method: e.target.value }])
                    }
                    className="w-full rounded border border-subtle bg-surface2 px-2 py-1.5 text-xs text-txtPrimary"
                  >
                    <option value="audio_only">仅音源 (快速稳定)</option>
                    <option value="audio_text">音源 + 对应原文</option>
                  </select>
                </label>
              </div>

              <label className="flex cursor-pointer items-center gap-2 text-xs text-txtMuted">
                <input
                  type="checkbox"
                  checked={saveAlias}
                  onChange={(e) => setSaveAlias(e.target.checked)}
                  className="accent-amber-500"
                />
                记住「{activeBinding.speaker_label}」为全局默认称呼映射
              </label>

              <Button
                className="w-full"
                variant="cyan"
                disabled={auditioningKey === activeBinding.speaker_key}
                onClick={() => handleAudition(activeBinding)}
              >
                <Sparkles className="h-3.5 w-3.5" />
                {auditioningKey === activeBinding.speaker_key ? 'Qwen3 单句克隆推理中…' : '用当前配置试听示例台词'}
              </Button>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
