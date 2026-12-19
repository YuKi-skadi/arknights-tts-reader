import { useEffect, useState } from 'react';
import { Clapperboard, Cpu, ListChecks, Maximize2, PanelLeftClose, PanelLeftOpen, Search } from 'lucide-react';
import { apiRequest, assetUrl } from '../core/apiClient';
import { audioEngine } from '../core/audioEngine';
import { moduleRegistry } from '../core/moduleRegistry';
import { nativeBridge } from '../core/nativeBridge';
import { useAppStore } from '../stores/useAppStore';
import { ToastStack } from '../design-system/Primitives';
import { CommandPalette } from './CommandPalette';
import { GlobalTaskDrawer } from './GlobalTaskDrawer';

export function StudioShell() {
  const activeModule = useAppStore((s) => s.activeModule);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const clearActiveCastProject = useAppStore((s) => s.clearActiveCastProject);
  const railExpanded = useAppStore((s) => s.railExpanded);
  const toggleRail = useAppStore((s) => s.toggleRail);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const setCommandPaletteOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const theaterImmersive = useAppStore((s) => s.theaterImmersive);
  const setTheaterImmersive = useAppStore((s) => s.setTheaterImmersive);
  const compute = useAppStore((s) => s.compute);
  const tasks = useAppStore((s) => s.tasks);
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const [sidebarList, setSidebarList] = useState<string[]>([]);
  const [theaterEverOpened, setTheaterEverOpened] = useState(activeModule === 'story-theater');

  const immersiveStage = activeModule === 'story-theater' && theaterImmersive;

  useEffect(() => {
    if (activeModule === 'story-theater') {
      setTheaterEverOpened(true);
    }
  }, [activeModule]);

  useEffect(() => {
    audioEngine.stop();
  }, [activeModule]);

  // Global Esc safety net: always allow exiting fullscreen even outside chapter playback
  useEffect(() => {
    if (!theaterImmersive) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && activeModule !== 'story-theater') {
        void nativeBridge.toggleFullscreen().then((actual) => setTheaterImmersive(actual));
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeModule, setTheaterImmersive, theaterImmersive]);

  useEffect(() => {
    if (!settings?.custom_sidebar_image) {
      setSidebarList([]);
      return;
    }
    apiRequest<{ items: { filename: string }[] }>('/api/v1/settings/sidebar-images')
      .then((res) => setSidebarList(res.items.map((it) => it.filename)))
      .catch(() => {});
  }, [settings?.custom_sidebar_image]);

  const handleCycleSidebarImage = () => {
    if (sidebarList.length < 2 || !settings?.custom_sidebar_image) return;
    const idx = sidebarList.indexOf(settings.custom_sidebar_image);
    const next = sidebarList[(idx + 1) % sidebarList.length];
    if (next) {
      updateSettings({ custom_sidebar_image: next }).catch(() => {});
    }
  };

  const primaryModules = moduleRegistry.list('primary');
  const utilityModules = moduleRegistry.list('utility');
  const currentMod = moduleRegistry.get(activeModule) || primaryModules[0];
  const TheaterComponent = moduleRegistry.get('story-theater')?.component;
  const ActiveComponent = activeModule === 'story-theater' ? null : currentMod?.component;

  const activeTasks = tasks.filter((t) => ['queued', 'running', 'paused'].includes(t.status));
  const runningTask = activeTasks.find((t) => t.status === 'running');
  const runningPct =
    runningTask && runningTask.progress_total > 0
      ? Math.round((runningTask.progress_done / runningTask.progress_total) * 100)
      : null;

  return (
    <div className="flex h-full flex-col bg-canvas text-txtPrimary">
      {/* Top Tactical Bar */}
      {!immersiveStage && (
      <header className="flex h-[46px] shrink-0 items-center justify-between gap-3 border-b border-subtle bg-surface1 px-4">
        <div className="flex items-center gap-2.5">
          <button
            onClick={toggleRail}
            className="rounded p-1 text-txtMuted hover:bg-surface2 hover:text-txtPrimary"
            title="折叠/展开导航栏"
          >
            {railExpanded ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}
          </button>
          <div className="flex items-center gap-2">
            <span className="h-2.5 w-2.5 rotate-45 bg-amber-500" />
            <span className="text-xs font-bold tracking-wider text-txtPrimary">ARKNIGHTS TTS STUDIO</span>
            <span className="rounded bg-amber-100 px-1.5 py-0.5 font-mono text-[10px] font-bold text-amber-800 dark:bg-amber-500/15 dark:text-amber-400">2.1</span>
          </div>
          {currentMod && (
            <span className="hidden text-xs text-txtMuted md:inline">
              · {currentMod.title} <span className="opacity-65">({currentMod.subtitle})</span>
            </span>
          )}
        </div>

        {/* Center Command Palette Trigger */}
        <button
          onClick={() => setCommandPaletteOpen(true)}
          className="hidden w-64 items-center justify-between rounded border border-subtle bg-surface2 px-2.5 py-1 text-xs text-txtMuted hover:border-amber-500/60 lg:flex"
        >
          <span className="flex items-center gap-1.5">
            <Search className="h-3.5 w-3.5" /> 快捷跳转 / 指令…
          </span>
          <kbd className="rounded bg-canvas px-1.5 py-0.5 font-mono text-[10px]">Ctrl K</kbd>
        </button>

        {/* Right Persistent Compute & Tasks Pills */}
        <div className="flex items-center gap-2">
          <button
            onClick={() => setTaskDrawerOpen(true)}
            className="flex items-center gap-1.5 rounded border border-subtle bg-surface2 px-2.5 py-1 text-xs transition hover:border-cyan-400/60"
            title="点击管理 GPU 显存与任务中心"
          >
            <Cpu className={`h-3.5 w-3.5 ${compute?.state && compute.state !== 'idle' ? 'text-cyan-400' : 'text-txtMuted'}`} />
            <span className="font-mono text-[11px] tabular-nums">
              {compute?.state && compute.state !== 'idle'
                ? `${compute.loaded_model} · ${(compute.vram_used_mb / 1024).toFixed(1)}G`
                : 'GPU 空闲'}
            </span>
          </button>

          <button
            onClick={() => setTaskDrawerOpen(true)}
            className={`flex items-center gap-1.5 rounded border px-2.5 py-1 text-xs transition ${
              activeTasks.length > 0
                ? 'border-amber-400 bg-amber-100 text-amber-900 font-medium dark:border-amber-500/50 dark:bg-amber-500/15 dark:text-amber-300'
                : 'border-subtle bg-surface2 text-txtPrimary hover:border-amber-500/60'
            }`}
          >
            <ListChecks className="h-3.5 w-3.5" />
            <span className="font-mono text-[11px] tabular-nums">
              {runningPct !== null ? `合成 ${runningPct}%` : `任务 (${activeTasks.length})`}
            </span>
          </button>

          <button
            onClick={async () => {
              if (activeModule !== 'story-theater') {
                setActiveModule('story-theater');
              } else {
                const next = await nativeBridge.toggleFullscreen();
                setTheaterImmersive(next);
              }
            }}
            className="flex items-center gap-1.5 rounded border border-subtle bg-surface2 px-2.5 py-1 text-xs text-txtMuted hover:border-amber-500/60 hover:text-txtPrimary"
            title={activeModule === 'story-theater' ? '切换剧场沉浸全屏 (F11)' : '直接进入剧情剧场'}
          >
            {activeModule === 'story-theater' ? <Maximize2 className="h-3.5 w-3.5" /> : <Clapperboard className="h-3.5 w-3.5" />}
            <span className="hidden sm:inline">{activeModule === 'story-theater' ? '全屏' : '剧情剧场'}</span>
          </button>
        </div>
      </header>
      )}

      {/* Main Middle Row: Left Rail + Active Workspace */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {!immersiveStage && (
        <nav
          className={`flex shrink-0 flex-col border-r border-subtle bg-surface1/90 transition-all ${
            railExpanded ? 'w-[184px]' : 'w-[62px]'
          }`}
        >
          <div className="shrink-0 p-2 space-y-1">
            {primaryModules.map((mod) => {
              const Icon = mod.icon;
              const active = mod.id === activeModule;
              return (
                <button
                  key={mod.id}
                  onClick={() => {
                    if (mod.id === 'cast-studio') clearActiveCastProject();
                    setActiveModule(mod.id);
                  }}
                  title={mod.title}
                  className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition ${
                    active
                      ? 'bg-amber-100 text-amber-900 border border-amber-400 dark:bg-amber-500/15 dark:text-amber-400 dark:border-amber-500/40'
                      : 'border border-transparent text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {railExpanded && <span className="truncate">{mod.title}</span>}
                </button>
              );
            })}
          </div>

          {/* Adaptive Middle-Bottom Custom Image / GIF Slot */}
          <div className="flex min-h-0 flex-1 flex-col justify-end overflow-hidden px-2 py-2">
            {railExpanded && settings?.custom_sidebar_image && (
              <div
                onClick={handleCycleSidebarImage}
                title={sidebarList.length > 1 ? '点击切换下一张侧栏图片 / GIF' : '可在「系统设置」更换或调整尺寸'}
                className={`group flex min-h-0 w-full flex-col items-center justify-end overflow-hidden rounded-md border border-subtle/60 bg-canvas/35 p-1.5 transition ${
                  sidebarList.length > 1 ? 'cursor-pointer hover:border-amber-500/60' : ''
                }`}
                style={{ maxHeight: `${Math.max(100, Math.min(440, settings.sidebar_image_height ?? 260))}px` }}
              >
                <div className="relative flex min-h-0 w-full flex-1 items-center justify-center overflow-hidden rounded">
                  <img
                    src={assetUrl(
                      `/api/v1/settings/sidebar-image/file?name=${encodeURIComponent(settings.custom_sidebar_image)}`,
                    )}
                    alt="Sidebar Art"
                    className={`select-none ${
                      settings.sidebar_image_fit === 'cover'
                        ? 'h-full w-full object-cover'
                        : 'max-h-full max-w-full object-contain'
                    }`}
                    style={{ opacity: settings.sidebar_image_opacity ?? 1 }}
                  />
                  {sidebarList.length > 1 && (
                    <span className="pointer-events-none absolute bottom-1 right-1 rounded bg-black/60 px-1.5 py-0.5 font-mono text-[9px] text-white opacity-0 transition group-hover:opacity-100">
                      {Math.max(1, sidebarList.indexOf(settings.custom_sidebar_image) + 1)}/{sidebarList.length}
                    </span>
                  )}
                </div>
                {settings.sidebar_image_caption?.trim() && (
                  <p className="mt-1 w-full truncate text-center text-[10px] text-txtMuted">
                    {settings.sidebar_image_caption.trim()}
                  </p>
                )}
              </div>
            )}
          </div>

          {/* Bottom Utility Modules */}
          <div className="shrink-0 p-2 pt-0">
            <div className="border-t border-subtle pt-2 space-y-1">
              {utilityModules.map((mod) => {
                const Icon = mod.icon;
                const active = mod.id === activeModule;
                return (
                  <button
                    key={mod.id}
                    onClick={() => {
                    if (mod.id === 'cast-studio') clearActiveCastProject();
                    setActiveModule(mod.id);
                  }}
                    title={mod.title}
                    className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition ${
                      active
                        ? 'bg-amber-500/15 text-amber-400 border border-amber-500/40'
                        : 'border border-transparent text-txtMuted hover:bg-surface2 hover:text-txtPrimary'
                    }`}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    {railExpanded && <span className="truncate">{mod.title}</span>}
                  </button>
                );
              })}
            </div>
          </div>
        </nav>
        )}

        <main className="min-w-0 flex-1 overflow-hidden">
          {theaterEverOpened && TheaterComponent && (
            <div className={activeModule === 'story-theater' ? 'h-full w-full' : 'hidden'}>
              <TheaterComponent />
            </div>
          )}
          {ActiveComponent && (
            <div className="h-full w-full">
              <ActiveComponent />
            </div>
          )}
        </main>
      </div>

      <GlobalTaskDrawer />
      <CommandPalette />
      <ToastStack />
    </div>
  );
}
