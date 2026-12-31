export interface VoiceOption {
  id: string;
  label: string;
  gender: string;
}

export interface AppConfigResponse {
  voices: VoiceOption[];
  defaults: {
    separate_engine: string;
    asr_engine: string;
    voice: string;
    tts_device: string;
    tts_batch_size: number;
    skip_separate: boolean;
    embed_sub: boolean;
    domain: string;
    tone: string;
    glossary: Record<string, string>;
    agy_concurrency: number;
  };
  environment: {
    gpu: string;
    ffmpeg: boolean;
    agy: boolean;
    separate_engine: string;
    demucs_rs_ready: boolean;
    asr_engine: string;
    tinyasr_ready: boolean;
    whisper_model: string;
    tts_engine: string;
  };
}

export interface DemoVideoItem {
  name: string;
  path: string;
  slug: string;
  size_mb: number;
  source: string;
}

export interface ProjectCheckpoints {
  stage1: boolean;
  stage2: boolean;
  stage3: boolean;
  stage4: boolean;
  stage5: boolean;
  stage6: boolean;
}

export interface ProjectItem {
  slug: string;
  source_video: string;
  checkpoints: ProjectCheckpoints;
  output_size_mb: number | null;
  video_url: string | null;
  vi_srt_url: string | null;
  source_srt_url: string | null;
  updated_at: string;
}

export interface StageProgress {
  stage: number;
  name: string;
  status: "pending" | "running" | "done" | "skipped" | "error" | "cancelled";
  duration_sec: number | null;
  detail: string;
}

export interface LogEntry {
  ts: string;
  line: string;
}

export interface JobRecord {
  id: string;
  slug: string;
  video_name: string;
  video_path: string;
  separate_engine?: string;
  asr_engine?: string;
  voice: string;
  tts_device?: string;
  tts_batch_size?: number;
  skip_separate: boolean;
  embed_sub: boolean;
  start_from_stage: number;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  current_stage: number;
  stages: StageProgress[];
  logs?: LogEntry[];
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  output_video_url: string | null;
  output_srt_url: string | null;
}

export interface CreateJobPayload {
  video_path: string;
  separate_engine?: string;
  asr_engine?: string;
  voice: string;
  tts_device?: string;
  tts_batch_size?: number;
  skip_separate: boolean;
  embed_sub: boolean;
  force: boolean;
  start_from_stage: number;
  domain: string;
  tone: string;
  glossary: Record<string, string>;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      msg = data.detail || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getConfig: () => fetchJson<AppConfigResponse>("/api/config"),
  getDemoVideos: () => fetchJson<DemoVideoItem[]>("/api/demo-videos"),
  getProjects: () => fetchJson<ProjectItem[]>("/api/projects"),
  getJobs: () => fetchJson<JobRecord[]>("/api/jobs"),
  getJob: (jobId: string) => fetchJson<JobRecord>(`/api/jobs/${jobId}`),
  createJob: (payload: CreateJobPayload) =>
    fetchJson<JobRecord>("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  cancelJob: (jobId: string) =>
    fetchJson<{ cancelled: boolean }>(`/api/jobs/${jobId}/cancel`, {
      method: "POST",
    }),
  uploadVideo: (file: File, onProgress?: (pct: number) => void): Promise<DemoVideoItem> =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/upload");
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && onProgress) {
          onProgress(Math.round((ev.loaded / ev.total) * 100));
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(JSON.parse(xhr.responseText));
        } else {
          try {
            const err = JSON.parse(xhr.responseText);
            reject(new Error(err.detail || `Upload failed (${xhr.status})`));
          } catch {
            reject(new Error(`Upload failed (${xhr.status})`));
          }
        }
      };
      xhr.onerror = () => reject(new Error("Lỗi kết nối khi tải video lên."));
      const fd = new FormData();
      fd.append("file", file);
      xhr.send(fd);
    }),
};
