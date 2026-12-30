import { useCallback, useEffect, useState } from "react";
import { Cpu, Film, Mic, TerminalSquare } from "lucide-react";
import type {
  AppConfigResponse,
  CreateJobPayload,
  DemoVideoItem,
  JobRecord,
  LogEntry,
  ProjectItem,
} from "./api";
import { api } from "./api";
import { PipelineMonitor } from "./components/PipelineMonitor";
import { ProjectHistory } from "./components/ProjectHistory";
import { ResultViewer } from "./components/ResultViewer";
import { UploadConfigCard } from "./components/UploadConfigCard";

export default function App() {
  const [config, setConfig] = useState<AppConfigResponse | null>(null);
  const [demoVideos, setDemoVideos] = useState<DemoVideoItem[]>([]);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [selectedProject, setSelectedProject] = useState<ProjectItem | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const refreshProjects = useCallback(async () => {
    try {
      const list = await api.getProjects();
      setProjects(list);
      setSelectedProject((prev) => {
        if (prev) {
          return list.find((p) => p.slug === prev.slug) ?? prev;
        }
        return list.find((p) => p.video_url) ?? null;
      });
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        const [cfg, demos, jobs] = await Promise.all([
          api.getConfig(),
          api.getDemoVideos(),
          api.getJobs(),
        ]);
        setConfig(cfg);
        setDemoVideos(demos);
        if (jobs.length > 0) {
          const latest = await api.getJob(jobs[0].id);
          setActiveJob(latest);
          setLogs(latest.logs ?? []);
        }
      } catch {
        // ignore
      }
      await refreshProjects();
    })();
  }, [refreshProjects]);

  // Subscribe to SSE whenever activeJob is queued or running
  useEffect(() => {
    if (!activeJob) return;
    if (activeJob.status !== "queued" && activeJob.status !== "running") return;

    const es = new EventSource(`/api/jobs/${activeJob.id}/events`);
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.type === "snapshot" && data.job) {
          setActiveJob(data.job);
          setLogs(data.job.logs ?? []);
        } else if (data.type === "status" && data.job) {
          setActiveJob(data.job);
          if (data.job.status === "completed") {
            void refreshProjects().then(() => {
              setSelectedProject({
                slug: data.job.slug,
                source_video: data.job.video_path,
                checkpoints: {
                  stage1: true,
                  stage2: true,
                  stage3: true,
                  stage4: true,
                  stage5: true,
                  stage6: true,
                },
                output_size_mb: null,
                video_url: data.job.output_video_url,
                vi_srt_url: data.job.output_srt_url,
                source_srt_url: `/api/projects/${data.job.slug}/subtitle/en`,
                updated_at: new Date().toISOString(),
              });
            });
          }
        } else if (data.type === "log" && data.entry) {
          setLogs((prev) => [...prev.slice(-500), data.entry]);
        }
      } catch {
        // ignore parse errors
      }
    };
    es.onerror = () => {
      es.close();
    };
    return () => es.close();
  }, [activeJob?.id, activeJob?.status, refreshProjects]);

  async function handleStartJob(payload: CreateJobPayload) {
    setIsSubmitting(true);
    try {
      const job = await api.createJob(payload);
      setActiveJob(job);
      setLogs(job.logs ?? []);
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleCancel(jobId: string) {
    try {
      await api.cancelJob(jobId);
    } catch {
      // ignore
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-b from-slate-950 via-slate-950 to-slate-900">
      {/* Header */}
      <header className="sticky top-0 z-20 border-b border-slate-800/80 bg-slate-950/85 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 shadow-lg shadow-indigo-600/30">
              <Film className="h-5 w-5 text-white" />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-white">
                Auto-ViDub Web Studio
              </h1>
              <p className="text-xs text-slate-400">
                1-Click Tự động Lồng tiếng Việt · Demucs GPU · TinyASR / WhisperX · agy.EXE · ZeroTTS
              </p>
            </div>
          </div>

          {config && (
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-900 px-2.5 py-1 text-slate-300 ring-1 ring-slate-800">
                <Cpu className="h-3.5 w-3.5 text-emerald-400" />
                {config.environment.gpu}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-900 px-2.5 py-1 text-slate-300 ring-1 ring-slate-800">
                <TerminalSquare className="h-3.5 w-3.5 text-indigo-400" />
                agy.EXE: {config.environment.agy ? "Sẵn sàng" : "Thiếu"}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-900 px-2.5 py-1 text-slate-300 ring-1 ring-slate-800">
                <Mic className="h-3.5 w-3.5 text-sky-400" />
                ZeroTTS Offline
              </span>
            </div>
          )}
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto grid max-w-7xl grid-cols-1 gap-6 px-4 py-6 sm:px-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-8">
          {config ? (
            <UploadConfigCard
              config={config}
              demoVideos={demoVideos}
              onUploaded={(item) =>
                setDemoVideos((prev) => [
                  item,
                  ...prev.filter((v) => v.path !== item.path),
                ])
              }
              onStartJob={handleStartJob}
              isSubmitting={isSubmitting}
            />
          ) : (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-6 text-sm text-slate-400">
              Đang tải cấu hình từ server...
            </div>
          )}

          <PipelineMonitor job={activeJob} logs={logs} onCancel={handleCancel} />

          {selectedProject?.video_url && (
            <ResultViewer
              slug={selectedProject.slug}
              videoUrl={selectedProject.video_url}
              viSrtUrl={selectedProject.vi_srt_url}
              sourceSrtUrl={selectedProject.source_srt_url}
              sizeMb={selectedProject.output_size_mb}
            />
          )}
        </div>

        <aside className="space-y-4 lg:col-span-4">
          <ProjectHistory
            projects={projects}
            selectedSlug={selectedProject?.slug ?? null}
            onSelect={(p) => setSelectedProject(p)}
            onRefresh={() => void refreshProjects()}
          />
        </aside>
      </main>
    </div>
  );
}
