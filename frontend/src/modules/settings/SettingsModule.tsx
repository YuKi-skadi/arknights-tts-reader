import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Clapperboard, Cpu, Image as ImageIcon, Keyboard, Moon, Plus, Sun, Trash2, X, XCircle } from 'lucide-react';
import { apiRequest, assetUrl } from '../../core/apiClient';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button } from '../../design-system/Primitives';

interface SidebarImageItem {
  filename: string;
  is_gif: boolean;
  size_bytes: number;
  url: string;
}

function formatBackendLabel(backend?: string): string {
  switch ((backend || '').toLowerCase()) {
    case 'cuda':
      return 'NVIDIA CUDA';
    case 'rocm':
      return 'AMD ROCm';
    case 'mps':
      return 'Apple MPS (M 系列)';
    case 'cpu':
      return '仅 CPU（无 GPU 加速）';
    case 'auto':
      return '自动识别';
    default:
      return (backend || 'AUTO').toUpperCase();
  }
}

export function SettingsModule() {
  const settings = useAppStore((s) => s.settings);
  const compute = useAppStore((s) => s.compute);
  const refreshCompute = useAppStore((s) => s.refreshCompute);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const pushToast = useAppStore((s) => s.pushToast);

  const [sidebarImages, setSidebarImages] = useState<SidebarImageItem[]>([]);
  const [uploading, setUploading] = useState(false);

  const loadSidebarImages = useCallback(async () => {
    try {
      const res = await apiRequest<{ items: SidebarImageItem[]; active: string }>('/api/v1/settings/sidebar-images');
      setSidebarImages(res.items);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    loadSidebarImages();
  }, [loadSidebarImages]);

  if (!settings) return null;
  const diag = compute?.diagnostics;
  const configuredBackend = (settings.default_gpu_backend || 'auto') as 'auto' | 'cuda' | 'rocm' | 'mps' | 'cpu';
  const effectiveBackend = diag?.effective_backend || compute?.backend || diag?.detected_backend || 'cpu';
  const detectedGpus = diag?.detected_gpus ?? [];

  const handleBackendChange = async (next: 'auto' | 'cuda' | 'rocm' | 'mps' | 'cpu') => {
    try {
      await updateSettings({ default_gpu_backend: next });
      pushToast(`已切换 AI 加速框架为：${formatBackendLabel(next)}`, 'success');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handleUploadSidebarImage = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    if (files.length === 0) return;
    setUploading(true);
    try {
      let lastFilename = '';
      for (const file of files) {
        const form = new FormData();
        form.append('file', file);
        const res = await apiRequest<{ filename: string; items: SidebarImageItem[] }>('/api/v1/settings/sidebar-image', {
          method: 'POST',
          body: form,
        });
        lastFilename = res.filename;
        setSidebarImages(res.items);
      }
      if (lastFilename) {
        await updateSettings({ custom_sidebar_image: lastFilename });
      }
      pushToast(files.length > 1 ? `已添加 ${files.length} 张侧栏图片 / GIF` : '已更新侧栏自定义图片 / GIF', 'success');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleDeleteOneSidebarImage = async (filename: string) => {
    try {
      const res = await apiRequest<{ active: string; items: SidebarImageItem[] }>(
        `/api/v1/settings/sidebar-image?name=${encodeURIComponent(filename)}`,
        { method: 'DELETE' },
      );
      setSidebarImages(res.items);
      await updateSettings({ custom_sidebar_image: res.active });
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  const handleClearAllSidebarImages = async () => {
    if (!window.confirm('确定要清空所有已上传的侧栏图片 / GIF 吗？')) return;
    try {
      await apiRequest('/api/v1/settings/sidebar-image', { method: 'DELETE' });
      setSidebarImages([]);
      await updateSettings({ custom_sidebar_image: '' });
      pushToast('已清空侧栏自定义图片', 'info');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    }
  };

  return (
    <div className="mx-auto flex h-full max-w-4xl flex-col gap-4 overflow-y-auto p-5">
      {/* GPU Runtime & Model Health Check */}
      <section className="rhodes-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-sm font-bold text-txtPrimary">
            <Cpu className="h-4 w-4 text-sky-700 dark:text-cyan-400" /> 本地 Qwen3-TTS 算力与模型体检
          </h3>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone="cyan">当前生效：{formatBackendLabel(effectiveBackend)}</Badge>
            <Badge tone="neutral">自动探测：{formatBackendLabel(diag?.detected_backend || 'cpu')}</Badge>
          </div>
        </div>

        {/* Hardware GPU Detection Summary */}
        <div className="rounded border border-subtle bg-surface2/40 px-3 py-2 text-xs text-txtMuted">
          {detectedGpus.length > 0 ? (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="font-semibold text-txtPrimary">已探测硬件显卡：</span>
              {detectedGpus.map((gpu, idx) => (
                <span key={`${gpu.name}-${idx}`} className="inline-flex items-center gap-1 font-mono text-[11px] text-txtPrimary">
                  <span>{gpu.name}</span>
                  <span className="text-txtMuted">
                    ({gpu.vram_mb >= 1024 ? `${(gpu.vram_mb / 1024).toFixed(1)} GB` : `${gpu.vram_mb} MB`} · {gpu.vendor === 'apple' ? '统一内存加速' : gpu.is_discrete ? '独立显卡' : '集成显卡'})
                  </span>
                </span>
              ))}
            </div>
          ) : (
            <span>未探测到受支持的加速硬件（NVIDIA / AMD 独显或 Apple M 系列芯片），自动模式将回退为仅 CPU 运行。</span>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3">
          {[
            ['NVIDIA CUDA 便携运行时', diag?.cuda_runtime_ready],
            ['AMD ROCm 便携运行时', diag?.rocm_runtime_ready],
            ['Apple MPS 便携运行时', diag?.mps_runtime_ready],
            ['Qwen3-TTS 0.6B Base', diag?.model_06b_ready],
            ['Qwen3-TTS 1.7B Base', diag?.model_17b_ready],
            ['Qwen3 Tokenizer 12Hz', diag?.tokenizer_ready],
          ].map(([label, ok]) => (
            <div key={String(label)} className="flex items-center gap-2 rounded border border-subtle bg-surface2/60 px-3 py-2">
              {ok ? <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" /> : <XCircle className="h-4 w-4 shrink-0 text-txtMuted" />}
              <span className={ok ? 'text-txtPrimary' : 'text-txtMuted'}>{String(label)}</span>
            </div>
          ))}
        </div>

        {/* Manual Acceleration Backend Switcher & Idle Unload */}
        <div className="grid grid-cols-1 gap-3 pt-1 text-xs sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-txtMuted">AI 加速框架（支持手动切换）</span>
            <select
              value={configuredBackend}
              onChange={(e) => handleBackendChange(e.target.value as 'auto' | 'cuda' | 'rocm' | 'mps' | 'cpu')}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary"
            >
              <option value="auto">自动识别（N卡→CUDA / A卡→ROCm / M芯片→MPS / 集显→CPU）</option>
              <option value="cuda">NVIDIA CUDA（手动指定 N 卡加速）</option>
              <option value="rocm">AMD ROCm（手动指定 A 卡加速）</option>
              <option value="mps">Apple MPS（手动指定苹果 M 系列芯片加速）</option>
              <option value="cpu">仅 CPU（不使用 GPU 加速框架）</option>
            </select>
            {configuredBackend === 'cuda' && !diag?.cuda_runtime_ready && (
              <p className="mt-1 text-[11px] text-amber-600 dark:text-amber-400">
                提示：当前目录未检测到 runtime_cuda 便携运行时，启动 Qwen3 合成时将会报错。
              </p>
            )}
            {configuredBackend === 'rocm' && !diag?.rocm_runtime_ready && (
              <p className="mt-1 text-[11px] text-amber-600 dark:text-amber-400">
                提示：当前目录未检测到 runtime_rocm 便携运行时，启动 Qwen3 合成时将会报错。
              </p>
            )}
            {configuredBackend === 'mps' && !diag?.mps_runtime_ready && (
              <p className="mt-1 text-[11px] text-amber-600 dark:text-amber-400">
                提示：当前目录未检测到 runtime_mps 便携运行时（仅适用于 macOS Apple Silicon M 系列芯片环境）。
              </p>
            )}
            {effectiveBackend === 'cpu' && (
              <p className="mt-1 text-[11px] text-txtMuted">
                当前使用 CPU 推理模式（无独立 GPU 加速），Qwen3 合成速度较慢；若本机实际有独显，可在上方手动切换。
              </p>
            )}
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">空闲自动释放显存（分钟，0 为不自动卸载）</span>
            <input
              type="number"
              min={0}
              max={120}
              value={settings.vram_idle_unload_minutes}
              onChange={(e) => updateSettings({ vram_idle_unload_minutes: Number(e.target.value) || 0 })}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 font-mono text-txtPrimary"
            />
          </label>
        </div>

        {/* Voice Prompt Disk Cache Toggle & Size Cap */}
        <div className="rounded border border-subtle bg-surface2/40 p-3 text-xs space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex cursor-pointer items-center gap-2 font-medium text-txtPrimary">
              <input
                type="checkbox"
                checked={settings.prompt_disk_cache_enabled ?? true}
                onChange={async (e) => {
                  const enabled = e.target.checked;
                  await updateSettings({ prompt_disk_cache_enabled: enabled });
                  await refreshCompute();
                  pushToast(
                    enabled ? '已开启音色特征硬盘缓存（严格隔离 0.6B / 1.7B）' : '已关闭音色特征硬盘缓存（仅保留内存缓存）',
                    'info',
                  );
                }}
                className="accent-amber-500"
              />
              <span>启用 Qwen3 音色特征（Voice Prompt）硬盘缓存</span>
            </label>
            <Button
              size="xs"
              variant="secondary"
              onClick={async () => {
                try {
                  const res = await apiRequest<{ freed_bytes: number; deleted_files: number }>(
                    '/api/v1/storage/prompt-cache',
                    { method: 'DELETE' },
                  );
                  await refreshCompute();
                  const mb = (res.freed_bytes / (1024 * 1024)).toFixed(2);
                  pushToast(`已清理 ${res.deleted_files} 个音色缓存文件（释放 ${mb} MB）`, 'success');
                } catch (err) {
                  pushToast((err as Error).message, 'error');
                }
              }}
            >
              清空音色缓存
            </Button>
          </div>
          <p className="text-[11px] text-txtMuted">
            开启后会将已提取的干员克隆特征按模型版本（0.6B / 1.7B 独立隔离）缓存在本地硬盘，重启软件或卸载显存后无需重复编码参考音频；CUDA / ROCm / MPS / CPU 全平台通用。
          </p>
          {(settings.prompt_disk_cache_enabled ?? true) && (
            <div className="flex flex-wrap items-center gap-3 pt-0.5">
              <label className="flex items-center gap-2 text-txtMuted">
                <span>硬盘缓存上限（最小 200 MB）：</span>
                <input
                  type="number"
                  min={200}
                  max={4096}
                  step={50}
                  value={Math.max(200, settings.prompt_disk_cache_max_mb ?? 200)}
                  onChange={(e) => {
                    const raw = Number(e.target.value);
                    const clamped = Number.isFinite(raw) ? Math.max(200, Math.min(4096, Math.round(raw))) : 200;
                    void updateSettings({ prompt_disk_cache_max_mb: clamped });
                  }}
                  className="w-24 rounded border border-subtle bg-surface1 px-2 py-1 font-mono text-txtPrimary"
                />
                <span className="font-mono text-txtMuted">MB</span>
              </label>
              <span className="text-[11px] text-txtMuted">超出上限时按最近使用时间自动清理旧缓存</span>
            </div>
          )}
        </div>

        {/* Cross-Speaker Length-Bucketed Batch Inference Toggle & Size */}
        <div className="rounded border border-subtle bg-surface2/40 p-3 text-xs space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex cursor-pointer items-center gap-2 font-medium text-txtPrimary">
              <input
                type="checkbox"
                checked={settings.qwen_batch_enabled ?? true}
                onChange={async (e) => {
                  const enabled = e.target.checked;
                  await updateSettings({ qwen_batch_enabled: enabled });
                  pushToast(
                    enabled
                      ? `已开启批量并行推理（每批 ${Math.max(2, settings.qwen_batch_size ?? 4)} 句，跨角色按字数自动分批）`
                      : '已关闭批量并行推理（改为逐句串行生成）',
                    'info',
                  );
                }}
                className="accent-amber-500"
              />
              <span>启用 Qwen3 批量并行推理（跨角色按字数自动分批）</span>
            </label>
            <Badge tone={(settings.qwen_batch_enabled ?? true) ? 'cyan' : 'neutral'}>
              {(settings.qwen_batch_enabled ?? true)
                ? `当前每批 ${Math.max(2, settings.qwen_batch_size ?? 4)} 句`
                : '逐句串行'}
            </Badge>
          </div>
          <p className="text-[11px] leading-relaxed text-txtMuted">
            <b>说明：</b>逐句生成时显卡核心常处于“吃不饱”的低负载状态。开启后，系统会自动将字数相近的多句台词（支持不同角色混批，避免短句干等长句）打包一次送入 GPU 并行解码，
            <b>不增加模型权重显存</b>，可显著拉高显卡利用率与整章配音速度（CUDA / ROCm 通用）。若某批触发显存不足会自动回退为逐句生成；纯 CPU 模式下自动禁用。
          </p>
          {(settings.qwen_batch_enabled ?? true) && (
            <div className="space-y-1.5 pt-0.5">
              <div className="flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-2 text-txtMuted">
                  <span>单批并行句数（2–12 句）：</span>
                  <input
                    type="number"
                    min={2}
                    max={12}
                    step={1}
                    value={Math.max(2, Math.min(12, settings.qwen_batch_size ?? 4))}
                    onChange={(e) => {
                      const raw = Number(e.target.value);
                      const clamped = Number.isFinite(raw) ? Math.max(2, Math.min(12, Math.round(raw))) : 4;
                      void updateSettings({ qwen_batch_size: clamped });
                    }}
                    className="w-20 rounded border border-subtle bg-surface1 px-2 py-1 font-mono text-txtPrimary"
                  />
                  <span className="font-mono text-txtMuted">句 / 批</span>
                </label>
                <div className="flex items-center gap-1">
                  {[2, 4, 6, 8, 12].map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => void updateSettings({ qwen_batch_size: n })}
                      className={`rounded border px-2 py-0.5 font-mono text-[11px] transition ${
                        (settings.qwen_batch_size ?? 4) === n
                          ? 'border-amber-500 bg-amber-500/20 font-semibold text-amber-700 dark:text-amber-300'
                          : 'border-subtle bg-surface1 text-txtMuted hover:border-amber-500/50 hover:text-txtPrimary'
                      }`}
                    >
                      {n}
                    </button>
                  ))}
                </div>
              </div>
              <p className="text-[11px] text-txtMuted">
                显存参考：6GB 显存建议 2–4 句 · 8–12GB 显存建议 4–6 句 · 16GB+ 显存可设 8–12 句（单批越大，暂停时等待当前批结束的耗时略长）。
              </p>
            </div>
          )}
        </div>
      </section>

      {/* Story Theater Audio Mixing & Playback Settings */}
      <section className="rhodes-card p-4 space-y-3">
        <h3 className="flex items-center gap-2 text-sm font-bold text-txtPrimary">
          <Clapperboard className="h-4 w-4 text-amber-400" /> 剧情剧场 · 三轨混音与自动播放设置
        </h3>
        <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-txtMuted">博士代称（替换剧本中 {'{@nickname}'}）</span>
            <input
              value={settings.doctor_nickname}
              onChange={(e) => updateSettings({ doctor_nickname: e.target.value })}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">长按快进倍率</span>
            <select
              value={settings.theater_fast_forward_rate ?? 2.0}
              onChange={(e) => updateSettings({ theater_fast_forward_rate: parseFloat(e.target.value) })}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary"
            >
              <option value={1.5}>1.5× 轻快浏览</option>
              <option value={2.0}>2.0× 标准快进（默认）</option>
              <option value={2.5}>2.5× 极速略读</option>
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">
              BGM 背景音乐音量（{Math.round((settings.theater_bgm_volume ?? 0.8) * 100)}%）
            </span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={settings.theater_bgm_volume ?? 0.8}
              onChange={(e) => updateSettings({ theater_bgm_volume: parseFloat(e.target.value) })}
              className="w-full accent-amber-500"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">
              SFX 环境音效音量（{Math.round((settings.theater_sfx_volume ?? 0.75) * 100)}%）
            </span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={settings.theater_sfx_volume ?? 0.75}
              onChange={(e) => updateSettings({ theater_sfx_volume: parseFloat(e.target.value) })}
              className="w-full accent-amber-500"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">有配音台词播完后自动停顿（毫秒）</span>
            <input
              type="number"
              min={150}
              max={3000}
              step={50}
              value={settings.theater_auto_delay_ms ?? 600}
              onChange={(e) => updateSettings({ theater_auto_delay_ms: Math.max(150, Number(e.target.value) || 600) })}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 font-mono text-txtPrimary"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">无配音/静音句基础阅读停留（毫秒）</span>
            <input
              type="number"
              min={1000}
              max={6000}
              step={100}
              value={settings.theater_auto_no_voice_base_ms ?? 2200}
              onChange={(e) => updateSettings({ theater_auto_no_voice_base_ms: Math.max(1000, Number(e.target.value) || 2200) })}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 font-mono text-txtPrimary"
            />
          </label>
        </div>
        <label className="flex items-center gap-2 pt-1 text-xs text-txtPrimary">
          <input
            type="checkbox"
            checked={Boolean(settings.theater_bgm_ducking ?? true)}
            onChange={(e) => updateSettings({ theater_bgm_ducking: e.target.checked })}
            className="accent-amber-500"
          />
          角色开口说话时自动压低 BGM 音量（Ducking 闪避）
        </label>
      </section>

      {/* Theater Shortcuts */}
      <section className="rhodes-card p-4 space-y-2.5">
        <h3 className="flex items-center gap-2 text-sm font-bold text-txtPrimary">
          <Keyboard className="h-4 w-4 text-amber-400" /> 剧情剧场交互快捷键
        </h3>
        <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
          {[
            ['下一句台词', '左键 / Space'],
            ['2× 不变调快进', '长按画面 / Ctrl'],
            ['打开 LOG 回顾', 'L / 滚轮上滑'],
            ['沉浸全屏 / 显隐UI', 'F11 / H'],
          ].map(([name, key]) => (
            <div key={name} className="rounded border border-subtle bg-surface2/60 p-2.5">
              <div className="text-[11px] text-txtMuted">{name}</div>
              <div className="mt-1 font-mono font-semibold text-amber-700 dark:text-amber-400">{key}</div>
            </div>
          ))}
        </div>
      </section>

      {/* Theme & Sidebar Custom Image / GIF Slot */}
      <section className="rhodes-card p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-2 text-sm font-bold text-txtPrimary">
              <ImageIcon className="h-4 w-4 text-amber-400" /> 外观主题与左下角自定义看板（图片 / GIF）
            </h3>
            <p className="mt-0.5 text-[11px] text-txtMuted">
              支持 PNG / JPG / WEBP / 动态 GIF，自动等比适配左侧栏尺寸，上传多张后可在侧栏点击切换
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant={settings.theme === 'dark' ? 'primary' : 'secondary'}
              onClick={() => updateSettings({ theme: 'dark' })}
            >
              <Moon className="h-3.5 w-3.5" /> 深色主题
            </Button>
            <Button
              size="sm"
              variant={settings.theme === 'light' ? 'primary' : 'secondary'}
              onClick={() => updateSettings({ theme: 'light' })}
            >
              <Sun className="h-3.5 w-3.5" /> 浅色主题
            </Button>
          </div>
        </div>

        {/* Upload & Gallery */}
        <div className="space-y-2.5 rounded border border-subtle bg-surface2/40 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold text-txtPrimary">
              侧栏看板素材（{sidebarImages.length} 张）
            </span>
            <div className="flex items-center gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-amber-500/50 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-800 hover:bg-amber-500/20 dark:text-amber-300">
                <Plus className="h-3.5 w-3.5" />
                {uploading ? '上传中…' : '添加图片 / GIF'}
                <input
                  type="file"
                  accept=".png,.webp,.jpg,.jpeg,.gif"
                  multiple
                  disabled={uploading}
                  className="hidden"
                  onChange={handleUploadSidebarImage}
                />
              </label>
              {sidebarImages.length > 0 && (
                <Button size="xs" variant="danger" onClick={handleClearAllSidebarImages}>
                  <Trash2 className="h-3.5 w-3.5" /> 清空全部
                </Button>
              )}
            </div>
          </div>

          {sidebarImages.length > 0 ? (
            <div className="grid grid-cols-3 gap-2 sm:grid-cols-5">
              {sidebarImages.map((item) => {
                const active = settings.custom_sidebar_image === item.filename;
                return (
                  <div
                    key={item.filename}
                    onClick={() => updateSettings({ custom_sidebar_image: item.filename })}
                    className={`group relative flex h-24 cursor-pointer items-center justify-center overflow-hidden rounded border p-1 transition ${
                      active
                        ? 'border-amber-500 bg-amber-500/10 ring-1 ring-amber-500/40'
                        : 'border-subtle bg-canvas/50 hover:border-amber-500/50'
                    }`}
                  >
                    <img
                      src={assetUrl(item.url)}
                      alt={item.filename}
                      className="max-h-full max-w-full object-contain"
                    />
                    {item.is_gif && (
                      <span className="absolute bottom-1 left-1 rounded bg-black/70 px-1 py-0.5 font-mono text-[9px] font-bold text-amber-300">
                        GIF
                      </span>
                    )}
                    {active && (
                      <span className="absolute top-1 left-1 rounded bg-amber-500 px-1 py-0.5 text-[9px] font-bold text-slate-950">
                        当前
                      </span>
                    )}
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteOneSidebarImage(item.filename);
                      }}
                      title="删除此图"
                      className="absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-black/70 text-white opacity-0 transition hover:bg-red-500 group-hover:opacity-100"
                    >
                      <X className="h-2.5 w-2.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="rounded border border-dashed border-subtle py-6 text-center text-xs text-txtMuted">
              尚未添加图片或 GIF。点击右上角「添加图片 / GIF」后将自动适配显示在左下角空白区域。
            </div>
          )}
        </div>

        {/* Display Adaptation Controls */}
        <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-txtMuted">尺寸适配方式</span>
            <select
              value={settings.sidebar_image_fit ?? 'contain'}
              onChange={(e) => updateSettings({ sidebar_image_fit: e.target.value as 'contain' | 'cover' })}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary"
            >
              <option value="contain">自动完整适配（等比缩放、不裁切）</option>
              <option value="cover">填满卡片区域（居中裁切）</option>
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">底部小标语（可选，留空隐藏）</span>
            <input
              value={settings.sidebar_image_caption ?? ''}
              onChange={(e) => updateSettings({ sidebar_image_caption: e.target.value })}
              placeholder="例如：博士，今天也要加油"
              maxLength={24}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">
              最大高度上限（{settings.sidebar_image_height ?? 260}px · 窗口缩小时自动缩小）
            </span>
            <input
              type="range"
              min={120}
              max={420}
              step={20}
              value={settings.sidebar_image_height ?? 260}
              onChange={(e) => updateSettings({ sidebar_image_height: parseInt(e.target.value, 10) })}
              className="w-full accent-amber-500"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-txtMuted">
              看板不透明度（{Math.round((settings.sidebar_image_opacity ?? 1) * 100)}%）
            </span>
            <input
              type="range"
              min={0.3}
              max={1}
              step={0.05}
              value={settings.sidebar_image_opacity ?? 1}
              onChange={(e) => updateSettings({ sidebar_image_opacity: parseFloat(e.target.value) })}
              className="w-full accent-amber-500"
            />
          </label>
        </div>
      </section>
    </div>
  );
}
