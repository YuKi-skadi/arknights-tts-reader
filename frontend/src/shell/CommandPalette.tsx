import { useEffect, useState } from 'react';
import { Command, Cpu, Maximize2, Search } from 'lucide-react';
import { apiRequest } from '../core/apiClient';
import { moduleRegistry } from '../core/moduleRegistry';
import { nativeBridge } from '../core/nativeBridge';
import { useAppStore } from '../stores/useAppStore';

export function CommandPalette() {
  const open = useAppStore((s) => s.commandPaletteOpen);
  const setOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const setTheaterImmersive = useAppStore((s) => s.setTheaterImmersive);
  const pushToast = useAppStore((s) => s.pushToast);
  const [query, setQuery] = useState('');

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen(!useAppStore.getState().commandPaletteOpen);
      } else if (e.key === 'Escape' && useAppStore.getState().commandPaletteOpen) {
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [setOpen]);

  if (!open) return null;

  const q = query.trim().toLowerCase();
  const actions = [
    ...moduleRegistry.list().map((m) => ({
      id: `mod:${m.id}`,
      label: `切换到：${m.title}`,
      hint: m.subtitle,
      icon: m.icon,
      run: () => setActiveModule(m.id),
    })),
    {
      id: 'act:tasks',
      label: '打开全局任务与算力抽屉',
      hint: '查看队列进度与显存占用',
      icon: Command,
      run: () => setTaskDrawerOpen(true),
    },
    {
      id: 'act:release',
      label: '立即释放 Qwen3 GPU 显存',
      hint: '安全退出 Sidecar 归还显存',
      icon: Cpu,
      run: async () => {
        try {
          await apiRequest('/api/v1/compute/release-vram', { method: 'POST' });
          pushToast('已释放 GPU 显存', 'success');
        } catch (err) {
          pushToast((err as Error).message, 'error');
        }
      },
    },
    {
      id: 'act:fullscreen',
      label: '切换剧场沉浸全屏 (F11)',
      hint: '进入剧情剧场并切换全屏模式',
      icon: Maximize2,
      run: async () => {
        setActiveModule('story-theater');
        const next = await nativeBridge.toggleFullscreen();
        setTheaterImmersive(next);
      },
    },
  ].filter((a) => !q || a.label.toLowerCase().includes(q) || a.hint.toLowerCase().includes(q));

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center pt-20">
      <div className="fixed inset-0 bg-black/55 backdrop-blur-sm" onClick={() => setOpen(false)} />
      <div className="relative z-10 w-[520px] max-w-[92vw] overflow-hidden rounded-lg border border-subtle bg-surface1 shadow-2xl">
        <div className="flex items-center gap-2 border-b border-subtle px-3.5 py-2.5">
          <Search className="h-4 w-4 text-amber-400" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="输入工作区名或快捷指令（Esc 关闭）…"
            className="flex-1 bg-transparent text-sm text-txtPrimary outline-none placeholder:text-txtMuted"
          />
        </div>
        <div className="max-h-80 overflow-y-auto p-1.5">
          {actions.map((act) => {
            const Icon = act.icon;
            return (
              <button
                key={act.id}
                onClick={() => {
                  act.run();
                  setOpen(false);
                  setQuery('');
                }}
                className="flex w-full items-center gap-3 rounded px-3 py-2 text-left text-xs hover:bg-surface2"
              >
                <Icon className="h-4 w-4 text-amber-400" />
                <div className="min-w-0 flex-1">
                  <div className="font-medium text-txtPrimary">{act.label}</div>
                  <div className="truncate text-[11px] text-txtMuted">{act.hint}</div>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
