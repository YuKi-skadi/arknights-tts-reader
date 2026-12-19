import React, { useEffect, useRef, useState } from 'react';
import { assetUrl } from '../../core/apiClient';
import type {
  TheaterBackdropLayer,
  TheaterImageTween,
  TheaterSceneSnapshot,
  TheaterSlotMotion,
  TheaterSlotSprite,
} from '../../types/api';

type SlotKey = 'left' | 'center' | 'right';

const SLOT_ORDER: SlotKey[] = ['left', 'center', 'right'];
const SLOT_ANCHOR_X: Record<SlotKey, number> = {
  left: 440,
  center: 640,
  right: 840,
};

function backdropTransform(x = 0, y = 0, sx = 1, sy = 1): string {
  return `translate(${(x / 1280) * 100}%, ${(-y / 720) * 100}%) scale(${sx}, ${sy})`;
}

interface SingleBackdropProps {
  layer: TheaterBackdropLayer;
  opacity: number;
  fadeDurationSec: number;
  fastForward: boolean;
  zIndex: number;
}

function SingleBackdrop({ layer, opacity, fadeDurationSec, fastForward, zIndex }: SingleBackdropProps) {
  const imgRef = useRef<HTMLImageElement | null>(null);
  const lastTweenIdRef = useRef<number | null>(null);
  const activeAnimRef = useRef<Animation | null>(null);

  const tween: TheaterImageTween | null | undefined = layer.tween;

  useEffect(() => {
    const el = imgRef.current;
    if (!el || !tween) return;
    const tid = tween.id ?? -1;
    if (tid !== -1 && lastTweenIdRef.current === tid) return;
    lastTweenIdRef.current = tid;

    if (activeAnimRef.current) {
      activeAnimRef.current.cancel();
      activeAnimRef.current = null;
    }

    const fromT = backdropTransform(tween.x_from, tween.y_from, tween.x_scale_from, tween.y_scale_from);
    const toT = backdropTransform(tween.x_to, tween.y_to, tween.x_scale_to, tween.y_scale_to);
    const durMs = fastForward ? 0 : Math.max(0, tween.duration * 1000);

    if (durMs <= 0 || typeof el.animate !== 'function') {
      el.style.transform = toT;
      return;
    }

    const anim = el.animate([{ transform: fromT }, { transform: toT }], {
      duration: durMs,
      easing: 'ease-out',
      fill: 'forwards',
    });
    activeAnimRef.current = anim;
  }, [tween, fastForward]);

  useEffect(() => {
    return () => {
      activeAnimRef.current?.cancel();
    };
  }, []);

  const staticTransform = backdropTransform(
    layer.x ?? 0,
    layer.y ?? 0,
    layer.x_scale ?? 1,
    layer.y_scale ?? 1,
  );
  const effFade = fastForward ? 0 : fadeDurationSec;

  return (
    <img
      ref={imgRef}
      src={assetUrl(layer.url)}
      alt={layer.key}
      draggable={false}
      style={{
        zIndex,
        opacity,
        transform: staticTransform,
        transition: effFade > 0 ? `opacity ${effFade}s ease` : 'none',
      }}
      className="absolute inset-0 h-full w-full object-cover will-change-transform"
    />
  );
}

interface BackdropEntry {
  uid: number;
  layer: TheaterBackdropLayer;
  visible: boolean;
  fadeSec: number;
}

