export type SectionId =
  | "overview"
  | "discover"
  | "queue"
  | "uploaded"
  | "vault"
  | "schedule"
  | "vod";

export interface QueueItem {
  clip_id: string;
  filename: string;
  edited_filename?: string;
  description?: string;
  hashtags?: string[];
  channel?: string;
  scheduled_at?: string;
  posted_at?: string;
  status: string;
  source_url?: string;
}

export interface DownloadedClip {
  filename: string;
  size_bytes: number;
  url: string;
}

export interface DownloadJob {
  id: string;
  url: string;
  status: string;
  vertical?: boolean;
  filename?: string;
  error?: string;
}

export interface ScheduleConfig {
  sources?: string[];
  clips_per_run?: number;
  post_windows?: Record<string, string[]> | string[];
}

export interface PipelineStatus {
  running: boolean;
  config: ScheduleConfig;
  queue: QueueItem[];
  uploaded: QueueItem[];
  history: unknown[];
}

export interface SearchResult {
  id: string;
  url: string;
  title: string;
  channel: string;
  duration_string: string;
  view_count: number;
  thumbnail: string;
}

export interface VodMoment {
  start: number;
  end: number;
  start_label?: string;
  end_label?: string;
  label?: string;
  score: number;
  source?: string;
  hook?: string;
  signals?: string[];
}

export interface VodAnalysis {
  id?: string;
  url: string;
  title: string;
  channel: string;
  duration: number;
  duration_string: string;
  thumbnail?: string;
  has_heatmap: boolean;
  analysis_mode?: string;
  moments: VodMoment[];
}

export interface TikTokStatus {
  connected: boolean;
  browser_logged_in: boolean;
}
