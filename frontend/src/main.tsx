import React, { useEffect } from 'react';
import ReactDOM from 'react-dom/client';
import { BookOpen, Clapperboard, HardDrive, Mic2, Settings, Theater } from 'lucide-react';
import './styles.css';
import { configureApi } from './core/apiClient';
import { moduleRegistry } from './core/moduleRegistry';
import { nativeBridge } from './core/nativeBridge';
import { wsEventBus } from './core/wsEventBus';
import { useAppStore } from './stores/useAppStore';
import { StudioShell } from './shell/StudioShell';
import { StoryHubModule } from './modules/story-hub/StoryHubModule';
import { CastStudioModule } from './modules/cast-studio/CastStudioModule';
import { VoiceBankModule } from './modules/voice-bank/VoiceBankModule';
import { StoryTheaterModule } from './modules/story-theater/StoryTheaterModule';
import { StorageModule } from './modules/storage/StorageModule';
import { SettingsModule } from './modules/settings/SettingsModule';

moduleRegistry.register({
  id: 'story-hub',
  title: '剧目书架',
  shortTitle: '书架',
  subtitle: 'PRTS 剧目获取 · 自定义文本 · 2步极速合成',
  icon: BookOpen,
  section: 'primary',
  order: 10,
  component: StoryHubModule,
});
moduleRegistry.register({
  id: 'cast-studio',
  title: '剧目配音台',
  shortTitle: '配音',
  subtitle: '沉浸多角色克隆编排 · 单句实时试听',
  icon: Theater,
  section: 'primary',
  order: 20,
  component: CastStudioModule,
});
moduleRegistry.register({
  id: 'voice-bank',
  title: '干员音色库',
  shortTitle: '音色',
  subtitle: 'PRTS 干员档案 · 语音记录挑拣 · 自定义样本',
  icon: Mic2,
  section: 'primary',
  order: 30,
  component: VoiceBankModule,
});
moduleRegistry.register({
  id: 'story-theater',
  title: '剧情剧场',
  shortTitle: '剧场',
  subtitle: 'PRTS AVG 视听还原 · 三轨混音 · LOG 与 2×快进',
  icon: Clapperboard,
  section: 'primary',
  order: 40,
  component: StoryTheaterModule,
});
moduleRegistry.register({
  id: 'storage',
  title: '存储与语音包',
  shortTitle: '存储',
  subtitle: 'SHA-256 资产池 · 导出与安全删除',
  icon: HardDrive,
  section: 'primary',
  order: 50,
  component: StorageModule,
});
moduleRegistry.register({
  id: 'settings',
  title: '系统设置',
  shortTitle: '设置',
  subtitle: '算力体检 · 剧场播放与混音 · 主题与看板立绘',
  icon: Settings,
  section: 'utility',
  order: 90,
  component: SettingsModule,
});

function RootApp() {
  const booted = useAppStore((s) => s.booted);
  const setBooted = useAppStore((s) => s.setBooted);
  const refreshAll = useAppStore((s) => s.refreshAll);

  useEffect(() => {
    let mounted = true;
    (async () => {
      const info = await nativeBridge.init();
      configureApi(info.apiBaseUrl, info.sessionToken);
      const isShell = info.isDesktopShell || (await nativeBridge.probeHttpShell());
      wsEventBus.start();
      await refreshAll();
      if (mounted) setBooted(isShell);
    })();
    return () => {
      mounted = false;
    };
  }, [refreshAll, setBooted]);

  if (!booted) {
    return (
      <div className="flex h-full items-center justify-center bg-canvas text-xs text-txtMuted">
        正在初始化 Arknights TTS Studio 2.0…
      </div>
    );
  }
  return <StudioShell />;
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <RootApp />
  </React.StrictMode>,
);
