import { assetUrl } from '../../core/apiClient';
import type { TheaterBgmCue, TheaterSfxCue, TheaterTimelineStep } from '../../types/api';

const PRELOAD_CACHE_LIMIT = 96;

export interface BgmRuntimeState {
  active: boolean;
  playing: boolean;
  key: string;
}

export class TheaterAudioMixer {
  private voiceAudio: HTMLAudioElement;
  private bgmIntroAudio: HTMLAudioElement;
  private bgmLoopAudio: HTMLAudioElement;

  private activeSfx = new Set<HTMLAudioElement>();
  private sfxTimers = new Set<number>();
  private duckFadeRaf: number | null = null;
  private bgmFadeTimer: number | null = null;

  private voiceVolume = 1.0;
  private voiceBaseRate = 1.0;
  private bgmMasterVolume = 0.80;
  private sfxMasterVolume = 0.75;
  private bgmDuckingEnabled = true;

  private fastForward = false;
  private fastForwardRate = 2.0;

  private voicePlaying = false;
  private voiceToken = 0;
  private bgmToken = 0;
  private currentBgmIdentity = '';
  private currentBgmKey = '';
  private currentBgmIntroUrl = '';
  private currentBgmLoopUrl = '';
  private currentBgmCueVol = 0.8;
  private currentDuckMultiplier = 1.0;
  private bgmPhase: 'idle' | 'intro' | 'loop' = 'idle';
  private bgmStateCb?: (state: BgmRuntimeState) => void;

  private preloadedUrls = new Set<string>();
  private preloadedAudio = new Map<string, HTMLAudioElement>();
  private preloadedImages = new Map<string, HTMLImageElement>();

  constructor(onBgmStateChange?: (state: BgmRuntimeState) => void) {
    this.bgmStateCb = onBgmStateChange;
    this.voiceAudio = this.createPitchPreservedAudio();
    this.bgmIntroAudio = new Audio();
    this.bgmLoopAudio = new Audio();
    this.bgmLoopAudio.loop = true;
    this.bgmIntroAudio.preload = 'auto';
    this.bgmLoopAudio.preload = 'auto';

    const notify = () => this.emitBgmState();
    this.bgmIntroAudio.addEventListener('play', notify);
    this.bgmIntroAudio.addEventListener('pause', notify);
    this.bgmLoopAudio.addEventListener('play', notify);
    this.bgmLoopAudio.addEventListener('pause', notify);
  }

  private emitBgmState(): void {
    if (!this.bgmStateCb) return;
    const active = Boolean(this.currentBgmIdentity);
    const playing =
      active &&
      ((this.bgmPhase === 'intro' && !this.bgmIntroAudio.paused) ||
        (this.bgmPhase === 'loop' && !this.bgmLoopAudio.paused));
    this.bgmStateCb({ active, playing, key: this.currentBgmKey });
  }

  private createPitchPreservedAudio(): HTMLAudioElement {
    const el = new Audio();
    const typed = el as HTMLAudioElement & {
      preservesPitch?: boolean;
      mozPreservesPitch?: boolean;
      webkitPreservesPitch?: boolean;
    };
    typed.preservesPitch = true;
    typed.mozPreservesPitch = true;
    typed.webkitPreservesPitch = true;
    return el;
  }

  configure(opts: {
    voiceVolume?: number;
    voiceBaseRate?: number;
    bgmVolume?: number;
    sfxVolume?: number;
    bgmDucking?: boolean;
    fastForwardRate?: number;
  }): void {
    if (opts.voiceVolume !== undefined) {
      this.voiceVolume = Math.max(0, Math.min(1, opts.voiceVolume));
      this.voiceAudio.volume = this.voiceVolume;
    }
    if (opts.voiceBaseRate !== undefined) {
      this.voiceBaseRate = Math.max(0.5, Math.min(2.5, opts.voiceBaseRate));
    }
    if (opts.bgmVolume !== undefined) {
      this.bgmMasterVolume = Math.max(0, Math.min(1, opts.bgmVolume));
    }
    if (opts.sfxVolume !== undefined) {
      this.sfxMasterVolume = Math.max(0, Math.min(1, opts.sfxVolume));
    }
    if (opts.bgmDucking !== undefined) {
      this.bgmDuckingEnabled = Boolean(opts.bgmDucking);
    }
    if (opts.fastForwardRate !== undefined) {
      this.fastForwardRate = Math.max(1.25, Math.min(3.0, opts.fastForwardRate));
    }
    this.applyVoicePlaybackRate();
    this.applyBgmTargetVolume();
  }

