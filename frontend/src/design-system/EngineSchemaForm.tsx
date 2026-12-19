import type { EngineDescriptor } from '../types/api';

/**
 * Declarative engine parameter renderer:
 * Automatically builds controls from backend EngineCapabilitySchema without hardcoded branches.
 */
export function EngineSchemaForm({
  engine,
  values,
  onChange,
}: {
  engine: EngineDescriptor | undefined;
  values: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}) {
  if (!engine) return null;

  const update = (key: string, val: unknown) => {
    onChange({ ...values, [key]: val });
  };

  return (
    <div className="space-y-3">
      {engine.parameter_schema.map((field) => {
        const cur = values[field.key] ?? field.default;
        if (field.type === 'select') {
          return (
            <label key={field.key} className="block">
              <span className="mb-1 block text-xs text-txtMuted">{field.label}</span>
              <select
                value={String(cur ?? '')}
                onChange={(e) => update(field.key, e.target.value)}
                className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
              >
                {(field.options || []).map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          );
        }
        if (field.type === 'slider') {
          const num = Number(cur ?? field.default ?? 1.0);
          return (
            <label key={field.key} className="block">
              <div className="mb-1 flex items-center justify-between text-xs">
                <span className="text-txtMuted">{field.label}</span>
                <span className="font-mono text-amber-700 dark:text-amber-400 tabular-nums">{num.toFixed(1)}×</span>
              </div>
              <input
                type="range"
                min={field.min ?? 0.5}
                max={field.max ?? 2.0}
                step={field.step ?? 0.1}
                value={num}
                onChange={(e) => update(field.key, parseFloat(e.target.value))}
                className="w-full accent-amber-500"
              />
            </label>
          );
        }
        return (
          <label key={field.key} className="block">
            <span className="mb-1 block text-xs text-txtMuted">{field.label}</span>
            <input
              type="text"
              value={String(cur ?? '')}
              onChange={(e) => update(field.key, e.target.value)}
              className="w-full rounded border border-subtle bg-surface2 px-2.5 py-1.5 text-xs text-txtPrimary focus:border-amber-500 focus:outline-none"
            />
          </label>
        );
      })}
    </div>
  );
}