export function CrossfadeBackdrop({
  layer,
  fastForward,
  isCg = false,
}: {
  layer: TheaterBackdropLayer | null | undefined;
  fastForward: boolean;
  isCg?: boolean;
}) {
  const uidRef = useRef(0);
  const [entries, setEntries] = useState<BackdropEntry[]>([]);
  const timersRef = useRef<number[]>([]);

  useEffect(() => {
    return () => {
      timersRef.current.forEach((t) => window.clearTimeout(t));
      timersRef.current = [];
    };
  }, []);

  useEffect(() => {
    const nextUrl = layer?.url || '';
    const fadeSec = fastForward ? 0 : Math.max(0, layer?.fadetime ?? 0.45);

    setEntries((prev) => {
      const currentTop = prev[prev.length - 1];
      if (!nextUrl) {
        if (prev.length === 0) return prev;
        const faded = prev.map((e) => ({ ...e, visible: false, fadeSec: fadeSec || 0.35 }));
        const cleanupMs = Math.round((fadeSec || 0.35) * 1000) + 60;
        const t = window.setTimeout(() => {
          setEntries((cur) => cur.filter((x) => x.visible));
        }, cleanupMs);
        timersRef.current.push(t);
        return faded;
      }

      if (currentTop && currentTop.layer.url === nextUrl && currentTop.visible) {
        // Same image: just propagate updated tween/position without crossfading
        return [...prev.slice(0, -1), { ...currentTop, layer: layer! }];
      }

      uidRef.current += 1;
      const newUid = uidRef.current;
      const newEntry: BackdropEntry = {
        uid: newUid,
        layer: layer!,
        visible: fadeSec <= 0,
        fadeSec,
      };

      const nextList = [...prev.slice(-1), newEntry];
      if (fadeSec > 0) {
        window.requestAnimationFrame(() => {
          window.requestAnimationFrame(() => {
            setEntries((cur) =>
              cur.map((x) => (x.uid === newUid ? { ...x, visible: true } : x)),
            );
          });
        });
        const t = window.setTimeout(() => {
          setEntries((cur) => {
            const idx = cur.findIndex((x) => x.uid === newUid);
            return idx > 0 ? cur.slice(idx) : cur;
          });
        }, Math.round(fadeSec * 1000) + 80);
        timersRef.current.push(t);
      } else {
        return [newEntry];
      }
      return nextList;
    });
  }, [layer?.url, layer?.fadetime, layer?.tween?.id, layer?.x, layer?.y, layer?.x_scale, layer?.y_scale, fastForward]);

  if (entries.length === 0) return null;

  return (
    <div
      className={
        isCg
          ? 'pointer-events-none absolute inset-0 z-[13] overflow-hidden'
          : 'pointer-events-none absolute inset-0 z-0 overflow-hidden'
      }
    >
      {entries.map((entry, idx) => (
        <SingleBackdrop
          key={entry.uid}
          layer={entry.layer}
          opacity={entry.visible ? 1 : 0}
          fadeDurationSec={entry.fadeSec}
          fastForward={fastForward}
          zIndex={idx + 1}
        />
      ))}
    </div>
  );
}

interface ActiveSpriteProps {
  slotKey: SlotKey;
  sprite: TheaterSlotSprite;
  motion?: TheaterSlotMotion;
  stepIndex: number;
  fastForward: boolean;
}

function spriteBoxStyle(slotKey: SlotKey, sp: TheaterSlotSprite): React.CSSProperties {
  const lay = sp.layout || { x: 0, y: 180, w: 1024, h: 1024 };
  const ox = sp.offset_x ?? 0;
  const oy = sp.offset_y ?? 0;
  const leftPct = ((SLOT_ANCHOR_X[slotKey] - lay.w / 2 + lay.x + ox) / 1280) * 100;
  const topPct = ((720 - lay.h / 2 - lay.y - oy) / 720) * 100;
  const widthPct = (lay.w / 1280) * 100;
  const heightPct = (lay.h / 720) * 100;
  return {
    left: `${leftPct}%`,
    top: `${topPct}%`,
    width: `${widthPct}%`,
    height: `${heightPct}%`,
    zIndex: sp.focus ? 12 : 10,
    opacity: sp.alpha ?? 1,
    filter: sp.focus ? 'brightness(1)' : 'brightness(0.52)',
    transition: 'filter 240ms ease',
  };
}