  setFastForward(enabled: boolean, rate?: number): void {
    this.fastForward = enabled;
    if (rate !== undefined) {
      this.fastForwardRate = Math.max(1.25, Math.min(3.0, rate));
    }
    this.applyVoicePlaybackRate();
    const sfxRate = this.fastForward ? Math.min(1.85, this.fastForwardRate * 0.875) : 1.0;
    this.activeSfx.forEach((el) => {
      try {
        el.playbackRate = sfxRate;
      } catch {
        // ignore
      }
    });
  }

  private applyVoicePlaybackRate(): void {
    const rate = this.fastForward ? this.fastForwardRate : this.voiceBaseRate;
    const typed = this.voiceAudio as HTMLAudioElement & {
      preservesPitch?: boolean;
      mozPreservesPitch?: boolean;
      webkitPreservesPitch?: boolean;
    };
    typed.preservesPitch = true;
    typed.mozPreservesPitch = true;
    typed.webkitPreservesPitch = true;
    try {
      this.voiceAudio.playbackRate = rate;
    } catch {
      // ignore
    }
  }

  private applyBgmTargetVolume(): void {
    // 0.78 keeps -22 dBFS BGM audible without drowning TTS narration
    const duck = this.voicePlaying && this.bgmDuckingEnabled ? 0.78 : 1.0;
    this.animateDuckMultiplier(duck);
  }

  private animateDuckMultiplier(target: number): void {
    if (this.duckFadeRaf !== null) {
      cancelAnimationFrame(this.duckFadeRaf);
      this.duckFadeRaf = null;
    }
    const start = this.currentDuckMultiplier;
    if (Math.abs(start - target) < 0.01) {
      this.currentDuckMultiplier = target;
      this.syncBgmElementVolume();
      return;
    }
    const durationMs = target < start ? 120 : 240;
    const t0 = performance.now();
    const tick = (now: number) => {
      const p = Math.min(1, (now - t0) / durationMs);
      this.currentDuckMultiplier = start + (target - start) * p;
      this.syncBgmElementVolume();
      if (p < 1) {
        this.duckFadeRaf = requestAnimationFrame(tick);
      } else {
        this.duckFadeRaf = null;
      }
    };
    this.duckFadeRaf = requestAnimationFrame(tick);
  }

  private syncBgmElementVolume(fadeScale = 1.0): void {
    const vol = Math.max(0, Math.min(1, this.bgmMasterVolume * this.currentBgmCueVol * this.currentDuckMultiplier * fadeScale));
    this.bgmIntroAudio.volume = vol;
    this.bgmLoopAudio.volume = vol;
  }

  stopVoice(): void {
    this.voiceToken += 1;
    this.voiceAudio.onended = null;
    this.voiceAudio.onerror = null;
    try {
      this.voiceAudio.pause();
      this.voiceAudio.currentTime = 0;
    } catch {
      // ignore
    }
    if (this.voicePlaying) {
      this.voicePlaying = false;
      this.applyBgmTargetVolume();
    }
  }

  async playVoice(
    rawUrl: string,
    callbacks?: { onStart?: () => void; onFinish?: () => void },
  ): Promise<boolean> {
    this.stopVoice();
    if (!rawUrl) {
      callbacks?.onFinish?.();
      return false;
    }
    const token = this.voiceToken;
    const fullUrl = assetUrl(rawUrl);

    this.voiceAudio.src = fullUrl;
    this.voiceAudio.volume = this.voiceVolume;
    this.applyVoicePlaybackRate();

    const finish = () => {
      if (token !== this.voiceToken) return;
      this.voiceAudio.onended = null;
      this.voiceAudio.onerror = null;
      this.voicePlaying = false;
      this.applyBgmTargetVolume();
      callbacks?.onFinish?.();
    };

    this.voiceAudio.onended = finish;
    this.voiceAudio.onerror = finish;

    try {
      this.voicePlaying = true;
      this.applyBgmTargetVolume();
      callbacks?.onStart?.();
      await this.voiceAudio.play();
      return true;
    } catch {
      finish();
      return false;
    }
  }

