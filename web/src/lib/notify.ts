"use client";

import { sileo } from "sileo";

export type NotifyKind = "success" | "info" | "error";

let audioCtx: AudioContext | null = null;

function playChime(kind: NotifyKind) {
  if (typeof window === "undefined") return;
  try {
    const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    if (!audioCtx) audioCtx = new Ctx();
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    const now = audioCtx.currentTime;
    const notes =
      kind === "success"
        ? [587.33, 880] // D5 -> A5 bright studio chime
        : kind === "error"
          ? [330, 246.94] // E4 -> B3 gentle alert
          : [523.25]; // C5 soft ping

    notes.forEach((freq, idx) => {
      if (!audioCtx) return;
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + idx * 0.09);
      gain.gain.setValueAtTime(0.001, now + idx * 0.09);
      gain.gain.exponentialRampToValueAtTime(0.08, now + idx * 0.09 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.09 + 0.22);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now + idx * 0.09);
      osc.stop(now + idx * 0.09 + 0.24);
    });
  } catch {
    // Ignore autoplay/audio errors silently.
  }
}

/** Fire a sileo toast notification paired with a subtle studio sound chime. */
export function notifyToast(kind: NotifyKind, title: string, description?: string) {
  playChime(kind);
  const opts = description ? { title, description } : { title };
  if (kind === "success") {
    sileo.success(opts);
  } else if (kind === "error") {
    sileo.error(opts);
  } else {
    sileo.info(opts);
  }
}
