import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { AuthService } from './auth.service';
import { ChatEvent, Citation, CuratedHit } from './models';

export interface ChatAsk {
  question: string;
  dept_ids?: number[];
  model?: string;
  top_k?: number;
}

/**
 * `POST /api/chat` returns `text/event-stream`, but the browser must send a bearer token —
 * `EventSource` cannot set headers, so the stream is consumed with `fetch` +
 * `ReadableStream` and the SSE frames are parsed here.
 */
@Injectable({ providedIn: 'root' })
export class ChatService {
  private readonly auth = inject(AuthService);

  ask(request: ChatAsk): Observable<ChatEvent> {
    return new Observable<ChatEvent>((subscriber) => {
      const controller = new AbortController();
      const token = this.auth.token();

      void (async () => {
        try {
          const response = await fetch('/api/chat', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              ...(token ? { Authorization: `Bearer ${token}` } : {}),
            },
            body: JSON.stringify(request),
            signal: controller.signal,
          });

          if (!response.ok || !response.body) {
            const detail = await response.text().catch(() => '');
            subscriber.next({
              kind: 'error',
              message: detail || `HTTP ${response.status} ${response.statusText}`,
            });
            subscriber.complete();
            return;
          }

          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = '';

          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });

            // SSE frames are separated by a blank line.
            let split = buffer.indexOf('\n\n');
            while (split !== -1) {
              const frame = buffer.slice(0, split);
              buffer = buffer.slice(split + 2);
              const event = parseFrame(frame);
              if (event) subscriber.next(event);
              split = buffer.indexOf('\n\n');
            }
          }
          const tail = parseFrame(buffer);
          if (tail) subscriber.next(tail);
          subscriber.complete();
        } catch (error) {
          if (controller.signal.aborted) {
            subscriber.complete();
            return;
          }
          subscriber.next({ kind: 'error', message: String(error) });
          subscriber.complete();
        }
      })();

      return () => controller.abort();
    });
  }
}

function parseFrame(frame: string): ChatEvent | null {
  const trimmed = frame.trim();
  if (!trimmed) return null;

  let name = 'message';
  const dataLines: string[] = [];
  for (const line of trimmed.split('\n')) {
    if (line.startsWith('event:')) name = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
  }
  const raw = dataLines.join('\n');
  if (!raw) return null;

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(raw) as Record<string, unknown>;
  } catch {
    return name === 'token' ? { kind: 'token', text: raw } : null;
  }

  switch (name) {
    case 'verified':
      return { kind: 'verified', curated: (payload['curated'] ?? payload) as CuratedHit };
    case 'citations':
      return {
        kind: 'citations',
        citations: (payload['citations'] ?? payload) as Citation[],
      };
    case 'token':
      return { kind: 'token', text: String(payload['t'] ?? payload['text'] ?? '') };
    case 'done':
      return {
        kind: 'done',
        queryId: Number(payload['query_id'] ?? 0),
        latencyMs: Number(payload['latency_ms'] ?? 0),
      };
    case 'error':
      return { kind: 'error', message: String(payload['message'] ?? payload['detail'] ?? raw) };
    default:
      return null;
  }
}