  private startIntroOrLoop(token: number): void {
    if (token !== this.bgmToken) return;
    const introFull = this.currentBgmIntroUrl;
    const loopFull = this.currentBgmLoopUrl;

    const startLoop = () => {
      if (token !== this.bgmToken || !loopFull) return;
      this.bgmPhase = 'loop';
      if (!this.bgmLoopAudio.src || this.bgmLoopAudio.src !== loopFull) {
        this.bgmLoopAudio.src = loopFull;
      }
      this.bgmLoopAudio.loop = true;
      this.bgmLoopAudio.currentTime = 0;
      this.syncBgmElementVolume();
      this.bgmLoopAudio
        .play()
        .then(() => this.emitBgmState())
        .catch(() => this.emitBgmState());
    };

    if (loopFull && (!this.bgmLoopAudio.src || this.bgmLoopAudio.src !== loopFull)) {
      this.bgmLoopAudio.src = loopFull;
      this.bgmLoopAudio.loop = true;
      this.bgmLoopAudio.load();
    }

    if (introFull) {
      this.bgmPhase = 'intro';
      this.bgmIntroAudio.src = introFull;
      this.bgmIntroAudio.loop = false;
      this.bgmIntroAudio.onended = startLoop;
      this.bgmIntroAudio.onerror = startLoop;
      this.bgmIntroAudio
        .play()
        .then(() => this.emitBgmState())
        .catch(() => {
          if (loopFull) {
            startLoop();
          } else {
            this.emitBgmState();
          }
        });
    } else if (loopFull) {
      startLoop();
    }
  }

  syncBgm(bgm: TheaterBgmCue | null): void {
    const identity = bgm ? `${bgm.key}|${bgm.intro_url}|${bgm.loop_url}` : '';
    if (identity === this.currentBgmIdentity) {
      if (bgm) {
        this.currentBgmCueVol = Math.max(0, Math.min(1, bgm.volume ?? 0.8));
        this.syncBgmElementVolume();
        // Self-healing: if previous playback paused/failed while buffering or navigating rapidly, resume automatically
        if (this.bgmMasterVolume > 0 && (this.currentBgmIntroUrl || this.currentBgmLoopUrl)) {
          const activeEl = this.bgmPhase === 'intro' ? this.bgmIntroAudio : this.bgmLoopAudio;
          if (activeEl.paused) {
            const expectedSrc = this.bgmPhase === 'intro' ? this.currentBgmIntroUrl : this.currentBgmLoopUrl;
            if (expectedSrc && activeEl.src !== expectedSrc) {
              activeEl.src = expectedSrc;
              activeEl.load();
            }
            activeEl.play().then(() => this.emitBgmState()).catch(() => {});
          }
        }
      }
      return;
    }

    this.currentBgmIdentity = identity;
    this.currentBgmKey = bgm?.key || '';
    this.currentBgmIntroUrl = bgm?.intro_url ? assetUrl(bgm.intro_url) : '';
    this.currentBgmLoopUrl = bgm?.loop_url ? assetUrl(bgm.loop_url) : '';
    this.bgmToken += 1;
    const token = this.bgmToken;

    if (this.bgmFadeTimer !== null) {
      window.clearInterval(this.bgmFadeTimer);
      this.bgmFadeTimer = null;
    }

    const stopCurrentBgm = () => {
      this.bgmPhase = 'idle';
      this.bgmIntroAudio.onended = null;
      this.bgmIntroAudio.onerror = null;
      try {
        this.bgmIntroAudio.pause();
        this.bgmIntroAudio.removeAttribute('src');
        this.bgmLoopAudio.pause();
        this.bgmLoopAudio.removeAttribute('src');
      } catch {
        // ignore
      }
      this.emitBgmState();
    };

    if (!bgm || (!this.currentBgmIntroUrl && !this.currentBgmLoopUrl)) {
      let step = 0;
      const steps = 8;
      this.bgmFadeTimer = window.setInterval(() => {
        if (token !== this.bgmToken) {
          if (this.bgmFadeTimer !== null) window.clearInterval(this.bgmFadeTimer);
          return;
        }
        step += 1;
        this.syncBgmElementVolume(Math.max(0, 1 - step / steps));
        if (step >= steps) {
          if (this.bgmFadeTimer !== null) {
            window.clearInterval(this.bgmFadeTimer);
            this.bgmFadeTimer = null;
          }
          stopCurrentBgm();
        }
      }, 45);
      return;
    }

    stopCurrentBgm();
    this.currentBgmCueVol = Math.max(0, Math.min(1, bgm.volume ?? 0.8));
    this.syncBgmElementVolume();
    this.startIntroOrLoop(token);
  }

  clearSfx(): void {
    this.sfxTimers.forEach((id) => window.clearTimeout(id));
    this.sfxTimers.clear();
    this.activeSfx.forEach((el) => {
      try {
        el.pause();
        el.removeAttribute('src');
      } catch {
        // ignore
      }
    });
    this.activeSfx.clear();
  }

