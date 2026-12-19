/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        canvas: 'var(--bg-canvas)',
        surface1: 'var(--bg-surface-1)',
        surface2: 'var(--bg-surface-2)',
        subtle: 'var(--border-subtle)',
        accent: 'var(--accent-primary)',
        cyanGlow: 'var(--accent-cyan)',
        txtPrimary: 'var(--text-primary)',
        txtMuted: 'var(--text-muted)',
      },
      fontFamily: {
        sans: ['"HarmonyOS Sans SC"', '"Microsoft YaHei UI"', 'Inter', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
};