function ActiveSprite({ slotKey, sprite, motion, stepIndex, fastForward }: ActiveSpriteProps) {
  const imgRef = useRef<HTMLImageElement | null>(null);
  const lastAnimStepRef = useRef<number>(-1);
  const mountedRef = useRef(false);

  useEffect(() => {
    const el = imgRef.current;
    if (!el || typeof el.animate !== 'function') return;

    const isFirstMount = !mountedRef.current;
    mountedRef.current = true;

    if (fastForward) {
      el.getAnimations().forEach((a) => a.cancel());
      return;
    }

    if (motion && lastAnimStepRef.current !== stepIndex) {
      lastAnimStepRef.current = stepIndex;
      el.getAnimations().forEach((a) => a.cancel());

      const lay = sprite.layout || { x: 0, y: 180, w: 1024, h: 1024 };
      const dxPct = ((motion.x_from - motion.x_to) / Math.max(1, lay.w)) * 100;
      const dyPct = (-(motion.y_from - motion.y_to) / Math.max(1, lay.h)) * 100;
      const durMs = Math.max(0, (motion.duration || 0) * 1000);

      if (durMs > 0 && (dxPct !== 0 || dyPct !== 0 || motion.a_from !== motion.a_to)) {
        el.animate(
          [
            { transform: `translate(${dxPct}%, ${dyPct}%)`, opacity: motion.a_from },
            { transform: 'translate(0%, 0%)', opacity: motion.a_to },
          ],
          {
            duration: durMs,
            easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
            fill: 'none',
          },
        );
      }

      if (motion.action === 'shake') {
        const shakeMs = Math.max(220, durMs || 380);
        el.animate(
          [
            { transform: 'translate(0px, 0px)' },
            { transform: 'translate(-10px, 0px)' },
            { transform: 'translate(10px, 0px)' },
            { transform: 'translate(-6px, 0px)' },
            { transform: 'translate(6px, 0px)' },
            { transform: 'translate(0px, 0px)' },
          ],
          { duration: shakeMs, easing: 'ease-in-out' },
        );
      } else if (motion.action === 'jump') {
        const jumpMs = Math.max(260, durMs || 360);
        el.animate(
          [
            { transform: 'translateY(0%)' },
            { transform: 'translateY(-4%)' },
            { transform: 'translateY(0%)' },
          ],
          { duration: jumpMs, easing: 'ease-out' },
        );
      }
      return;
    }

    if (isFirstMount) {
      const fadeMs = Math.max(0, (sprite.fadetime ?? 0.25) * 1000);
      if (fadeMs > 0) {
        el.animate([{ opacity: 0 }, { opacity: sprite.alpha ?? 1 }], {
          duration: fadeMs,
          easing: 'ease-out',
        });
      }
    }
  }, [stepIndex, motion, sprite.fadetime, sprite.alpha, sprite.layout, fastForward]);

  return (
    <img
      ref={imgRef}
      src={assetUrl(sprite.url)}
      alt={sprite.char_key}
      draggable={false}
      style={spriteBoxStyle(slotKey, sprite)}
      className="absolute max-w-none object-contain select-none will-change-transform"
    />
  );
}

interface ExitingSprite {
  uid: number;
  slotKey: SlotKey;
  sprite: TheaterSlotSprite;
  fadeSec: number;
  fading: boolean;
}

function baseCharId(charKey: string): string {
  return charKey.split('#')[0];
}

export function CharacterStandeeLayer({
  slots,
  slotMotions,
  stepIndex,
  fastForward,
}: {
  slots: Partial<Record<SlotKey, TheaterSlotSprite>> | undefined;
  slotMotions: Partial<Record<SlotKey, TheaterSlotMotion>> | undefined;
  stepIndex: number;
  fastForward: boolean;
}) {
  const prevSlotsRef = useRef<Partial<Record<SlotKey, TheaterSlotSprite>>>({});
  const uidRef = useRef(0);
  const [exiting, setExiting] = useState<ExitingSprite[]>([]);

  useEffect(() => {
    const prev = prevSlotsRef.current;
    const curr = slots || {};
    const newlyExiting: ExitingSprite[] = [];

    if (!fastForward) {
      for (const sk of SLOT_ORDER) {
        const oldSp = prev[sk];
        const newSp = curr[sk];
        if (!oldSp || !oldSp.url || (oldSp.alpha ?? 1) <= 0.01) continue;
        if (!newSp || baseCharId(oldSp.char_key) !== baseCharId(newSp.char_key)) {
          uidRef.current += 1;
          const fadeSec = Math.max(0.12, Math.min(0.8, newSp?.fadetime ?? oldSp.fadetime ?? 0.25));
          newlyExiting.push({
            uid: uidRef.current,
            slotKey: sk,
            sprite: oldSp,
            fadeSec,
            fading: false,
          });
        }
      }
    }

    prevSlotsRef.current = curr;

    if (newlyExiting.length > 0) {
      const uids = new Set(newlyExiting.map((x) => x.uid));
      setExiting((list) => [...list, ...newlyExiting]);
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
          setExiting((list) => list.map((x) => (uids.has(x.uid) ? { ...x, fading: true } : x)));
        });
      });
      const maxFade = Math.max(...newlyExiting.map((x) => x.fadeSec));
      window.setTimeout(() => {
        setExiting((list) => list.filter((x) => !uids.has(x.uid)));
      }, Math.round(maxFade * 1000) + 60);
    }
  }, [slots, stepIndex, fastForward]);

  return (
    <div className="pointer-events-none absolute inset-0 z-10 overflow-hidden">
      {exiting.map((item) => (
        <img
          key={`exit-${item.uid}`}
          src={assetUrl(item.sprite.url)}
          alt={item.sprite.char_key}
          draggable={false}
          style={{
            ...spriteBoxStyle(item.slotKey, item.sprite),
            zIndex: 9,
            opacity: item.fading ? 0 : item.sprite.alpha ?? 1,
            transition: `opacity ${item.fadeSec}s ease-out`,
          }}
          className="absolute max-w-none object-contain select-none"
        />
      ))}

      {SLOT_ORDER.map((slotKey) => {
        const sp = slots?.[slotKey];
        if (!sp?.url) return null;
        return (
          <ActiveSprite
            key={`${slotKey}-${baseCharId(sp.char_key)}`}
            slotKey={slotKey}
            sprite={sp}
            motion={slotMotions?.[slotKey]}
            stepIndex={stepIndex}
            fastForward={fastForward}
          />
        );
      })}
    </div>
  );
}

