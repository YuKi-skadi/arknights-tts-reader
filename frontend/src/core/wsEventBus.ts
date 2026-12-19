import { wsEventsUrl } from './apiClient';
import { audioEngine } from './audioEngine';
import { useAppStore } from '../stores/useAppStore';
import type { ComputeStatus, TaskItem } from '../types/api';

class WsEventBus {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;

  start(): void {
    this.connect();
  }

  send(event: string, payload: Record<string, unknown>): boolean {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      try {
        this.ws.send(JSON.stringify({ event, payload }));
        return true;
      } catch {
        return false;
      }
    }
    return false;
  }

  private connect(): void {
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    try {
      const ws = new WebSocket(wsEventsUrl());
      this.ws = ws;
      ws.onmessage = (ev) => this.handleMessage(ev.data);
      ws.onclose = () => {
        this.ws = null;
        if (this.reconnectTimer === null) {
          this.reconnectTimer = window.setTimeout(() => {
            this.reconnectTimer = null;
            this.connect();
          }, 1800);
        }
      };
      ws.onerror = () => ws.close();
    } catch {
      // retry shortly
    }
  }

  private handleMessage(raw: string): void {
    try {
      const env = JSON.parse(raw) as { event: string; payload: Record<string, unknown> };
      const store = useAppStore.getState();

      switch (env.event) {
        case 'compute.status_updated':
          store.setCompute(env.payload as unknown as ComputeStatus);
          break;
        case 'task.updated':
          store.upsertTask(env.payload as unknown as TaskItem);
          break;
        case 'queue.state_changed':
          store.setQueueState(Boolean(env.payload.running), Boolean(env.payload.paused));
          break;
        case 'system.shutdown_countdown':
          store.setShutdownCountdown(
            Boolean(env.payload.active),
            Number(env.payload.remaining_seconds || 0),
          );
          break;
        case 'native.fullscreen_changed':
          store.setTheaterImmersive(Boolean(env.payload.fullscreen));
          break;
        case 'playback.sync': {
          const action = String(env.payload.action || '');
          if (action === 'replay') audioEngine.replayLast();
          if (action === 'pause' || action === 'stop') audioEngine.stop();
          if (action === 'rate_changed' && env.payload.playback_rate) {
            audioEngine.setRate(Number(env.payload.playback_rate));
          }
          break;
        }
      }
    } catch {
      // ignore malformed event
    }
  }
}

export const wsEventBus = new WsEventBus();
