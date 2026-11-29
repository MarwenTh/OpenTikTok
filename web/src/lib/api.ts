/** Typed JSON fetch wrapper against the Next.js -> Python backend proxy. */
export async function apiJson<T = Record<string, unknown>>(
  url: string,
  options: RequestInit = {}
): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error((data as { error?: string }).error || `Request failed (${res.status})`);
  }
  return data as T;
}

export function formatViews(num?: number): string {
  if (!num) return "0 views";
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1)}M views`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K views`;
  return `${num} views`;
}

export function formatBytes(bytes?: number): string {
  if (!bytes) return "0 MB";
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatDayHeading(isoDate: string): string {
  if (!isoDate || isoDate === "Unscheduled") return "UNSCHEDULED";
  const d = new Date(`${isoDate}T12:00:00`);
  if (Number.isNaN(d.getTime())) return isoDate;
  return d
    .toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" })
    .toUpperCase();
}

const STREAMER_COLORS = ["#ccff00", "#38bdf8", "#fb7185", "#a78bfa", "#34d399", "#fbbf24"];

export function streamerColor(name?: string): string {
  const s = (name || "streamer").toLowerCase();
  let hash = 0;
  for (let i = 0; i < s.length; i += 1) {
    hash = (hash * 31 + s.charCodeAt(i)) % 997;
  }
  return STREAMER_COLORS[hash % STREAMER_COLORS.length];
}