  playSfxList(cues: TheaterSfxCue[]): void {
    if (!cues || cues.length === 0) return;
    cues.forEach((cue) => {
      if (!cue.url) return;
      const delayScale = this.fastForward ? 0.55 : 1.0;
      const delayMs = Math.max(0, Math.round((cue.delay || 0) * 1000 * delayScale));
      const runSfx = () => {
        if (this.activeSfx.size >= 4) {
          const oldest = this.activeSfx.values().next().value;
          if (oldest) {
            try {
              oldest.pause();
            } catch {
              // ignore
            }
            this.activeSfx.delete(oldest);
          }
        }
        const el = new Audio(assetUrl(cue.url));
        el.volume = Math.max(0, Math.min(1, this.sfxMasterVolume * (cue.volume ?? 0.85)));
        el.playbackRate = this.fastForward ? Math.min(1.85, this.fastForwardRate * 0.875) : 1.0;
        const cleanup = () => this.activeSfx.delete(el);
        el.onended = cleanup;
        el.onerror = cleanup;
        this.activeSfx.add(el);
        el.play().catch(cleanup);
      };
      if (delayMs > 15) {
        const tid = window.setTimeout(() => {
          this.sfxTimers.delete(tid);
          runSfx();
        }, delayMs);
        this.sfxTimers.add(tid);
      } else {
        runSfx();
      }
    });
  }

  preloadImmediate(steps: TheaterTimelineStep[]): void {
    const head = steps.slice(0, 3);
    head.forEach((st) => {
      const sc = st.scene;
      if (sc.background?.url) this.warmImage(assetUrl(sc.background.url));
      if (sc.cg?.url) this.warmImage(assetUrl(sc.cg.url));
      if (sc.slots.left?.url) this.warmImage(assetUrl(sc.slots.left.url));
      if (sc.slots.center?.url) this.warmImage(assetUrl(sc.slots.center.url));
      if (sc.slots.right?.url) this.warmImage(assetUrl(sc.slots.right.url));
      if (sc.bgm?.intro_url) this.warmAudio(assetUrl(sc.bgm.intro_url));
      if (sc.bgm?.loop_url) this.warmAudio(assetUrl(sc.bgm.loop_url));
      if (st.voice?.url) this.warmAudio(assetUrl(st.voice.url));
    });
  }

  preloadWindow(steps: TheaterTimelineStep[], currentIndex: number): void {
    const endVoice = Math.min(steps.length, currentIndex + 5);
    for (let i = currentIndex + 1; i < endVoice; i++) {
      const vurl = steps[i]?.voice?.url;
      if (vurl) this.warmAudio(assetUrl(vurl));
    }

    const endMedia = Math.min(steps.length, currentIndex + 7);
    for (let i = currentIndex + 1; i < endMedia; i++) {
      const sc = steps[i]?.scene;
      if (!sc) continue;
      if (sc.background?.url) this.warmImage(assetUrl(sc.background.url));
      if (sc.cg?.url) this.warmImage(assetUrl(sc.cg.url));
      if (sc.slots.left?.url) this.warmImage(assetUrl(sc.slots.left.url));
      if (sc.slots.center?.url) this.warmImage(assetUrl(sc.slots.center.url));
      if (sc.slots.right?.url) this.warmImage(assetUrl(sc.slots.right.url));
      if (sc.bgm?.intro_url) this.warmAudio(assetUrl(sc.bgm.intro_url));
      if (sc.bgm?.loop_url) this.warmAudio(assetUrl(sc.bgm.loop_url));
    }
  }

  private warmImage(fullUrl: string): void {
    if (!fullUrl || this.preloadedUrls.has(fullUrl)) return;
    if (this.preloadedUrls.size >= PRELOAD_CACHE_LIMIT) {
      this.preloadedImages.clear();
      this.preloadedAudio.clear();
      this.preloadedUrls.clear();
    }
    this.preloadedUrls.add(fullUrl);
    const img = new Image();
    img.src = fullUrl;
    this.preloadedImages.set(fullUrl, img);
  }

  private warmAudio(fullUrl: string): void {
    if (!fullUrl || this.preloadedUrls.has(fullUrl)) return;
    if (this.preloadedUrls.size >= PRELOAD_CACHE_LIMIT) {
      this.preloadedImages.clear();
      this.preloadedAudio.clear();
      this.preloadedUrls.clear();
    }
    this.preloadedUrls.add(fullUrl);
    const audio = new Audio();
    audio.preload = 'auto';
    audio.src = fullUrl;
    this.preloadedAudio.set(fullUrl, audio);
  }

  destroy(): void {
    this.stopVoice();
    this.syncBgm(null);
    if (this.bgmFadeTimer !== null) {
      window.clearInterval(this.bgmFadeTimer);
      this.bgmFadeTimer = null;
    }
    if (this.duckFadeRaf !== null) {
      cancelAnimationFrame(this.duckFadeRaf);
      this.duckFadeRaf = null;
    }
    this.clearSfx();
    this.preloadedImages.clear();
    this.preloadedAudio.clear();
    this.preloadedUrls.clear();
  }
}
