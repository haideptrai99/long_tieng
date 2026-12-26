import { Check, FolderOpen, PlayCircle, RefreshCw } from "lucide-react";
import type { ProjectItem } from "../api";

interface Props {
  projects: ProjectItem[];
  selectedSlug: string | null;
  onSelect: (project: ProjectItem) => void;
  onRefresh: () => void;
}

export function ProjectHistory({
  projects,
  selectedSlug,
  onSelect,
  onRefresh,
}: Props) {
  return (
    <div className="rounded-2xl border border-slate-800/80 bg-slate-900/70 p-4 shadow-xl backdrop-blur">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <FolderOpen className="h-4 w-4 text-indigo-400" />
          <h2 className="text-sm font-semibold text-white">
            Lịch sử Workspace ({projects.length})
          </h2>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          title="Làm mới danh sách"
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
        >
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
      </div>

      {projects.length === 0 ? (
        <p className="py-6 text-center text-xs text-slate-500">
          Chưa có dự án nào trong thư mục workspace/.
        </p>
      ) : (
        <div className="space-y-2">
          {projects.map((p) => {
            const isSelected = p.slug === selectedSlug;
            const stageFlags = [
              p.checkpoints.stage1,
              p.checkpoints.stage2,
              p.checkpoints.stage3,
              p.checkpoints.stage4,
              p.checkpoints.stage5,
              p.checkpoints.stage6,
            ];
            return (
              <button
                key={p.slug}
                type="button"
                onClick={() => onSelect(p)}
                className={`w-full rounded-xl border p-3 text-left transition ${
                  isSelected
                    ? "border-indigo-500/60 bg-indigo-500/10"
                    : "border-slate-800 bg-slate-950/50 hover:border-slate-700 hover:bg-slate-900"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <p className="truncate text-xs font-semibold text-slate-100">
                    {p.slug}
                  </p>
                  {p.video_url && (
                    <PlayCircle className="h-4 w-4 shrink-0 text-emerald-400" />
                  )}
                </div>

                <div className="mt-2 flex items-center gap-1">
                  {stageFlags.map((ok, i) => (
                    <span
                      key={i}
                      title={`Stage ${i + 1}`}
                      className={`inline-flex h-5 items-center gap-0.5 rounded px-1.5 text-[10px] font-medium ${
                        ok
                          ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30"
                          : "bg-slate-800/80 text-slate-500"
                      }`}
                    >
                      S{i + 1}
                      {ok && <Check className="h-2.5 w-2.5" />}
                    </span>
                  ))}
                </div>

                <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-500">
                  <span>{p.output_size_mb ? `${p.output_size_mb} MB` : "Chưa xuất MP4"}</span>
                  <span>{new Date(p.updated_at).toLocaleString("vi-VN")}</span>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
