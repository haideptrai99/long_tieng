import { useEffect, useRef } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Circle,
  Loader2,
  SkipForward,
  Square,
  Terminal,
  XCircle,
} from "lucide-react";
import type { JobRecord, LogEntry, StageProgress } from "../api";

interface Props {
  job: JobRecord | null;
  logs: LogEntry[];
  onCancel: (jobId: string) => void;
}

function StageIcon({ status }: { status: StageProgress["status"] }) {
  switch (status) {
    case "done":
      return <CheckCircle2 className="h-5 w-5 text-emerald-400" />;
    case "running":
      return <Loader2 className="h-5 w-5 animate-spin text-indigo-400" />;
    case "skipped":
      return <SkipForward className="h-5 w-5 text-sky-400" />;
    case "error":
      return <AlertCircle className="h-5 w-5 text-rose-400" />;
    case "cancelled":
      return <XCircle className="h-5 w-5 text-amber-400" />;
    default:
      return <Circle className="h-5 w-5 text-slate-600" />;
  }
}

function statusBadge(status: JobRecord["status"]) {
  const styles: Record<JobRecord["status"], string> = {
    queued: "bg-slate-700/60 text-slate-200",
    running: "bg-indigo-500/20 text-indigo-300 ring-1 ring-indigo-500/40",
    completed: "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40",
    failed: "bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40",
    cancelled: "bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40",
  };
  const labels: Record<JobRecord["status"], string> = {
    queued: "Đang chờ hàng đợi",
    running: "Đang xử lý...",
    completed: "Hoàn thành",
    failed: "Gặp lỗi",
    cancelled: "Đã hủy",
  };
  return (
    <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${styles[status]}`}>
      {labels[status]}
    </span>
  );
}

export function PipelineMonitor({ job, logs, onCancel }: Props) {
  const logEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs.length]);

  if (!job) {
    return (
      <div className="rounded-2xl border border-slate-800/80 bg-slate-900/50 p-6 text-center text-sm text-slate-400">
        Chưa có tiến trình nào đang chạy. Hãy chọn video và nhấn{" "}
        <span className="font-medium text-indigo-300">Bắt đầu Lồng tiếng Auto</span>, hoặc chọn một
        dự án cũ ở cột bên phải để xem lại kết quả.
      </div>
    );
  }

  const isActive = job.status === "running" || job.status === "queued";

  return (
    <div className="rounded-2xl border border-slate-800/80 bg-slate-900/70 p-5 shadow-xl backdrop-blur">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold text-white">2. Tiến trình Pipeline</h2>
            {statusBadge(job.status)}
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            Video: <span className="text-slate-200">{job.video_name}</span> · Giọng:{" "}
            <span className="text-indigo-300">{job.voice}</span> · Job ID:{" "}
            <span className="font-mono text-slate-300">{job.id}</span>
          </p>
        </div>

        {isActive && (
          <button
            type="button"
            onClick={() => onCancel(job.id)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-1.5 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/25"
          >
            <Square className="h-3.5 w-3.5 fill-current" /> Hủy tiến trình
          </button>
        )}
      </div>

      {/* 6-Stage Stepper */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {job.stages.map((st) => (
          <div
            key={st.stage}
            className={`flex items-start gap-3 rounded-xl border p-3 transition ${
              st.status === "running"
                ? "border-indigo-500/60 bg-indigo-500/10"
                : st.status === "done"
                ? "border-emerald-500/30 bg-emerald-500/5"
                : st.status === "error"
                ? "border-rose-500/40 bg-rose-500/10"
                : "border-slate-800 bg-slate-950/50"
            }`}
          >
            <div className="mt-0.5 shrink-0">
              <StageIcon status={st.status} />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-200">
                  Stage {st.stage}
                </span>
                {st.duration_sec !== null && (
                  <span className="font-mono text-[11px] text-slate-400">
                    {st.duration_sec}s
                  </span>
                )}
              </div>
              <p className="truncate text-xs text-slate-400">{st.name}</p>
              {st.detail && (
                <p className="mt-0.5 truncate text-[11px] text-indigo-300">{st.detail}</p>
              )}
            </div>
          </div>
        ))}
      </div>

      {job.error && (
        <div className="mt-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
          <span className="font-semibold">Lỗi: </span>
          {job.error}
        </div>
      )}

      {/* Live SSE Terminal Logs */}
      <div className="mt-4 overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
        <div className="flex items-center justify-between border-b border-slate-800 bg-slate-900/80 px-3 py-1.5 text-xs text-slate-400">
          <span className="flex items-center gap-1.5 font-medium">
            <Terminal className="h-3.5 w-3.5 text-indigo-400" /> Live Logs (SSE)
          </span>
          <span className="font-mono text-[11px]">{logs.length} dòng</span>
        </div>
        <div className="max-h-64 overflow-y-auto p-3 font-mono text-[11px] leading-relaxed">
          {logs.length === 0 ? (
            <p className="text-slate-500">Đang chờ log từ server...</p>
          ) : (
            logs.map((entry, idx) => (
              <div key={idx} className="flex gap-2 py-0.5">
                <span className="shrink-0 text-slate-500">[{entry.ts}]</span>
                <span className="break-all text-slate-200">{entry.line}</span>
              </div>
            ))
          )}
          <div ref={logEndRef} />
        </div>
      </div>
    </div>
  );
}
