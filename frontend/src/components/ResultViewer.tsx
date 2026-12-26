import { Download, FileText, Video } from "lucide-react";

interface Props {
  slug: string;
  videoUrl: string;
  viSrtUrl: string | null;
  sourceSrtUrl: string | null;
  sizeMb?: number | null;
}

export function ResultViewer({
  slug,
  videoUrl,
  viSrtUrl,
  sourceSrtUrl,
  sizeMb,
}: Props) {
  return (
    <div className="rounded-2xl border border-emerald-500/30 bg-slate-900/80 p-5 shadow-xl">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Video className="h-5 w-5 text-emerald-400" />
          <h2 className="text-base font-semibold text-white">
            Video Thành phẩm — <span className="text-emerald-300">{slug}</span>
          </h2>
          {sizeMb != null && (
            <span className="rounded-full bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
              {sizeMb} MB
            </span>
          )}
        </div>

        <div className="flex flex-wrap gap-2">
          <a
            href={`${videoUrl}?download=true`}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500"
          >
            <Download className="h-3.5 w-3.5" /> Tải video_vidub.mp4
          </a>
          {viSrtUrl && (
            <a
              href={viSrtUrl}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700"
            >
              <FileText className="h-3.5 w-3.5 text-indigo-400" /> Tải vi.srt
            </a>
          )}
          {sourceSrtUrl && (
            <a
              href={sourceSrtUrl}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-300 transition hover:bg-slate-700"
            >
              <FileText className="h-3.5 w-3.5 text-slate-400" /> source.srt
            </a>
          )}
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-slate-800 bg-black">
        <video
          key={videoUrl}
          controls
          className="aspect-video w-full"
          src={videoUrl}
        >
          {viSrtUrl && (
            <track
              label="Tiếng Việt"
              kind="subtitles"
              srcLang="vi"
              src={`${viSrtUrl}?format=vtt`}
              default
            />
          )}
        </video>
      </div>
    </div>
  );
}
