/**
 * Native Bridge wrapper around PySide6 QWebChannel (window.arkNative),
 * with seamless graceful degradation in standalone browser dev mode.
 */

import { apiRequest } from './apiClient';

interface QtNativeObject {
  getBootstrapInfo: (cb: (res: string) => void) => void;
  setWindowTheme: (theme: string) => void;
  toggleFullscreen: (cb?: (res: boolean) => void) => void;
  setFullscreen: (enabled: boolean, cb?: (res: boolean) => void) => void;
  pickLocalFile: (kind: string, multi: boolean, cb: (res: string) => void) => void;
}

declare global {
  interface Window {
    qt?: { webChannelTransport?: unknown };
    QWebChannel?: new (
      transport: unknown,
      cb: (channel: { objects: { arkNative?: QtNativeObject } }) => void,
    ) => void;
  }
}

class NativeBridgeClient {
  private nativeObj: QtNativeObject | null = null;
  private readyPromise: Promise<void>;
  private httpShellConfirmed = false;

  constructor() {
    this.readyPromise = new Promise((resolve) => {
      const tryConnect = () => {
        if (window.qt?.webChannelTransport && window.QWebChannel) {
          new window.QWebChannel(window.qt.webChannelTransport, (channel) => {
            this.nativeObj = channel.objects.arkNative ?? null;
            resolve();
          });
        } else {
          resolve();
        }
      };
      if (document.readyState === 'complete') {
        tryConnect();
      } else {
        window.addEventListener('load', tryConnect, { once: true });
      }
    });
  }

  async init(): Promise<{ apiBaseUrl: string; sessionToken: string; isDesktopShell: boolean }> {
    await this.readyPromise;
    const params = new URLSearchParams(window.location.search);
    const urlToken = params.get('token') || '';
    if (this.nativeObj) {
      return new Promise((resolve) => {
        this.nativeObj!.getBootstrapInfo((raw) => {
          try {
            const parsed = JSON.parse(raw);
            this.httpShellConfirmed = Boolean(parsed.isDesktopShell);
            resolve(parsed);
          } catch {
            this.httpShellConfirmed = true;
            resolve({ apiBaseUrl: '', sessionToken: urlToken, isDesktopShell: true });
          }
        });
      });
    }
    return {
      apiBaseUrl: '',
      sessionToken: urlToken || 'dev-token',
      isDesktopShell: false,
    };
  }

  async probeHttpShell(): Promise<boolean> {
    if (this.nativeObj) return true;
    try {
      const res = await apiRequest<{ is_desktop_shell: boolean }>('/api/v1/native/status');
      this.httpShellConfirmed = Boolean(res.is_desktop_shell);
      return this.httpShellConfirmed;
    } catch {
      return false;
    }
  }

  get isDesktopShell(): boolean {
    return this.nativeObj !== null || this.httpShellConfirmed;
  }

  setWindowTheme(theme: 'dark' | 'light'): void {
    if (this.nativeObj) {
      this.nativeObj.setWindowTheme(theme);
    } else {
      apiRequest('/api/v1/native/theme', { method: 'POST', body: JSON.stringify({ theme }) }).catch(() => {});
    }
  }

  async toggleFullscreen(): Promise<boolean> {
    await this.readyPromise;
    if (this.nativeObj) {
      return new Promise((resolve) => {
        this.nativeObj!.toggleFullscreen((val) => resolve(Boolean(val)));
      });
    }
    try {
      const res = await apiRequest<{ ok: boolean; fullscreen: boolean }>('/api/v1/native/fullscreen', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      if (res.ok) return Boolean(res.fullscreen);
    } catch {
      // Browser fallback via DOM Fullscreen API
    }
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen?.().catch(() => {});
      return true;
    }
    await document.exitFullscreen?.().catch(() => {});
    return false;
  }

  async setFullscreen(enabled: boolean): Promise<boolean> {
    await this.readyPromise;
    if (this.nativeObj) {
      return new Promise((resolve) => {
        this.nativeObj!.setFullscreen(enabled, (val) => resolve(Boolean(val)));
      });
    }
    try {
      const res = await apiRequest<{ ok: boolean; fullscreen: boolean }>('/api/v1/native/fullscreen', {
        method: 'POST',
        body: JSON.stringify({ fullscreen: enabled }),
      });
      if (res.ok) return Boolean(res.fullscreen);
    } catch {
      // ignore
    }
    if (enabled && !document.fullscreenElement) {
      await document.documentElement.requestFullscreen?.().catch(() => {});
    } else if (!enabled && document.fullscreenElement) {
      await document.exitFullscreen?.().catch(() => {});
    }
    return enabled;
  }

  async pickLocalDirectory(): Promise<string | null> {
    await this.readyPromise;
    if (!this.nativeObj) return null;
    return new Promise((resolve) => {
      this.nativeObj!.pickLocalFile('directory', false, (raw) => {
        try {
          const arr = JSON.parse(raw) as string[];
          resolve(arr[0] || null);
        } catch {
          resolve(null);
        }
      });
    });
  }
}

export const nativeBridge = new NativeBridgeClient();
