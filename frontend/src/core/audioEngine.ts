/**
 * Unified WebAudio + HTML5 Audio engine with preservesPitch real-time playbackRate
 * and sliding-window pre-buffering for low-latency audition and preview playback.
 */

import { assetUrl } from './apiClient';

export interface PlaybackMeta {
  url: string;
  speaker: string;
  text: string;
  seqGlobal?: number;
  source: 'listener' | 'audition' | 'preview';
}

type ListenerFn = (state: {
  playing: boolean;
  meta: PlaybackMeta | null;
  currentTime: number;
  duration: number;
  rate: number;
  volume: number;
}) => void;

class UnifiedAudioEngine {
  private audio: HTMLAudioElement;
  private meta: PlaybackMeta | null = null;
  private lastPlayed: PlaybackMeta | null = null;
  private rate = 1.0;
  private volume = 1.0;
  private listeners = new Set<ListenerFn>();
  private listenerEndedHandlers = new Set<(seqGlobal: number) => void>();
  private preloadCache = new Map<string, string>(); // raw url -> blob object URL
  private playToken = 0;

  constructor() {
    this.audio = new Audio();
    this.audio.preload = 'auto';
    this.applyPitchPreservation();

    const notify = () => this.emit();
    this.audio.addEventListener('play', notify);
    this.audio.addEventListener('pause', notify);
    this.audio.addEventListener('ended', () => {
      const finished = this.meta;
      const endedToken = this.playToken;
      notify();
      if (
        this.audio.ended &&
        endedToken === this.playToken &&
        finished &&
        finished.source === 'listener' &&
        typeof finished.seqGlobal === 'number'
      ) {
        const seq = finished.seqGlobal;
        this.listenerEndedHandlers.forEach((cb) => {
          try {
            cb(seq);
          } catch {
            // ignore subscriber error
          }
        });
      }
    });
    this.audio.addEventListener('timeupdate', notify);
    this.audio.addEventListener('loadedmetadata', notify);
  }

  private applyPitchPreservation(): void {
    const el = this.audio as HTMLAudioElement & {
      preservesPitch?: boolean;
      webkitPreservesPitch?: boolean;
    };
    el.preservesPitch = true;
    el.webkitPreservesPitch = true;
  }

  subscribe(fn: ListenerFn): () => void {
    this.listeners.add(fn);
    fn(this.snapshot());
    return () => this.listeners.delete(fn);
  }

  onListenerEnded(fn: (seqGlobal: number) => void): () => void {
    this.listenerEndedHandlers.add(fn);
    return () => this.listenerEndedHandlers.delete(fn);
  }

  snapshot() {
    return {
      playing: !this.audio.paused && !this.audio.ended,
      meta: this.meta,
      currentTime: this.audio.currentTime || 0,
      duration: Number.isFinite(this.audio.duration) ? this.audio.duration : 0,
      rate: this.rate,
      volume: this.volume,
    };
  }

  private emit(): void {
    const snap = this.snapshot();
    this.listeners.forEach((fn) => fn(snap));
  }

  setRate(rate: number): void {
    this.rate = Math.max(0.5, Math.min(2.0, Number(rate) || 1.0));
    this.audio.playbackRate = this.rate;
    this.applyPitchPreservation();
    this.emit();
  }

  setVolume(vol: number): void {
    this.volume = Math.max(0, Math.min(1, Number(vol)));
    this.audio.volume = this.volume;
    this.emit();
  }

  async preloadUrls(urls: string[]): Promise<void> {
    const wanted = new Set(urls.filter(Boolean));
    // Evict stale entries beyond small sliding window
    for (const [key, blobUrl] of this.preloadCache.entries()) {
      if (!wanted.has(key) && this.preloadCache.size > 6) {
        URL.revokeObjectURL(blobUrl);
        this.preloadCache.delete(key);
      }
    }
    await Promise.all(
      urls.map(async (raw) => {
        if (!raw || this.preloadCache.has(raw)) return;
        try {
          const resp = await fetch(assetUrl(raw));
          if (!resp.ok) return;
          const blob = await resp.blob();
          this.preloadCache.set(raw, URL.createObjectURL(blob));
        } catch {
          // best-effort preload
        }
      }),
    );
  }

  async play(meta: PlaybackMeta): Promise<void> {
    // Increment token immediately so interrupting a previous clip never fires stale playback.ended
    this.playToken += 1;
    this.meta = meta;
    this.lastPlayed = meta;
    const preloaded = this.preloadCache.get(meta.url);
    const src = preloaded || assetUrl(meta.url);
    this.audio.pause();
    this.audio.src = src;
    this.audio.currentTime = 0;
    this.audio.playbackRate = this.rate;
    this.audio.volume = this.volume;
    this.applyPitchPreservation();
    try {
      await this.audio.play();
    } catch {
      // autoplay policies handled by WebEngine settings
    }
    this.emit();
  }

  togglePlayPause(): void {
    if (!this.meta) return;
    if (this.audio.paused) {
      this.audio.play().catch(() => {});
    } else {
      this.audio.pause();
    }
    this.emit();
  }

  replayLast(): void {
    if (this.lastPlayed) {
      this.play(this.lastPlayed).catch(() => {});
    }
  }

  stop(): void {
    this.playToken += 1;
    this.audio.pause();
    this.audio.currentTime = 0;
    this.emit();
  }
}

export const audioEngine = new UnifiedAudioEngine();
