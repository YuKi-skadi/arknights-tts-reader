import { useState } from 'react';
import {
  ArrowUpToLine,
  Cpu,
  Download,
  Mic,
  Pause,
  Play,
  Power,
  RotateCcw,
  Square,
  Trash2,
  XCircle,
} from 'lucide-react';
import { apiRequest } from '../core/apiClient';
import { useAppStore } from '../stores/useAppStore';
import { Badge, Button, SlideOverDrawer } from '../design-system/Primitives';

export function GlobalTaskDrawer() {
  const open = useAppStore((s) => s.taskDrawerOpen);
  const setOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const compute = useAppStore((s) => s.compute);
  const tasks = useAppStore((s) => s.tasks);
  const queueRunning = useAppStore((s) => s.queueRunning);
  const queuePaused = useAppStore((s) => s.queuePaused);
  const autoShutdown = useAppStore((s) => s.autoShutdownEnabled);
  const shutdownCountdown = useAppStore((s) => s.shutdownCountdown);
  const refreshTasks = useAppStore((s) => s.refreshTasks);
  const refreshCompute = useAppStore((s) => s.refreshCompute);
  const pushToast = useAppStore((s) => s.pushToast);

  const [tab, setTab] = useState<'active' | 'attention' | 'completed'>('active');
  const [releasing, setReleasing] = useState(false);

  const queuedCount = tasks.filter((t) => t.status === 'queued').length;
  const filtered = tasks.filter((t) => {
    if (tab === 'active') return ['queued', 'running', 'paused'].includes(t.status);
    if (tab === 'attention') return ['partial', 'failed', 'cancelled'].includes(t.status);
    return t.status === 'completed';
  });

  const handleReleaseVram = async () => {
    setReleasing(true);
    try {
      await apiRequest('/api/v1/compute/release-vram', { method: 'POST' });
      await refreshCompute();
      pushToast('已安全卸载 Qwen3 模型并释放显存', 'success');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setReleasing(false);
    }
  };

  const controlQueue = async (action: string) => {
    try {
      await apiRequest('/api/v1/tasks/queue/control', {
        method: 'POST',
        body: JSON.stringify({ action }),
      });
      await refreshTasks();
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const controlTask = async (taskId: string, action: string) => {
    try {
      await apiRequest(`/api/v1/tasks/${taskId}/control`, {
        method: 'POST',
        body: JSON.stringify({ action }),
      });
      await refreshTasks();
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const toggleAutoShutdown = async (enabled: boolean) => {
    try {
      await apiRequest('/api/v1/tasks/auto-shutdown', {
        method: 'PUT',
        body: JSON.stringify({ enabled }),
      });
      await refreshTasks();
      pushToast(enabled ? '已启用：本轮任务全部完成后 60 秒自动关机' : '已关闭自动关机', 'info');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const cancelCountdown = async () => {
    await apiRequest('/api/v1/tasks/auto-shutdown', {
      method: 'PUT',
      body: JSON.stringify({ cancel_countdown: true }),
    });
    pushToast('已取消自动关机倒计时', 'success');
  };

  const vramPct =
    compute && compute.vram_total_mb > 0
      ? Math.min(100, Math.round((compute.vram_used_mb / compute.vram_total_mb) * 100))
      : 0;

  return (
    <SlideOverDrawer
      open={open}
      onClose={() => setOpen(false)}
      title="全局任务与算力中心"
      subtitle="统一管控 PRTS 下载、音源预取、断点语音合成与 GPU 显存驻留"
      widthClass="w-[480px]"
      footer={
        <div className="space-y-2.5">
          {shutdownCountdown > 0 && (
            <div className="flex items-center justify-between rounded border border-red-500/50 bg-red-950/60 px-3 py-2 text-xs text-red-200">
              <span className="font-semibold tabular-nums">⚠ 系统将在 {shutdownCountdown} 秒后自动关机</span>
              <Button size="xs" variant="danger" onClick={cancelCountdown}>
                立即取消
              </Button>
            </div>
          )}
          <div className="flex items-center justify-between gap-2">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-txtMuted">
              <input
                type="checkbox"
                checked={autoShutdown}
                onChange={(e) => toggleAutoShutdown(e.target.checked)}
                className="accent-amber-500"
              />
              <Power className="h-3.5 w-3.5 text-amber-400" />
              队列跑完后自动关机
            </label>
            <div className="flex items-center gap-1.5">
              {!queueRunning ? (
                <Button size="xs" variant="primary" disabled={queuedCount === 0} onClick={() => controlQueue('start')}>
                  <Play className="h-3 w-3" /> 开始队列 ({queuedCount})
                </Button>
              ) : queuePaused ? (
                <Button size="xs" variant="primary" onClick={() => controlQueue('resume')}>
                  <Play className="h-3 w-3" /> 继续队列
                </Button>
              ) : (
                <Button size="xs" variant="secondary" onClick={() => controlQueue('pause')}>
                  <Pause className="h-3 w-3" /> 暂停
                </Button>
              )}
              <Button size="xs" variant="danger" disabled={!queueRunning && queuedCount === 0} onClick={() => controlQueue('stop_all')}>
                <Square className="h-3 w-3" /> 停止
              </Button>
            </div>
          </div>
        </div>
      }
    >
      {/* Compute Card */}
      <div className="rhodes-card mb-4 p-3.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-sky-700 dark:text-cyan-400" />
            <span className="text-xs font-semibold text-txtPrimary">Qwen3 GPU 算力状态</span>
            <Badge tone={compute?.state === 'idle' ? 'neutral' : compute?.state === 'busy' ? 'amber' : 'cyan'}>
              {compute?.state === 'idle'
                ? '空闲未加载'
                : compute?.state === 'loading'
                  ? '加载模型中'
                  : compute?.state === 'busy'
                    ? `推理中 · ${compute.loaded_model}`
                    : `已驻留 · ${compute?.loaded_model}`}
            </Badge>
          </div>
          <Button size="xs" variant="secondary" disabled={releasing || compute?.state === 'idle'} onClick={handleReleaseVram}>
            {releasing ? '释放中…' : '释放显存'}
          </Button>
        </div>
        <div className="mt-3">
          <div className="mb-1 flex justify-between text-[11px] text-txtMuted tabular-nums">
            <span>
              后端：
              {compute?.backend === 'cpu'
                ? 'CPU (无加速)'
                : compute?.backend === 'mps'
                  ? 'Apple MPS'
                  : (compute?.backend || 'auto').toUpperCase()}
              {compute?.attn_implementation ? ` (${compute.attn_implementation})` : ''} · 音色缓存：
              {compute?.cached_prompts ?? 0}/{compute?.max_cached_prompts ?? 64}
              {(compute?.disk_cached_prompts ?? 0) > 0 ? ` · 硬盘 ${compute?.disk_cached_prompts}` : ''}
            </span>
            <span>
              {compute?.backend === 'cpu'
                ? 'CPU 模式（不占显存）'
                : `${compute?.vram_used_mb ?? 0} / ${compute?.vram_total_mb ?? 0} MB`}
            </span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface2">
            <div className="h-full bg-sky-600 dark:bg-cyan-400 transition-all" style={{ width: `${vramPct}%` }} />
          </div>
        </div>
      </div>

      {/* Filter Tabs */}
      <div className="mb-3 flex gap-1.5 rounded border border-subtle bg-surface2 p-1 text-xs">
        {(
          [
            ['active', '排队 / 进行中'],
            ['attention', '需关注 / 失败'],
            ['completed', '已完成'],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`flex-1 rounded py-1.5 font-medium transition ${
              tab === key ? 'bg-surface1 text-amber-800 dark:text-amber-400 shadow-sm' : 'text-txtMuted hover:text-txtPrimary'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Manual-start ready banner */}
      {!queueRunning && queuedCount > 0 && (
        <div className="mb-3 flex items-center justify-between gap-2 rounded border border-amber-400 bg-amber-100/90 px-3 py-2 text-xs text-amber-950 dark:border-amber-500/45 dark:bg-amber-500/15 dark:text-amber-200">
          <span>队列已有 <b>{queuedCount}</b> 个待执行任务，排好顺序后点击右侧按钮统一开始。</span>
          <Button size="xs" variant="primary" className="shrink-0" onClick={() => controlQueue('start')}>
            <Play className="h-3 w-3" /> 立即开始
          </Button>
        </div>
      )}

      {/* Task List */}
      <div className="space-y-2.5">
        {filtered.length === 0 && (
          <div className="rounded border border-dashed border-subtle py-10 text-center text-xs text-txtMuted">
            当前分类暂无任务
          </div>
        )}
        {filtered.map((task) => {
          const pct = task.progress_total > 0 ? Math.round((task.progress_done / task.progress_total) * 100) : 0;
          const Icon = task.task_type === 'story_download' ? Download : Mic;
          return (
            <div key={task.task_id} className="rounded border border-subtle bg-surface2/60 p-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <Icon className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                  <span className="truncate text-xs font-medium text-txtPrimary">{task.title}</span>
                </div>
                <Badge
                  tone={
                    task.status === 'completed'
                      ? 'green'
                      : task.status === 'running'
                        ? 'amber'
                        : task.status === 'paused'
                          ? 'cyan'
                          : task.status === 'failed' || task.status === 'partial'
                            ? 'red'
                            : 'neutral'
                  }
                >
                  {task.status === 'running'
                    ? '运行中'
                    : task.status === 'paused'
                      ? '已暂停'
                      : task.status === 'queued'
                        ? '排队中'
                        : task.status === 'completed'
                          ? '已完成'
                          : task.status === 'cancelled'
                            ? '已停止'
                            : task.status === 'partial'
                              ? '部分完成'
                              : task.status === 'failed'
                                ? '失败'
                                : task.status}
                </Badge>
              </div>
              <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-canvas">
                <div className="h-full bg-amber-500 transition-all" style={{ width: `${pct}%` }} />
              </div>
              <div className="mt-1.5 flex items-center justify-between text-[11px] text-txtMuted">
                <span className="truncate pr-2">{task.current_step}</span>
                <span className="shrink-0 font-mono tabular-nums">
                  {task.progress_done}/{task.progress_total} ({pct}%)
                </span>
              </div>
              {task.error_summary && (
                <p className="mt-1.5 rounded border border-red-300 bg-red-50 px-2 py-1 text-[11px] text-red-800 dark:border-red-500/40 dark:bg-red-950/50 dark:text-red-300">
                  {task.error_summary}
                </p>
              )}
              <div className="mt-2 flex justify-end gap-1">
                {task.status === 'queued' && (
                  <Button size="xs" variant="ghost" onClick={() => controlTask(task.task_id, 'move_top')}>
                    <ArrowUpToLine className="h-3 w-3" /> 置顶
                  </Button>
                )}
                {['queued', 'running', 'paused'].includes(task.status) && (
                  <Button size="xs" variant="ghost" onClick={() => controlTask(task.task_id, 'cancel')}>
                    <XCircle className="h-3 w-3" /> 取消
                  </Button>
                )}
                {['partial', 'failed', 'cancelled'].includes(task.status) && (
                  <Button size="xs" variant="cyan" onClick={() => controlTask(task.task_id, 'resume_task')}>
                    <RotateCcw className="h-3 w-3" /> {task.status === 'cancelled' ? '断点继续' : '补跑失败项'}
                  </Button>
                )}
                {!['running', 'paused'].includes(task.status) && (
                  <Button size="xs" variant="ghost" onClick={() => controlTask(task.task_id, 'delete_record')}>
                    <Trash2 className="h-3 w-3" />
                  </Button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </SlideOverDrawer>
  );
}