export function BlockerOverlay({
  blocker,
  fadeout,
  stepIndex,
  fastForward,
}: {
  blocker: TheaterSceneSnapshot['blocker'] | undefined;
  fadeout: TheaterSceneSnapshot['blocker_fadeout'] | undefined;
  stepIndex: number;
  fastForward: boolean;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const lastStepRef = useRef<number>(-1);

  useEffect(() => {
    const el = ref.current;
    if (!el || fastForward || typeof el.animate !== 'function') return;
    if (lastStepRef.current === stepIndex) return;
    lastStepRef.current = stepIndex;

    el.getAnimations().forEach((a) => a.cancel());

    if (fadeout && fadeout.fadetime > 0.01) {
      el.animate(
        [
          { backgroundColor: `rgba(${fadeout.r}, ${fadeout.g}, ${fadeout.b}, ${fadeout.afrom})` },
          { backgroundColor: `rgba(${fadeout.r}, ${fadeout.g}, ${fadeout.b}, 0)` },
        ],
        { duration: fadeout.fadetime * 1000, easing: 'ease-out', fill: 'none' },
      );
      return;
    }

    if (blocker && blocker.afrom !== null && blocker.afrom !== undefined && blocker.fadetime > 0.01) {
      el.animate(
        [
          { backgroundColor: `rgba(${blocker.r}, ${blocker.g}, ${blocker.b}, ${blocker.afrom})` },
          { backgroundColor: `rgba(${blocker.r}, ${blocker.g}, ${blocker.b}, ${blocker.a})` },
        ],
        { duration: blocker.fadetime * 1000, easing: 'ease-out', fill: 'none' },
      );
    }
  }, [blocker, fadeout, stepIndex, fastForward]);

  const bg = blocker
    ? `rgba(${blocker.r}, ${blocker.g}, ${blocker.b}, ${blocker.a})`
    : 'rgba(0, 0, 0, 0)';
  const dur = fastForward ? 0 : blocker?.fadetime ?? 0.3;

  return (
    <div
      ref={ref}
      className="pointer-events-none absolute inset-0 z-[15]"
      style={{
        backgroundColor: bg,
        transition: dur > 0 ? `background-color ${dur}s ease` : 'none',
      }}
    />
  );
}

export function CurtainOverlay({
  curtains,
  fastForward,
}: {
  curtains: TheaterSceneSnapshot['curtains'] | undefined;
  fastForward: boolean;
}) {
  if (!curtains || Object.keys(curtains).length === 0) return null;

  const sides: ('top' | 'bottom' | 'left' | 'right')[] = ['top', 'bottom', 'left', 'right'];
  return (
    <div className="pointer-events-none absolute inset-0 z-[16] overflow-hidden">
      {sides.map((side) => {
        const c = curtains[side];
        if (!c || c.fill <= 0.001) return null;
        const pct = `${Math.round(c.fill * 1000) / 10}%`;
        const dur = fastForward ? 0 : c.fadetime;
        const isVert = side === 'top' || side === 'bottom';
        const style: React.CSSProperties = {
          position: 'absolute',
          backgroundColor: '#000',
          transition: dur > 0 ? `${isVert ? 'height' : 'width'} ${dur}s ease-out` : 'none',
          ...(side === 'top' ? { top: 0, left: 0, right: 0, height: pct } : {}),
          ...(side === 'bottom' ? { bottom: 0, left: 0, right: 0, height: pct } : {}),
          ...(side === 'left' ? { top: 0, bottom: 0, left: 0, width: pct } : {}),
          ...(side === 'right' ? { top: 0, bottom: 0, right: 0, width: pct } : {}),
        };
        return <div key={side} style={style} />;
      })}
    </div>
  );
}
