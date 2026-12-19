import React from 'react';
import { X } from 'lucide-react';
import { useAppStore } from '../stores/useAppStore';

export function Button({
  children,
  variant = 'secondary',
  size = 'md',
  className = '',
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'cyan';
  size?: 'xs' | 'sm' | 'md';
}) {
  const base =
    'inline-flex items-center justify-center gap-1.5 rounded font-medium transition-all disabled:opacity-45 disabled:cursor-not-allowed select-none';
  const sizes = {
    xs: 'px-2 py-1 text-xs',
    sm: 'px-2.5 py-1.5 text-xs',
    md: 'px-3.5 py-2 text-sm',
  }[size];
  const variants = {
    primary: 'bg-amber-500 text-slate-950 hover:bg-amber-400 active:bg-amber-600 shadow-sm font-semibold',
    cyan: 'bg-sky-100 text-sky-900 border border-sky-400 hover:bg-sky-200 dark:bg-cyan-500/15 dark:text-cyan-300 dark:border-cyan-500/40 dark:hover:bg-cyan-500/25',
    secondary: 'bg-surface2 text-txtPrimary border border-subtle hover:border-amber-500/70',
    ghost: 'text-txtMuted hover:text-txtPrimary hover:bg-surface2',
    danger: 'bg-red-50 text-red-700 border border-red-300 hover:bg-red-100 dark:bg-red-500/15 dark:text-red-400 dark:border-red-500/40 dark:hover:bg-red-500/25',
  }[variant];

  return (
    <button className={`${base} ${sizes} ${variants} ${className}`} {...props}>
      {children}
    </button>
  );
}

export function Badge({
  children,
  tone = 'neutral',
  className = '',
}: {
  children: React.ReactNode;
  tone?: 'neutral' | 'amber' | 'cyan' | 'green' | 'red' | 'purple';
  className?: string;
}) {
  const tones = {
    neutral: 'bg-surface2 text-txtMuted border-subtle',
    amber: 'bg-amber-100 text-amber-900 border-amber-400 dark:bg-amber-500/15 dark:text-amber-400 dark:border-amber-500/35',
    cyan: 'bg-sky-100 text-sky-900 border-sky-400 dark:bg-cyan-500/15 dark:text-cyan-300 dark:border-cyan-500/35',
    green: 'bg-emerald-100 text-emerald-900 border-emerald-400 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-500/35',
    red: 'bg-red-100 text-red-800 border-red-400 dark:bg-red-500/15 dark:text-red-400 dark:border-red-500/35',
    purple: 'bg-violet-100 text-violet-900 border-violet-400 dark:bg-violet-500/15 dark:text-violet-300 dark:border-violet-500/35',
  }[tone];
  return (
    <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] font-medium ${tones} ${className}`}>
      {children}
    </span>
  );
}

export function SlideOverDrawer({
  open,
  title,
  subtitle,
  widthClass = 'w-[460px]',
  onClose,
  footer,
  children,
}: {
  open: boolean;
  title: string;
  subtitle?: string;
  widthClass?: string;
  onClose: () => void;
  footer?: React.ReactNode;
  children: React.ReactNode;
}) {
  React.useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div className="fixed inset-0 bg-black/50 backdrop-blur-[2px]" onClick={onClose} />
      <aside className={`relative z-50 flex h-full max-w-[92vw] flex-col border-l border-subtle bg-surface1 shadow-2xl ${widthClass}`}>
        <div className="flex items-start justify-between border-b border-subtle px-5 py-3.5">
          <div>
            <h3 className="text-sm font-semibold text-txtPrimary">{title}</h3>
            {subtitle && <p className="mt-0.5 text-xs text-txtMuted">{subtitle}</p>}
          </div>
          <button onClick={onClose} className="rounded p-1 text-txtMuted hover:bg-surface2 hover:text-txtPrimary">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-5">{children}</div>
        {footer && <div className="border-t border-subtle bg-surface2/50 px-5 py-3">{footer}</div>}
      </aside>
    </div>
  );
}

export function ToastStack() {
  const toasts = useAppStore((s) => s.toasts);
  const dismiss = useAppStore((s) => s.dismissToast);
  if (!toasts.length) return null;
  return (
    <div className="pointer-events-none fixed bottom-16 right-4 z-50 flex flex-col gap-2">
      {toasts.map((t) => (
        <div
          key={t.id}
          onClick={() => dismiss(t.id)}
          className={`pointer-events-auto cursor-pointer rounded border px-3.5 py-2 text-xs shadow-lg backdrop-blur-md ${
            t.kind === 'error'
              ? 'border-red-500/45 bg-red-950/85 text-red-200'
              : t.kind === 'success'
                ? 'border-emerald-500/45 bg-emerald-950/85 text-emerald-200'
                : 'border-subtle bg-surface1/95 text-txtPrimary'
          }`}
        >
          {t.message}
        </div>
      ))}
    </div>
  );
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}
