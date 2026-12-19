import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  Eye,
  EyeOff,
  FastForward,
  Maximize2,
  Minimize2,
  Music2,
  Package,
  Play,
  RotateCcw,
  ScrollText,
  Settings as SettingsIcon,
  SlidersHorizontal,
  Sparkles,
  Volume2,
  X,
} from 'lucide-react';
import { apiRequest } from '../../core/apiClient';
import { nativeBridge } from '../../core/nativeBridge';
import { useAppStore } from '../../stores/useAppStore';
import { Badge, Button } from '../../design-system/Primitives';
import type {
  TheaterCatalogCollection,
  TheaterTimelineResponse,
  TheaterTimelineStep,
} from '../../types/api';
import { type BgmRuntimeState, TheaterAudioMixer } from './theaterAudioMixer';
import { TheaterChapterPicker } from './TheaterChapterPicker';
import {
  BlockerOverlay,
  CharacterStandeeLayer,
  CrossfadeBackdrop,
  CurtainOverlay,
} from './TheaterStageLayers';

interface LogEntry {
  stepIndex: number;
  speaker: string;
  text: string;
  stepType: TheaterTimelineStep['step_type'];
  voiceUrl: string;
  chosenLabel?: string;
}

export function StoryTheaterModule() {
  const activeModule = useAppStore((s) => s.activeModule);
  const settings = useAppStore((s) => s.settings);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const pushToast = useAppStore((s) => s.pushToast);
  const setActiveModule = useAppStore((s) => s.setActiveModule);
  const setTaskDrawerOpen = useAppStore((s) => s.setTaskDrawerOpen);
  const theaterLaunchTarget = useAppStore((s) => s.theaterLaunchTarget);
  const clearTheaterLaunchTarget = useAppStore((s) => s.clearTheaterLaunchTarget);
  const theaterImmersive = useAppStore((s) => s.theaterImmersive);
  const setTheaterImmersive = useAppStore((s) => s.setTheaterImmersive);

  const [catalog, setCatalog] = useState<TheaterCatalogCollection[]>([]);
  const [catalogLoaded, setCatalogLoaded] = useState(false);
  const [selectedCollectionId, setSelectedCollectionId] = useState<string>('');
  const [selectedChapterId, setSelectedChapterId] = useState<string>('');
  const [selectedPackId, setSelectedPackId] = useState<string>('auto');

  const [timeline, setTimeline] = useState<TheaterTimelineResponse | null>(null);
  const [loadingTimeline, setLoadingTimeline] = useState(false);
  const [preloadingMedia, setPreloadingMedia] = useState(false);

  const [currentIndex, setCurrentIndex] = useState(0);
  const [activePredicate, setActivePredicate] = useState<string | null>(null);
  const [history, setHistory] = useState<LogEntry[]>([]);
  const [voicePlaying, setVoicePlaying] = useState(false);
  const [bgmState, setBgmState] = useState<BgmRuntimeState>({ active: false, playing: false, key: '' });

  const [autoPlay, setAutoPlay] = useState(Boolean(settings?.theater_auto_play));
  const [holdFastForward, setHoldFastForward] = useState(false);
  const [lockedFastForward, setLockedFastForward] = useState(false);
  const fastForward = holdFastForward || lockedFastForward;

  const [logOpen, setLogOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [uiHidden, setUiHidden] = useState(false);
  const [fullscreenHudVisible, setFullscreenHudVisible] = useState(true);
  const [displayedChars, setDisplayedChars] = useState(0);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [stageBox, setStageBox] = useState<{ width: number; height: number } | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const lastShakeKeyRef = useRef<string>('');
  const mixerRef = useRef<TheaterAudioMixer | null>(null);
  const initializedRef = useRef(false);
  const loadedChapterIdRef = useRef<string>('');
  const holdTimerRef = useRef<number | null>(null);
  const keyHoldTimerRef = useRef<number | null>(null);
  const suppressNextClickRef = useRef(false);
  const suppressResetTimerRef = useRef<number | null>(null);
  const ffPointerRef = useRef(false);
  const ffKeyRef = useRef(false);
  const hudIdleTimerRef = useRef<number | null>(null);
  const logListRef = useRef<HTMLDivElement>(null);

  if (!mixerRef.current) {
    mixerRef.current = new TheaterAudioMixer((st) => setBgmState(st));
  }

  useEffect(() => {
    const mixer = mixerRef.current;
    if (!mixer || !settings) return;
    mixer.configure({
      voiceVolume: settings.playback_volume ?? 1.0,
      voiceBaseRate: settings.playback_rate ?? 1.0,
      bgmVolume: settings.theater_bgm_volume ?? 0.80,
      sfxVolume: settings.theater_sfx_volume ?? 0.75,
      bgmDucking: settings.theater_bgm_ducking ?? true,
      fastForwardRate: settings.theater_fast_forward_rate ?? 2.0,
    });
  }, [settings]);

  useEffect(() => {
    mixerRef.current?.setFastForward(fastForward, settings?.theater_fast_forward_rate ?? 2.0);
  }, [fastForward, settings?.theater_fast_forward_rate]);

  useEffect(() => {
    return () => {
      mixerRef.current?.destroy();
    };
  }, []);

  const loadCatalog = useCallback(async () => {
    try {
      const res = await apiRequest<{ items: TheaterCatalogCollection[] }>('/api/v1/theater/catalog');
      setCatalog(res.items);
      return res.items;
    } catch (err) {
      pushToast((err as Error).message, 'error');
      return [];
    } finally {
      setCatalogLoaded(true);
    }
  }, [pushToast]);

  useEffect(() => {
    if (!theaterLaunchTarget && initializedRef.current) return;
    let mounted = true;
    const target = theaterLaunchTarget;
    (async () => {
      const items = await loadCatalog();
      if (!mounted) return;
      initializedRef.current = true;
      if (target) {
        clearTheaterLaunchTarget();
      }
      if (items.length === 0) return;

      const chosenCol =
        (target?.collectionId && items.find((c) => c.collection_id === target.collectionId)) ||
        items.find((c) => c.voice_packs.length > 0) ||
        items.find((c) => c.downloaded_count > 0) ||
        items[0];
      if (!chosenCol) return;

      setSelectedCollectionId(chosenCol.collection_id);
      setSelectedPackId(target?.packId || 'auto');

      // Only enter playback directly when a specific chapterId is explicitly requested.
      if (target?.chapterId) {
        const chosenCh = chosenCol.chapters.find((ch) => ch.chapter_id === target.chapterId);
        if (chosenCh) {
          setSelectedChapterId(chosenCh.chapter_id);
          return;
        }
      }
      setSelectedChapterId('');
    loadedChapterIdRef.current = '';
    })();
    return () => {
      mounted = false;
    };
  }, [clearTheaterLaunchTarget, loadCatalog, theaterLaunchTarget]);

  const currentCollection = useMemo(
    () => catalog.find((c) => c.collection_id === selectedCollectionId) || null,
    [catalog, selectedCollectionId],
  );

  // Fetch compiled timeline + immediate first-screen media preheat
  useEffect(() => {
    if (!selectedChapterId) return;
    let active = true;
    setLoadingTimeline(true);
    setHoldFastForward(false);
    setLockedFastForward(false);
    mixerRef.current?.stopVoice();
    mixerRef.current?.clearSfx();

    apiRequest<TheaterTimelineResponse>(
      `/api/v1/theater/chapters/${encodeURIComponent(selectedChapterId)}/timeline?pack_id=${encodeURIComponent(selectedPackId || 'auto')}`,
    )
      .then((res) => {
        if (!active) return;
        const isSameChapter = loadedChapterIdRef.current === selectedChapterId;
        loadedChapterIdRef.current = selectedChapterId;
        setTimeline(res);
        if (isSameChapter) {
          setCurrentIndex((prev) => Math.min(prev, Math.max(0, (res.steps || []).length - 1)));
        } else {
          setCurrentIndex(0);
          setActivePredicate(null);
          setHistory([]);
          setLogOpen(false);
          setUiHidden(false);
        }
        mixerRef.current?.preloadImmediate(res.steps || []);
        if (!res.media_cache_status?.all_cached) {
          apiRequest(`/api/v1/theater/chapters/${encodeURIComponent(selectedChapterId)}/preload`, {
            method: 'POST',
          }).catch(() => {});
        }
      })
      .catch((err) => {
        if (active) pushToast((err as Error).message, 'error');
      })
      .finally(() => {
        if (active) setLoadingTimeline(false);
      });

    return () => {
      active = false;
    };
  }, [selectedChapterId, selectedPackId, pushToast]);

  const steps = timeline?.steps ?? [];
  const currentStep = steps[currentIndex] || null;
  const typewriterEnabled = Boolean(settings?.theater_typewriter ?? true);
  const isTypableStep =
    currentStep?.step_type === 'dialogue' || currentStep?.step_type === 'narration';
  const fullChars = useMemo(
    () => (currentStep?.text ? Array.from(currentStep.text) : []),
    [currentStep?.text],
  );
  const isTyping =
    Boolean(selectedChapterId) &&
    !loadingTimeline &&
    typewriterEnabled &&
    !fastForward &&
    isTypableStep &&
    displayedChars < fullChars.length;
  const renderedDialogueText = useMemo(() => {
    if (!isTypableStep) return currentStep?.text || '';
    if (!typewriterEnabled || fastForward || displayedChars >= fullChars.length) {
      return currentStep?.text || '';
    }
    return fullChars.slice(0, displayedChars).join('');
  }, [isTypableStep, typewriterEnabled, fastForward, displayedChars, fullChars, currentStep?.text]);

  const isStepVisibleForBranch = useCallback((step: TheaterTimelineStep, branch: string | null) => {
    if (!step.predicate_refs || step.predicate_refs.length === 0) return true;
    if (!branch) return true;
    return step.predicate_refs.includes(branch);
  }, []);

  const findNextVisibleIndex = useCallback(
    (fromIndex: number, branch: string | null): number | null => {
      for (let i = fromIndex + 1; i < steps.length; i++) {
        if (isStepVisibleForBranch(steps[i], branch)) {
          return i;
        }
      }
      return null;
    },
    [steps, isStepVisibleForBranch],
  );

  const nextVisibleIndex = useMemo(
    () => (steps.length > 0 ? findNextVisibleIndex(currentIndex, activePredicate) : null),
    [steps.length, findNextVisibleIndex, currentIndex, activePredicate],
  );

  const appendCurrentToHistory = useCallback((step: TheaterTimelineStep, chosenLabel?: string) => {
    if (step.step_type === 'stage_effect') return;
    if (step.step_type === 'decision' && !chosenLabel) return;
    setHistory((prev) => {
      const last = prev[prev.length - 1];
      if (last && last.stepIndex === step.step_index && last.chosenLabel === chosenLabel) return prev;
      return [
        ...prev,
        {
          stepIndex: step.step_index,
          speaker: step.step_type === 'decision' ? '剧情分支' : step.speaker || (step.step_type === 'subtitle' ? '字幕' : '旁白'),
          text: chosenLabel ? `选择了：「${chosenLabel}」` : step.text,
          stepType: step.step_type,
          voiceUrl: step.voice?.url || '',
          chosenLabel,
        },
      ];
    });
  }, []);

  useEffect(() => {
    if (!currentStep) return;
    if (currentStep.step_type === 'decision') {
      ffPointerRef.current = false;
      ffKeyRef.current = false;
      setHoldFastForward(false);
      setLockedFastForward(false);
    }
  }, [currentStep]);

  useEffect(() => {
    const mixer = mixerRef.current;
    if (!mixer || !timeline || !currentStep) return;

    let cancelled = false;
    mixer.syncBgm(currentStep.scene.bgm);
    mixer.playSfxList(currentStep.scene.sfx);
    mixer.preloadWindow(timeline.steps, currentIndex);

    if (currentStep.step_type === 'decision' || !currentStep.voice?.url) {
      mixer.stopVoice();
      setVoicePlaying(false);
    } else {
      mixer.playVoice(currentStep.voice.url, {
        onStart: () => {
          if (!cancelled) setVoicePlaying(true);
        },
        onFinish: () => {
          if (!cancelled) setVoicePlaying(false);
        },
      });
    }

    return () => {
      cancelled = true;
    };
  }, [timeline, currentIndex, currentStep]);

  // Typewriter reveal effect (paces smoothly to TTS duration when available)
  useEffect(() => {
    if (!selectedChapterId || !currentStep || loadingTimeline) return;
    if (!typewriterEnabled || fastForward || !isTypableStep) {
      setDisplayedChars(fullChars.length);
      return;
    }
    const total = fullChars.length;
    if (total === 0) {
      setDisplayedChars(0);
      return;
    }
    setDisplayedChars(1);
    const voiceMs = currentStep.voice?.duration_ms;
    const msPerChar =
      voiceMs && voiceMs > 200
        ? Math.max(16, Math.min(60, (voiceMs * 0.85) / total))
        : 28;
    let rafId = 0;
    const startTs = performance.now();
    const tick = (now: number) => {
      const nextCount = Math.min(total, 1 + Math.floor((now - startTs) / msPerChar));
      setDisplayedChars(nextCount);
      if (nextCount < total) {
        rafId = window.requestAnimationFrame(tick);
      }
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [
    selectedChapterId,
    currentIndex,
    currentStep,
    loadingTimeline,
    typewriterEnabled,
    fastForward,
    isTypableStep,
    fullChars.length,
  ]);

  // Parameterized CameraShake using Web Animations API (avoids remounting stage)
  useEffect(() => {
    const shake = currentStep?.scene?.camera_shake;
    const el = stageRef.current;
    if (!selectedChapterId || !shake || !el || fastForward || typeof el.animate !== 'function') {
      return;
    }
    const key = `${selectedChapterId}:${currentIndex}`;
    if (lastShakeKeyRef.current === key) return;
    lastShakeKeyRef.current = key;

    const durMs = Math.max(100, shake.duration * 1000);
    const count = Math.max(6, Math.min(36, Math.round(shake.vibrato || 14)));
    const sx = Math.min(48, Math.max(0, shake.xstrength || 0));
    const sy = Math.min(48, Math.max(0, shake.ystrength || 0));
    const frames: Keyframe[] = [];
    for (let i = 0; i < count; i++) {
      const t = i / count;
      const decay = 1 - t;
      const dx = Math.sin(i * 2.7 + 0.5) * sx * decay * 0.7;
      const dy = Math.cos(i * 3.3 + 1.1) * sy * decay * 0.7;
      frames.push({ transform: `translate(${dx.toFixed(1)}px, ${dy.toFixed(1)}px)` });
    }
    frames.push({ transform: 'translate(0px, 0px)' });
    const anim = el.animate(frames, { duration: durMs, easing: 'linear' });
    return () => anim.cancel();
  }, [selectedChapterId, currentIndex, currentStep?.scene?.camera_shake, fastForward]);

  const advanceStep = useCallback(() => {
    if (!timeline || !currentStep) return;
    if (currentStep.step_type === 'decision') return;
    if (isTyping) {
      setDisplayedChars(fullChars.length);
      return;
    }
    if (nextVisibleIndex === null) {
      ffPointerRef.current = false;
      ffKeyRef.current = false;
      setHoldFastForward(false);
      setLockedFastForward(false);
      return;
    }
    appendCurrentToHistory(currentStep);
    setCurrentIndex(nextVisibleIndex);
  }, [timeline, currentStep, isTyping, fullChars.length, nextVisibleIndex, appendCurrentToHistory]);

  const chooseDecisionOption = useCallback(
    (opt: { label: string; value: string }) => {
      if (!currentStep || currentStep.step_type !== 'decision') return;
      appendCurrentToHistory(currentStep, opt.label);
      setActivePredicate(opt.value);
      const nextIdx = findNextVisibleIndex(currentIndex, opt.value);
      if (nextIdx !== null) {
        setCurrentIndex(nextIdx);
      }
    },
    [currentStep, currentIndex, appendCurrentToHistory, findNextVisibleIndex],
  );

  // Auto-play and Fast-Forward scheduler (waits strictly for voice completion)
  useEffect(() => {
    if (!timeline || !currentStep || loadingTimeline) return;
    if (logOpen || settingsOpen || currentStep.step_type === 'decision') return;
    if (isTyping || voicePlaying) return;
    if (!fastForward && !autoPlay) return;

    if (nextVisibleIndex === null) {
      if (holdFastForward) setHoldFastForward(false);
      if (lockedFastForward) setLockedFastForward(false);
      return;
    }

    let delayMs: number;
    if (fastForward) {
      delayMs = currentStep.voice?.url ? 110 : 420;
    } else if (currentStep.voice?.url) {
      delayMs = Math.max(150, settings?.theater_auto_delay_ms ?? 600);
    } else {
      const base = settings?.theater_auto_no_voice_base_ms ?? 2200;
      delayMs = Math.max(1200, base + (currentStep.text?.length || 0) * 55);
    }

    const timer = window.setTimeout(() => {
      advanceStep();
    }, delayMs);

    return () => window.clearTimeout(timer);
  }, [
    timeline,
    currentStep,
    loadingTimeline,
    logOpen,
    settingsOpen,
    isTyping,
    voicePlaying,
    fastForward,
    holdFastForward,
    lockedFastForward,
    autoPlay,
    nextVisibleIndex,
    settings?.theater_auto_delay_ms,
    settings?.theater_auto_no_voice_base_ms,
    advanceStep,
  ]);

  const jumpToLogStep = useCallback(
    (entry: LogEntry) => {
      const target = steps[entry.stepIndex];
      if (!target) return;
      setHistory((prev) => prev.filter((h) => h.stepIndex < entry.stepIndex));
      if (target.predicate_refs && target.predicate_refs.length > 0) {
        setActivePredicate(target.predicate_refs[0]);
      } else {
        setActivePredicate(null);
      }
      setCurrentIndex(entry.stepIndex);
      setLogOpen(false);
    },
    [steps],
  );

  const toggleFullscreen = useCallback(async () => {
    const next = await nativeBridge.toggleFullscreen();
    setTheaterImmersive(next);
  }, [setTheaterImmersive]);

  const exitFullscreenIfActive = useCallback(async () => {
    if (!theaterImmersive) return;
    await nativeBridge.setFullscreen(false);
    setTheaterImmersive(false);
  }, [theaterImmersive, setTheaterImmersive]);

  // Fullscreen auto-fading HUD on mouse movement
  const bumpFullscreenHud = useCallback(() => {
    if (!theaterImmersive) return;
    setFullscreenHudVisible(true);
    if (hudIdleTimerRef.current !== null) {
      window.clearTimeout(hudIdleTimerRef.current);
    }
    hudIdleTimerRef.current = window.setTimeout(() => {
      setFullscreenHudVisible(false);
    }, 2800);
  }, [theaterImmersive]);

  useEffect(() => {
    if (!theaterImmersive) {
      setFullscreenHudVisible(true);
      if (hudIdleTimerRef.current !== null) {
        window.clearTimeout(hudIdleTimerRef.current);
        hudIdleTimerRef.current = null;
      }
    } else {
      bumpFullscreenHud();
    }
  }, [theaterImmersive, bumpFullscreenHud]);

  // Conflict-free short-click vs long-press (>=260ms) fast-forward state machine
  const clearHoldTimers = useCallback(() => {
    if (holdTimerRef.current !== null) {
      window.clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }
  }, []);

  const endPointerHold = useCallback(() => {
    clearHoldTimers();
    if (ffPointerRef.current) {
      ffPointerRef.current = false;
      if (!ffKeyRef.current) {
        setHoldFastForward(false);
      }
      if (suppressResetTimerRef.current !== null) {
        window.clearTimeout(suppressResetTimerRef.current);
      }
      suppressResetTimerRef.current = window.setTimeout(() => {
        suppressNextClickRef.current = false;
      }, 80);
    }
  }, [clearHoldTimers]);

  const handleStagePointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0 || logOpen || settingsOpen || loadingTimeline || !timeline) return;
      if (currentStep?.step_type === 'decision') return;
      clearHoldTimers();
      holdTimerRef.current = window.setTimeout(() => {
        holdTimerRef.current = null;
        ffPointerRef.current = true;
        suppressNextClickRef.current = true;
        setHoldFastForward(true);
      }, 260);
    },
    [logOpen, settingsOpen, loadingTimeline, timeline, currentStep?.step_type, clearHoldTimers],
  );

  const handleStageClick = useCallback(() => {
    if (suppressNextClickRef.current) {
      suppressNextClickRef.current = false;
      if (suppressResetTimerRef.current !== null) {
        window.clearTimeout(suppressResetTimerRef.current);
        suppressResetTimerRef.current = null;
      }
      return;
    }
    if (uiHidden) {
      setUiHidden(false);
      return;
    }
    if (logOpen || settingsOpen || loadingTimeline) return;
    advanceStep();
  }, [uiHidden, logOpen, settingsOpen, loadingTimeline, advanceStep]);

  // Responsive 16:9 stage sizing for both compact windows and 4K maximized viewports
  useEffect(() => {
    if (activeModule !== 'story-theater' || !selectedChapterId || theaterImmersive) {
      setStageBox(null);
      return;
    }
    const el = viewportRef.current;
    if (!el) return;

    const recompute = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const pad = 20; // p-2.5 (10px * 2)
      const controlBarH = 46;
      const availW = Math.max(320, rect.width - pad);
      const availH = Math.max(180, rect.height - pad - controlBarH);
      const width = Math.floor(Math.min(availW, (availH * 16) / 9));
      const height = Math.floor((width * 9) / 16);
      setStageBox((prev) => (prev && prev.width === width && prev.height === height ? prev : { width, height }));
    };

    recompute();
    const ro = new ResizeObserver(recompute);
    ro.observe(el);
    window.addEventListener('resize', recompute);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', recompute);
    };
  }, [activeModule, selectedChapterId, theaterImmersive]);

  useEffect(() => {
    if (activeModule !== 'story-theater') return;
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;

      if (e.key === 'F11') {
        e.preventDefault();
        toggleFullscreen();
        return;
      }
      if (e.key === 'Escape') {
        if (logOpen) setLogOpen(false);
        else if (settingsOpen) setSettingsOpen(false);
        else if (uiHidden) setUiHidden(false);
        else if (theaterImmersive) exitFullscreenIfActive();
        return;
      }
      if (!selectedChapterId) return;
      if (e.key.toLowerCase() === 'l' && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        setLogOpen((v) => !v);
        return;
      }
      if (e.key.toLowerCase() === 'h' && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        setUiHidden((v) => !v);
        return;
      }
      if (e.key.toLowerCase() === 'a' && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        setAutoPlay((v) => !v);
        setLockedFastForward(false);
        return;
      }
      if (e.key === 'Control') {
        if (!logOpen && !settingsOpen && currentStep?.step_type !== 'decision') {
          ffKeyRef.current = true;
          setHoldFastForward(true);
        }
        return;
      }
      if (e.code === 'Space') {
        e.preventDefault();
        if (logOpen || settingsOpen || currentStep?.step_type === 'decision') return;
        if (e.repeat) {
          if (keyHoldTimerRef.current !== null) {
            window.clearTimeout(keyHoldTimerRef.current);
            keyHoldTimerRef.current = null;
          }
          ffKeyRef.current = true;
          setHoldFastForward(true);
          return;
        }
        if (keyHoldTimerRef.current === null && !ffKeyRef.current) {
          keyHoldTimerRef.current = window.setTimeout(() => {
            keyHoldTimerRef.current = null;
            ffKeyRef.current = true;
            setHoldFastForward(true);
          }, 260);
        }
      } else if (e.key === 'Enter' && !e.repeat) {
        if (!logOpen && !settingsOpen) {
          advanceStep();
        }
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (!selectedChapterId) return;
      if (e.key === 'Control') {
        ffKeyRef.current = false;
        if (!ffPointerRef.current) setHoldFastForward(false);
      } else if (e.code === 'Space') {
        if (keyHoldTimerRef.current !== null) {
          window.clearTimeout(keyHoldTimerRef.current);
          keyHoldTimerRef.current = null;
          if (!logOpen && !settingsOpen && currentStep?.step_type !== 'decision') {
            advanceStep();
          }
        }
        if (ffKeyRef.current) {
          ffKeyRef.current = false;
          if (!ffPointerRef.current) setHoldFastForward(false);
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    };
  }, [
    activeModule,
    advanceStep,
    currentStep?.step_type,
    exitFullscreenIfActive,
    logOpen,
    selectedChapterId,
    settingsOpen,
    theaterImmersive,
    toggleFullscreen,
    uiHidden,
  ]);

  useEffect(() => {
    if (logOpen && logListRef.current) {
      logListRef.current.scrollTop = logListRef.current.scrollHeight;
    }
  }, [logOpen, history.length]);

  const handleManualPreload = async () => {
    if (!selectedChapterId || preloadingMedia) return;
    setPreloadingMedia(true);
    try {
      const res = await apiRequest<{ total: number; cached: number; failed: number }>(
        `/api/v1/theater/chapters/${encodeURIComponent(selectedChapterId)}/preload`,
        { method: 'POST' },
      );
      setTimeline((prev) =>
        prev
          ? {
              ...prev,
              media_cache_status: {
                cached: res.cached,
                total: res.total,
                all_cached: res.total === 0 || res.cached >= res.total,
              },
            }
          : prev,
      );
      pushToast(`本节素材已离线就绪：${res.cached}/${res.total} 个素材`, res.failed > 0 ? 'info' : 'success');
    } catch (err) {
      pushToast((err as Error).message, 'error');
    } finally {
      setPreloadingMedia(false);
    }
  };

  const handleCollectionPreload = useCallback(
    async (collectionId?: string) => {
      const targetId = collectionId || selectedCollectionId;
      if (!targetId) return;
      try {
        await apiRequest(`/api/v1/theater/collections/${encodeURIComponent(targetId)}/preload`, {
          method: 'POST',
        });
        setTaskDrawerOpen(true);
        pushToast('已将整卷演出素材离线缓存任务加入队列，请在任务中心点击「开始队列」执行', 'success');
      } catch (err) {
        pushToast((err as Error).message, 'error');
      }
    },
    [selectedCollectionId, setTaskDrawerOpen, pushToast],
  );

  const handleSelectCollection = useCallback((collectionId: string) => {
    setSelectedCollectionId(collectionId);
    setSelectedPackId('auto');
  }, []);

  const handleEnterChapter = useCallback(
    (chapterId: string, collectionId: string) => {
      if (collectionId !== selectedCollectionId) {
        setSelectedCollectionId(collectionId);
      }
      setSelectedPackId('auto');
      setSelectedChapterId(chapterId);
    },
    [selectedCollectionId],
  );

  const exitToPicker = useCallback(() => {
    clearHoldTimers();
    if (keyHoldTimerRef.current !== null) {
      window.clearTimeout(keyHoldTimerRef.current);
      keyHoldTimerRef.current = null;
    }
    ffPointerRef.current = false;
    ffKeyRef.current = false;
    setHoldFastForward(false);
    setLockedFastForward(false);
    mixerRef.current?.stopVoice();
    mixerRef.current?.clearSfx();
    mixerRef.current?.syncBgm(null);
    setVoicePlaying(false);
    setSelectedChapterId('');
    loadedChapterIdRef.current = '';
    setTimeline(null);
    setLoadingTimeline(false);
    setCurrentIndex(0);
    setActivePredicate(null);
    setHistory([]);
    setLogOpen(false);
    setSettingsOpen(false);
    setUiHidden(false);
    setDisplayedChars(0);
    lastShakeKeyRef.current = '';
    void exitFullscreenIfActive();
    void loadCatalog();
  }, [clearHoldTimers, exitFullscreenIfActive, loadCatalog]);

  if (!selectedChapterId) {
    return (
      <div className="relative flex h-full w-full flex-col overflow-hidden">
        {theaterImmersive && (
          <div className="flex shrink-0 items-center justify-between border-b border-subtle bg-surface1/95 px-4 py-2 text-xs">
            <span className="text-txtMuted">全屏浏览模式 · 按 Esc 或 F11 随时退出</span>
            <Button size="xs" variant="primary" onClick={toggleFullscreen}>
              <Minimize2 className="h-3.5 w-3.5" /> 退出全屏 (Esc / F11)
            </Button>
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-hidden">
          <TheaterChapterPicker
            catalog={catalog}
            catalogLoaded={catalogLoaded}
            selectedCollectionId={selectedCollectionId}
            onSelectCollection={handleSelectCollection}
            onEnterChapter={handleEnterChapter}
            onPreloadCollection={(cid) => void handleCollectionPreload(cid)}
            onRefresh={async () => {
              await loadCatalog();
              pushToast('已刷新剧场有声章节列表', 'info');
            }}
            onGoToCastStudio={() => setActiveModule('cast-studio')}
          />
        </div>
      </div>
    );
  }

  const scene = currentStep?.scene;
  const cacheInfo = timeline?.media_cache_status;
  const playbackMode: 'manual' | 'auto' | 'ff' = lockedFastForward ? 'ff' : autoPlay ? 'auto' : 'manual';
  const cameraFilterStyle: React.CSSProperties | undefined = (() => {
    const ef = scene?.camera_effect;
    if (!ef) return undefined;
    const parts: string[] = [];
    if (ef.grayscale > 0.001) parts.push(`grayscale(${ef.grayscale})`);
    if (ef.blur > 0.01) parts.push(`blur(${ef.blur}px)`);
    return {
      filter: parts.length > 0 ? parts.join(' ') : 'none',
      transition: fastForward ? 'none' : `filter ${Math.max(0, ef.fadetime)}s ease`,
    };
  })();

  return (
    <div className="flex h-full flex-col overflow-hidden bg-canvas select-none">
      {/* Top Collection & Chapter Selector Bar */}
      {!theaterImmersive && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-subtle bg-surface1/85 px-4 py-2 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="xs"
              variant="secondary"
              onClick={exitToPicker}
              title="返回章节选择并停止当前播放"
            >
              <ArrowLeft className="h-3.5 w-3.5" /> 返回选章
            </Button>

            <select
              value={selectedCollectionId}
              onChange={(e) => {
                const nextCol = catalog.find((c) => c.collection_id === e.target.value);
                setSelectedCollectionId(e.target.value);
                setSelectedPackId('auto');
                if (nextCol && nextCol.chapters.length > 0) {
                  const firstDl = nextCol.chapters.find((ch) => ch.is_downloaded === 1) || nextCol.chapters[0];
                  setSelectedChapterId(firstDl.chapter_id);
                }
              }}
              className="max-w-[195px] rounded border border-subtle bg-surface2 px-2.5 py-1.5 font-medium text-txtPrimary focus:border-amber-500 focus:outline-none"
            >
              {catalog.length === 0 && <option value="">暂无已配音剧目</option>}
              {catalog.map((c) => (
                <option key={c.collection_id} value={c.collection_id}>
                  {c.title} ({c.chapters.length}章)
                </option>
              ))}
            </select>

            <div className="flex items-center gap-1">
              <Button
                size="xs"
                variant="secondary"
                disabled={!timeline?.prev_chapter_id}
                onClick={() => {
                  if (timeline?.prev_chapter_id) {
                    setSelectedPackId('auto');
                    setSelectedChapterId(timeline.prev_chapter_id);
                  }
                }}
                title="上一节"
              >
                <ChevronLeft className="h-3.5 w-3.5" /> 上一节
              </Button>
              <select
                value={selectedChapterId}
                onChange={(e) => {
                  setSelectedPackId('auto');
                  setSelectedChapterId(e.target.value);
                }}
                className="max-w-[185px] rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary focus:border-amber-500 focus:outline-none"
              >
                {(currentCollection?.chapters || []).map((ch) => (
                  <option key={ch.chapter_id} value={ch.chapter_id}>
                    {ch.story_name} {ch.phase_tag ? `(${ch.phase_tag})` : ''}
                  </option>
                ))}
              </select>
              <Button
                size="xs"
                variant="secondary"
                disabled={!timeline?.next_chapter_id}
                onClick={() => {
                  if (timeline?.next_chapter_id) {
                    setSelectedPackId('auto');
                    setSelectedChapterId(timeline.next_chapter_id);
                  }
                }}
                title="下一节"
              >
                下一节 <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>

            <select
              value={timeline?.pack_id_resolved || selectedPackId}
              onChange={(e) => setSelectedPackId(e.target.value)}
              className="max-w-[260px] rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-txtPrimary focus:border-amber-500 focus:outline-none"
              title="选择当前章节的语音包"
            >
              <option value="auto">🎛️ 智能混排 (沉浸优先 / 极速补齐)</option>
              {(timeline?.available_packs || []).map((p) => {
                const engTag =
                  p.mode === 'immersive'
                    ? `多角色·${p.engine_id === 'qwen3-tts-1.7b' ? '1.7B' : '0.6B'}`
                    : p.engine_id === 'windows-sapi'
                      ? 'Windows'
                      : p.engine_id === 'edge-tts'
                        ? 'Edge'
                        : p.engine_id === 'qwen3-tts-1.7b'
                          ? 'Qwen3 1.7B'
                          : p.engine_id === 'qwen3-tts-0.6b'
                            ? 'Qwen3 0.6B'
                            : p.engine_id;
                const cnt = p.chapter_completed_lines ?? p.completed_lines;
                return (
                  <option key={p.pack_id} value={p.pack_id}>
                    {p.mode === 'immersive' ? '🎭' : '⚡'} [{engTag}] {p.title} ({cnt}句)
                  </option>
                );
              })}
              <option value="none">🔇 纯静音剧情 (仅 BGM + 音效)</option>
            </select>

            {timeline && (
              <Badge tone={timeline.voice_coverage.voiced > 0 ? 'green' : 'neutral'}>
                已配音 {timeline.voice_coverage.voiced}/{timeline.voice_coverage.total} 句
              </Badge>
            )}

            {cacheInfo && (
              cacheInfo.all_cached ? (
                <span title="本节背景、立绘、CG 与 BGM 已全部保存在本地硬盘，断网也可秒开">
                  <Badge tone="cyan">
                    <CheckCircle2 className="h-3 w-3" /> 已离线就绪 ({cacheInfo.cached}/{cacheInfo.total})
                  </Badge>
                </span>
              ) : (
                <Button size="xs" variant="secondary" disabled={preloadingMedia} onClick={handleManualPreload}>
                  <Download className="h-3.5 w-3.5" />
                  {preloadingMedia ? '缓存中…' : `缓存本节 (${cacheInfo.cached}/${cacheInfo.total})`}
                </Button>
              )
            )}
          </div>

          <div className="flex items-center gap-1.5">
            {currentCollection && currentCollection.source_type === 'prts' && (
              <Button
                size="xs"
                variant="secondary"
                onClick={() => void handleCollectionPreload()}
                title="将整卷所有章节的立绘、背景与 BGM 一次性离线缓存在本地"
              >
                <Package className="h-3.5 w-3.5" /> 离线缓存本卷
              </Button>
            )}
            <Button size="xs" variant="primary" onClick={toggleFullscreen} title="沉浸全屏播放 (F11)">
              <Maximize2 className="h-3.5 w-3.5" /> 沉浸全屏 (F11)
            </Button>
          </div>
        </div>
      )}

      {/* Main Theater Viewport */}
      <div
        ref={viewportRef}
        className={`relative flex min-h-0 flex-1 flex-col items-center justify-center ${
          theaterImmersive ? 'bg-black p-0' : 'bg-canvas p-2.5'
        }`}
      >
        <div
            style={theaterImmersive || !stageBox ? undefined : { width: `${stageBox.width}px` }}
            className={`flex min-h-0 flex-col items-center justify-center ${
              theaterImmersive ? 'h-full w-full' : stageBox ? 'shrink-0' : 'h-full w-full'
            }`}
          >
            {/* 6-Layer 16:9 Stage Canvas (1280x720 Virtual Coordinate System) */}
            <div
              ref={stageRef}
              style={
                theaterImmersive || !stageBox
                  ? undefined
                  : { width: `${stageBox.width}px`, height: `${stageBox.height}px` }
              }
              onPointerDown={handleStagePointerDown}
              onPointerUp={endPointerHold}
              onPointerCancel={endPointerHold}
              onPointerLeave={endPointerHold}
              onPointerMove={bumpFullscreenHud}
              onClick={handleStageClick}
              onWheel={(e) => {
                if (!logOpen && !settingsOpen && e.deltaY < -25) {
                  setLogOpen(true);
                }
              }}
              className={`relative overflow-hidden bg-black ${
                theaterImmersive
                  ? 'h-full w-full'
                  : 'aspect-video w-full rounded-t-md border border-b-0 border-subtle shadow-2xl'
              }`}
            >
              {/* Visual Layers 0-2 wrapped with CameraEffect (keeps dialogue crisp) */}
              <div
                key={selectedChapterId}
                style={cameraFilterStyle}
                className="pointer-events-none absolute inset-0 z-0 overflow-hidden bg-gradient-to-b from-slate-900 via-slate-950 to-black"
              >
                {/* Layer 0: Background (double-buffered crossfade + tween) */}
                <CrossfadeBackdrop layer={scene?.background} fastForward={fastForward} />

                {/* Layer 1: Standard PRTS 1280x720 3-Slot Character Standees */}
                <CharacterStandeeLayer
                  slots={scene?.slots}
                  slotMotions={scene?.slot_motions}
                  stepIndex={currentIndex}
                  fastForward={fastForward}
                />

                {/* Layer 2: Fullscreen CG (double-buffered crossfade + tween) */}
                <CrossfadeBackdrop layer={scene?.cg} fastForward={fastForward} isCg />
              </div>

              {/* Layer 3: Blocker Color Fade Overlay */}
              <BlockerOverlay
                key={`blocker-${selectedChapterId}`}
                blocker={scene?.blocker}
                fadeout={scene?.blocker_fadeout}
                stepIndex={currentIndex}
                fastForward={fastForward}
              />

              {/* Layer 3.5: Cinematic Curtains */}
              <CurtainOverlay curtains={scene?.curtains} fastForward={fastForward} />

              {/* Loading Veil */}
              {loadingTimeline && (
                <div className="absolute inset-0 z-30 flex items-center justify-center bg-black/70 text-xs text-slate-200 backdrop-blur-sm">
                  <Sparkles className="mr-2 h-4 w-4 animate-spin text-amber-400" /> 正在编译剧场演出时间轴并对齐语音…
                </div>
              )}

              {/* Layer 4: Arknights Game-Standard Dialogue / Subtitle / Decision UI */}
              {!uiHidden && currentStep && !loadingTimeline && (
                <>
                  {currentStep.step_type === 'subtitle' && (
                    <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center px-10">
                      <div className="rounded bg-black/60 px-8 py-4 text-center backdrop-blur-sm">
                        <p className="whitespace-pre-line text-[clamp(16px,1.65vw,34px)] font-medium tracking-wide text-slate-100 drop-shadow-[0_1px_4px_rgba(0,0,0,0.95)]">
                          {currentStep.text}
                        </p>
                      </div>
                    </div>
                  )}

                  {currentStep.step_type === 'decision' && currentStep.options && (
                    <div
                      onPointerDown={(e) => e.stopPropagation()}
                      onClick={(e) => e.stopPropagation()}
                      className="absolute inset-0 z-30 flex flex-col items-center justify-center gap-3 bg-black/38 px-6 backdrop-blur-[2px]"
                    >
                      <div className="text-[11px] uppercase tracking-widest text-amber-400">选择剧情分支</div>
                      {currentStep.options.map((opt) => (
                        <button
                          key={opt.value}
                          onClick={() => chooseDecisionOption(opt)}
                          className="w-full max-w-md rounded border border-amber-500/65 bg-slate-950/92 px-5 py-3 text-sm font-medium text-slate-100 shadow-xl transition hover:border-amber-400 hover:bg-amber-500/20"
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  )}

                  {(currentStep.step_type === 'dialogue' || currentStep.step_type === 'narration') && (
                    <div
                      className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex min-h-[27%] flex-col justify-end px-[5%] pb-[3.2%] pt-12"
                      style={{
                        background:
                          'linear-gradient(180deg, rgba(0,0,0,0) 0%, rgba(0,0,0,0.68) 46%, rgba(0,0,0,0.94) 100%)',
                      }}
                    >
                      <div className="mx-auto flex w-full max-w-[92%] items-baseline">
                        {/* Left Column: Right-aligned cool silver-grey speaker name (matching PRTS/game UI) */}
                        <div className="w-[24%] shrink-0 pr-6 text-right">
                          {currentStep.speaker && (
                            <span className="text-[clamp(15px,1.45vw,30px)] font-semibold tracking-wide text-[#a8b0bc] drop-shadow-[0_1px_3px_rgba(0,0,0,0.95)]">
                              {currentStep.speaker}
                            </span>
                          )}
                        </div>
                        {/* Right Column: Left-aligned crisp white dialogue text */}
                        <div className="min-w-0 flex-1 pr-[5%]">
                          <p
                            className={`whitespace-pre-line text-[clamp(15px,1.45vw,30px)] leading-[1.68] drop-shadow-[0_1px_4px_rgba(0,0,0,0.98)] ${
                              currentStep.step_type === 'narration'
                                ? 'italic text-slate-200/95'
                                : 'font-medium text-white'
                            }`}
                          >
                            {renderedDialogueText}
                          </p>
                        </div>
                      </div>
                    </div>
                  )}
                </>
              )}

              {/* Subtle Fast-Forward Hold Indicator (inside stage top-right) */}
              {fastForward && !uiHidden && (
                <div className="pointer-events-none absolute right-3.5 top-3.5 z-30 flex items-center gap-1 rounded border border-amber-400 bg-amber-500/90 px-2.5 py-1 text-xs font-bold text-slate-950 shadow-lg">
                  <FastForward className="h-3.5 w-3.5" /> {(settings?.theater_fast_forward_rate ?? 2.0).toFixed(1)}× 快进中
                </div>
              )}

              {/* Layer 5: Floating HUD Controls ONLY in Fullscreen Mode (auto-fades on idle) */}
              {theaterImmersive && !uiHidden && (
                <div
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => e.stopPropagation()}
                  className={`pointer-events-none absolute inset-x-0 top-0 z-30 flex items-start justify-between p-4 transition-opacity duration-300 ${
                    fullscreenHudVisible || settingsOpen ? 'opacity-100' : 'opacity-0'
                  }`}
                >
                  <div className="pointer-events-auto flex items-center gap-2">
                    <button
                      onClick={exitToPicker}
                      className="flex items-center gap-1 rounded-md border border-white/15 bg-black/55 px-2.5 py-1.5 text-xs text-slate-100 backdrop-blur-md hover:border-amber-400/70"
                    >
                      <ArrowLeft className="h-3.5 w-3.5" /> 返回选章
                    </button>
                    <button
                      onClick={() => setSettingsOpen((v) => !v)}
                      className="flex items-center gap-1 rounded-md border border-white/15 bg-black/55 px-2.5 py-1.5 text-xs text-slate-100 backdrop-blur-md hover:border-amber-400/70"
                    >
                      <SettingsIcon className="h-3.5 w-3.5" /> 混音设置
                    </button>
                    <button
                      onClick={() => setLogOpen(true)}
                      className="flex items-center gap-1 rounded-md border border-white/15 bg-black/55 px-2.5 py-1.5 text-xs text-slate-100 backdrop-blur-md hover:border-amber-400/70"
                    >
                      <ScrollText className="h-3.5 w-3.5" /> LOG ({history.length})
                    </button>
                    <button
                      onClick={() => setUiHidden(true)}
                      className="flex items-center gap-1 rounded-md border border-white/15 bg-black/55 px-2.5 py-1.5 text-xs text-slate-100 backdrop-blur-md hover:border-amber-400/70"
                    >
                      <EyeOff className="h-3.5 w-3.5" /> 隐藏
                    </button>
                  </div>
                  <div className="pointer-events-auto flex items-center gap-2">
                    <button
                      onClick={() => {
                        const next = !autoPlay;
                        setAutoPlay(next);
                        setLockedFastForward(false);
                        updateSettings({ theater_auto_play: next }).catch(() => {});
                      }}
                      className={`rounded-md border px-3 py-1.5 text-xs font-semibold backdrop-blur-md ${
                        autoPlay
                          ? 'border-amber-400 bg-amber-500/85 text-slate-950'
                          : 'border-white/15 bg-black/55 text-slate-200 hover:border-amber-400/60'
                      }`}
                    >
                      自动 {autoPlay ? 'ON' : 'OFF'}
                    </button>
                    {timeline?.next_chapter_id && (
                      <button
                        onClick={() => timeline.next_chapter_id && setSelectedChapterId(timeline.next_chapter_id)}
                        className="flex items-center gap-1 rounded-md border border-white/15 bg-black/55 px-2.5 py-1.5 text-xs text-slate-100 backdrop-blur-md hover:border-amber-400/70"
                      >
                        下一节 <ChevronRight className="h-3.5 w-3.5" />
                      </button>
                    )}
                    <button
                      onClick={toggleFullscreen}
                      className="flex items-center gap-1 rounded-md border border-white/20 bg-black/65 px-2.5 py-1.5 text-xs text-slate-100 backdrop-blur-md hover:border-amber-400"
                    >
                      <Minimize2 className="h-3.5 w-3.5" /> 退出全屏
                    </button>
                  </div>
                </div>
              )}

              {/* Subtle Hidden-UI restore hint */}
              {uiHidden && (
                <div className="pointer-events-none absolute right-3 top-3 z-30 flex items-center gap-1 rounded bg-black/45 px-2.5 py-1 text-[11px] text-slate-300">
                  <Eye className="h-3 w-3" /> 单击画面或按 H 恢复界面
                </div>
              )}

              {/* Inline Audio Mixing Popover (positioned near top-left in fullscreen or bottom-left in normal mode) */}
              {settingsOpen && settings && (
                <div
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => e.stopPropagation()}
                  className={`absolute z-40 w-80 rounded-lg border border-white/15 bg-slate-950/94 p-4 text-xs text-slate-100 shadow-2xl backdrop-blur-md space-y-3 ${
                    theaterImmersive ? 'left-4 top-14' : 'bottom-3 left-4'
                  }`}
                >
                  <div className="flex items-center justify-between border-b border-white/10 pb-2">
                    <span className="font-bold text-amber-400">剧场三轨混音实时调节</span>
                    <button onClick={() => setSettingsOpen(false)} className="text-slate-400 hover:text-white">
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                  <label className="block space-y-1">
                    <div className="flex justify-between text-slate-300">
                      <span>TTS 角色语音音量</span>
                      <span className="font-mono">{Math.round((settings.playback_volume ?? 1) * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={settings.playback_volume ?? 1}
                      onChange={(e) => updateSettings({ playback_volume: parseFloat(e.target.value) }).catch(() => {})}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="block space-y-1">
                    <div className="flex justify-between text-slate-300">
                      <span>BGM 背景音乐音量</span>
                      <span className="font-mono">{Math.round((settings.theater_bgm_volume ?? 0.8) * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={settings.theater_bgm_volume ?? 0.8}
                      onChange={(e) => updateSettings({ theater_bgm_volume: parseFloat(e.target.value) }).catch(() => {})}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="block space-y-1">
                    <div className="flex justify-between text-slate-300">
                      <span>SFX 环境音效音量</span>
                      <span className="font-mono">{Math.round((settings.theater_sfx_volume ?? 0.75) * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={settings.theater_sfx_volume ?? 0.75}
                      onChange={(e) => updateSettings({ theater_sfx_volume: parseFloat(e.target.value) }).catch(() => {})}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="flex items-center justify-between pt-1 text-slate-200">
                    <span>说话时柔和闪避 BGM (Ducking)</span>
                    <input
                      type="checkbox"
                      checked={Boolean(settings.theater_bgm_ducking ?? true)}
                      onChange={(e) => updateSettings({ theater_bgm_ducking: e.target.checked }).catch(() => {})}
                      className="accent-amber-500"
                    />
                  </label>
                  <label className="flex items-center justify-between text-slate-200">
                    <span>文字吐字动画 (打字机效果)</span>
                    <input
                      type="checkbox"
                      checked={Boolean(settings.theater_typewriter ?? true)}
                      onChange={(e) => updateSettings({ theater_typewriter: e.target.checked }).catch(() => {})}
                      className="accent-amber-500"
                    />
                  </label>
                  <div className="flex items-center justify-between text-slate-300">
                    <span>快进倍速</span>
                    <select
                      value={settings.theater_fast_forward_rate ?? 2.0}
                      onChange={(e) => updateSettings({ theater_fast_forward_rate: parseFloat(e.target.value) }).catch(() => {})}
                      className="rounded border border-white/15 bg-slate-900 px-2 py-1 text-slate-100"
                    >
                      <option value={1.5}>1.5×</option>
                      <option value={2.0}>2.0×</option>
                      <option value={2.5}>2.5×</option>
                    </select>
                  </div>
                </div>
              )}

              {/* Interactive LOG History Overlay */}
              {logOpen && (
                <div
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => e.stopPropagation()}
                  onWheel={(e) => e.stopPropagation()}
                  className="absolute inset-0 z-40 flex flex-col bg-slate-950/92 backdrop-blur-md"
                >
                  <div className="flex items-center justify-between border-b border-white/10 px-6 py-3.5">
                    <div className="flex items-center gap-2 text-sm font-bold text-amber-400">
                      <ScrollText className="h-4 w-4" /> 剧情回顾 LOG（点击重播单句或跳转回溯）
                    </div>
                    <button
                      onClick={() => setLogOpen(false)}
                      className="rounded border border-white/15 px-2.5 py-1 text-xs text-slate-200 hover:border-amber-400"
                    >
                      关闭 (Esc)
                    </button>
                  </div>
                  <div ref={logListRef} className="flex-1 overflow-y-auto px-6 py-4 space-y-2.5">
                    {history.length === 0 ? (
                      <div className="py-12 text-center text-xs text-slate-400">
                        当前尚未推进过对白，点击画面开始观看后将自动记入回顾历史。
                      </div>
                    ) : (
                      history.map((entry, idx) => (
                        <div
                          key={`${entry.stepIndex}-${idx}`}
                          className="flex items-start justify-between gap-4 rounded-md border border-white/10 bg-white/[0.03] px-4 py-3 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <span className="mr-2 inline-block rounded bg-amber-500/15 px-2 py-0.5 font-semibold text-amber-300">
                              {entry.speaker}
                            </span>
                            <span className="leading-relaxed text-slate-100">{entry.text}</span>
                          </div>
                          <div className="flex shrink-0 items-center gap-1.5">
                            {entry.voiceUrl && (
                              <button
                                onClick={() => mixerRef.current?.playVoice(entry.voiceUrl)}
                                className="flex items-center gap-1 rounded border border-white/15 bg-white/5 px-2 py-1 text-[11px] text-slate-200 hover:border-amber-400 hover:text-amber-300"
                                title="重播此句语音"
                              >
                                <Volume2 className="h-3 w-3" /> 重播
                              </button>
                            )}
                            <button
                              onClick={() => jumpToLogStep(entry)}
                              className="flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 py-1 text-[11px] text-amber-300 hover:bg-amber-500/25"
                              title="回溯到这一句的场景与对话状态"
                            >
                              <RotateCcw className="h-3 w-3" /> 跳至此句
                            </button>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Integrated PRTS / ASTR Style Player Control Bar (Attached directly below 16:9 Stage) */}
            {!theaterImmersive && (
              <div className="flex h-[46px] w-full shrink-0 items-center justify-between gap-3 rounded-b-md border border-subtle bg-surface1 px-3.5 text-xs shadow-sm">
                {/* Left Controls: Continue, Manual|Auto|2x Segmented Group, Mixer, Status */}
                <div className="flex items-center gap-2">
                  <button
                    onClick={advanceStep}
                    disabled={!timeline || currentStep?.step_type === 'decision'}
                    className="inline-flex items-center gap-1.5 rounded bg-slate-900 px-3 py-1.5 font-semibold text-white transition hover:bg-slate-800 disabled:opacity-40 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
                    title="推进下一句 (Space / 左键)"
                  >
                    <Play className="h-3.5 w-3.5" /> 继续
                  </button>

                  <div className="inline-flex overflow-hidden rounded border border-subtle bg-surface2">
                    <button
                      onClick={() => {
                        setAutoPlay(false);
                        setLockedFastForward(false);
                        updateSettings({ theater_auto_play: false }).catch(() => {});
                      }}
                      className={`px-2.5 py-1 text-xs font-medium transition ${
                        playbackMode === 'manual'
                          ? 'bg-sky-600 text-white dark:bg-amber-500 dark:text-slate-950'
                          : 'text-txtMuted hover:text-txtPrimary'
                      }`}
                    >
                      手动
                    </button>
                    <button
                      onClick={() => {
                        setAutoPlay(true);
                        setLockedFastForward(false);
                        updateSettings({ theater_auto_play: true }).catch(() => {});
                      }}
                      className={`border-l border-subtle px-2.5 py-1 text-xs font-medium transition ${
                        playbackMode === 'auto'
                          ? 'bg-sky-600 text-white dark:bg-amber-500 dark:text-slate-950'
                          : 'text-txtMuted hover:text-txtPrimary'
                      }`}
                    >
                      自动
                    </button>
                    <button
                      onClick={() => setLockedFastForward((v) => !v)}
                      className={`border-l border-subtle px-2.5 py-1 text-xs font-medium transition ${
                        playbackMode === 'ff'
                          ? 'bg-amber-500 text-slate-950 font-semibold'
                          : 'text-txtMuted hover:text-txtPrimary'
                      }`}
                      title="切换 2× 快进，也可直接在画面上长按或按住 Ctrl 临时快进"
                    >
                      {(settings?.theater_fast_forward_rate ?? 2.0).toFixed(1)}×快进
                    </button>
                  </div>

                  <button
                    onClick={() => setSettingsOpen((v) => !v)}
                    className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-1 transition ${
                      settingsOpen
                        ? 'border-amber-500 bg-amber-500/15 text-amber-600 dark:text-amber-300'
                        : 'border-subtle bg-surface2 text-txtPrimary hover:border-amber-500/60'
                    }`}
                    title="调节语音 / BGM / SFX 三轨混音"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" /> 混音
                    {bgmState.active && (
                      <Music2 className={`h-3.5 w-3.5 ${bgmState.playing ? 'text-emerald-500 animate-pulse' : 'text-txtMuted'}`} />
                    )}
                  </button>

                  {timeline && (
                    <span className="hidden items-center gap-1.5 font-mono text-[11px] text-txtMuted tabular-nums sm:inline-flex">
                      {voicePlaying && <Volume2 className="h-3.5 w-3.5 text-emerald-500 animate-pulse" />}
                      {currentIndex + 1} / {steps.length}
                    </span>
                  )}
                </div>

                {/* Right Controls: LOG, Hide UI, Fullscreen, Skip to Next Chapter */}
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => setLogOpen((v) => !v)}
                    className={`inline-flex items-center gap-1 rounded border px-2.5 py-1 transition ${
                      logOpen
                        ? 'border-amber-500 bg-amber-500/15 text-amber-600 dark:text-amber-300'
                        : 'border-subtle bg-surface2 text-txtPrimary hover:border-amber-500/60'
                    }`}
                    title="剧情回顾 LOG (L / 滚轮上滑)"
                  >
                    <ScrollText className="h-3.5 w-3.5" /> 文本 ({history.length})
                  </button>
                  <button
                    onClick={() => setUiHidden((v) => !v)}
                    className="inline-flex items-center gap-1 rounded border border-subtle bg-surface2 px-2.5 py-1 text-txtPrimary hover:border-amber-500/60"
                    title="隐藏字幕只看立绘 (H)"
                  >
                    {uiHidden ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />} 隐藏
                  </button>
                  <button
                    onClick={toggleFullscreen}
                    className="inline-flex items-center gap-1 rounded border border-subtle bg-surface2 px-2.5 py-1 text-txtPrimary hover:border-amber-500/60"
                    title="沉浸全屏 (F11)"
                  >
                    <Maximize2 className="h-3.5 w-3.5" /> 全屏
                  </button>
                  <button
                    onClick={() => timeline?.next_chapter_id && setSelectedChapterId(timeline.next_chapter_id)}
                    disabled={!timeline?.next_chapter_id}
                    className="inline-flex items-center gap-1 rounded border border-subtle bg-surface2 px-2.5 py-1 text-txtPrimary hover:border-amber-500/60 disabled:opacity-40"
                    title="跳至下一节剧情"
                  >
                    跳过本节 <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}
        </div>
      </div>
    </div>
  );
}
