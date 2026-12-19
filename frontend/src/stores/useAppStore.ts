import { create } from 'zustand';
import type {
  AppSettings,
  ComputeStatus,
  EngineDescriptor,
  TaskItem,
} from '../types/api';
import { apiRequest } from '../core/apiClient';
import { audioEngine } from '../core/audioEngine';
import { nativeBridge } from '../core/nativeBridge';

export interface ToastItem {
  id: string;
  kind: 'info' | 'success' | 'error';
  message: string;
}

export interface TheaterLaunchTarget {
  collectionId?: string;
  chapterId?: string;
  packId?: string;
}

interface AppStore {
  booted: boolean;
  isDesktopShell: boolean;
  activeModule: string;
  activeCastProjectId: string | null;
  theaterLaunchTarget: TheaterLaunchTarget | null;
  theaterImmersive: boolean;
  railExpanded: boolean;
  taskDrawerOpen: boolean;
  commandPaletteOpen: boolean;

  compute: ComputeStatus | null;
  tasks: TaskItem[];
  queueRunning: boolean;
  queuePaused: boolean;
  autoShutdownEnabled: boolean;
  shutdownCountdown: number;
  engines: EngineDescriptor[];
  settings: AppSettings | null;
  toasts: ToastItem[];

  setBooted: (isDesktop: boolean) => void;
  setActiveModule: (id: string) => void;
  openCastProject: (projectId: string) => void;
  clearActiveCastProject: () => void;
  openStoryTheater: (target: TheaterLaunchTarget) => void;
  clearTheaterLaunchTarget: () => void;
  setTheaterImmersive: (immersive: boolean) => void;
  toggleRail: () => void;
  setTaskDrawerOpen: (open: boolean) => void;
  setCommandPaletteOpen: (open: boolean) => void;

  setCompute: (c: ComputeStatus) => void;
  upsertTask: (t: TaskItem) => void;
  setQueueState: (running: boolean, paused: boolean) => void;
  setShutdownCountdown: (active: boolean, seconds: number) => void;
  setSettings: (s: AppSettings) => void;

  refreshAll: () => Promise<void>;
  refreshTasks: () => Promise<void>;
  refreshCompute: () => Promise<void>;
  updateSettings: (patch: Partial<AppSettings>) => Promise<void>;
  pushToast: (message: string, kind?: 'info' | 'success' | 'error') => void;
  dismissToast: (id: string) => void;
}

export const useAppStore = create<AppStore>((set, get) => ({
  booted: false,
  isDesktopShell: false,
  activeModule: 'story-hub',
  activeCastProjectId: null,
  theaterLaunchTarget: null,
  theaterImmersive: false,
  railExpanded: true,
  taskDrawerOpen: false,
  commandPaletteOpen: false,

  compute: null,
  tasks: [],
  queueRunning: false,
  queuePaused: false,
  autoShutdownEnabled: false,
  shutdownCountdown: 0,
  engines: [],
  settings: null,
  toasts: [],

  setBooted: (isDesktop) => set({ booted: true, isDesktopShell: isDesktop }),
  setActiveModule: (id) =>
    set((s) => ({
      activeModule: id,
      theaterImmersive: id === 'story-theater' ? s.theaterImmersive : false,
    })),
  openCastProject: (projectId) =>
    set({ activeCastProjectId: projectId, activeModule: 'cast-studio', theaterImmersive: false }),
  clearActiveCastProject: () => set({ activeCastProjectId: null }),
  openStoryTheater: (target) =>
    set({ theaterLaunchTarget: target, activeModule: 'story-theater' }),
  clearTheaterLaunchTarget: () => set({ theaterLaunchTarget: null }),
  setTheaterImmersive: (theaterImmersive) => set({ theaterImmersive }),
  toggleRail: () => set((s) => ({ railExpanded: !s.railExpanded })),
  setTaskDrawerOpen: (open) => set({ taskDrawerOpen: open }),
  setCommandPaletteOpen: (open) => set({ commandPaletteOpen: open }),

  setCompute: (compute) => set({ compute }),
  upsertTask: (task) =>
    set((state) => {
      if (task.deleted) {
        return { tasks: state.tasks.filter((x) => x.task_id !== task.task_id) };
      }
      const idx = state.tasks.findIndex((x) => x.task_id === task.task_id);
      if (idx === -1) {
        return { tasks: [task, ...state.tasks] };
      }
      const next = [...state.tasks];
      next[idx] = { ...next[idx], ...task };
      return { tasks: next };
    }),
  setQueueState: (queueRunning, queuePaused) => set({ queueRunning, queuePaused }),
  setShutdownCountdown: (active, seconds) => set({ shutdownCountdown: active ? seconds : 0 }),
  setSettings: (settings) => {
    const theme = settings.theme === 'light' ? 'light' : 'dark';
    document.documentElement.classList.toggle('dark', theme === 'dark');
    document.documentElement.classList.toggle('light', theme === 'light');
    nativeBridge.setWindowTheme(theme);
    audioEngine.setRate(settings.playback_rate || 1.0);
    audioEngine.setVolume(settings.playback_volume ?? 1.0);
    set({ settings });
  },

  refreshAll: async () => {
    const [engRes, taskRes, compRes, setRes] = await Promise.all([
      apiRequest<{ engines: EngineDescriptor[] }>('/api/v1/engines').catch(() => ({ engines: [] })),
      apiRequest<{
        items: TaskItem[];
        queue_state?: { running: boolean; paused: boolean };
        auto_shutdown: { enabled: boolean };
      }>('/api/v1/tasks').catch(() => ({
        items: [],
        queue_state: { running: false, paused: false },
        auto_shutdown: { enabled: false },
      })),
      apiRequest<ComputeStatus>('/api/v1/compute/status').catch(() => null),
      apiRequest<{ settings: AppSettings }>('/api/v1/settings').catch(() => null),
    ]);
    set({
      engines: engRes.engines,
      tasks: taskRes.items,
      queueRunning: Boolean(taskRes.queue_state?.running),
      queuePaused: Boolean(taskRes.queue_state?.paused),
      autoShutdownEnabled: Boolean(taskRes.auto_shutdown?.enabled),
      compute: compRes,
    });
    if (setRes?.settings) {
      get().setSettings(setRes.settings);
    }
  },

  refreshTasks: async () => {
    const res = await apiRequest<{
      items: TaskItem[];
      queue_state?: { running: boolean; paused: boolean };
      auto_shutdown: { enabled: boolean };
    }>('/api/v1/tasks');
    set({
      tasks: res.items,
      queueRunning: Boolean(res.queue_state?.running),
      queuePaused: Boolean(res.queue_state?.paused),
      autoShutdownEnabled: Boolean(res.auto_shutdown?.enabled),
    });
  },

  refreshCompute: async () => {
    const res = await apiRequest<ComputeStatus>('/api/v1/compute/status');
    set({ compute: res });
  },

  updateSettings: async (patch) => {
    const res = await apiRequest<{ settings: AppSettings }>('/api/v1/settings', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    });
    get().setSettings(res.settings);
    if ('default_gpu_backend' in patch) {
      await get().refreshCompute().catch(() => {});
    }
  },

  pushToast: (message, kind = 'info') => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    set((s) => ({ toasts: [...s.toasts.slice(-3), { id, kind, message }] }));
    window.setTimeout(() => get().dismissToast(id), 4200);
  },

  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}));
