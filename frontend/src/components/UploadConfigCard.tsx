import { useRef, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Film,
  Play,
  Plus,
  Sparkles,
  Trash2,
  UploadCloud,
} from "lucide-react";
import type {
  AppConfigResponse,
  CreateJobPayload,
  DemoVideoItem,
} from "../api";
import { api } from "../api";

interface Props {
  config: AppConfigResponse;
  demoVideos: DemoVideoItem[];
  onUploaded: (item: DemoVideoItem) => void;
  onStartJob: (payload: CreateJobPayload) => Promise<void>;
  isSubmitting: boolean;
}

export function UploadConfigCard({
  config,
  demoVideos,
  onUploaded,
  onStartJob,
  isSubmitting,
}: Props) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedPath, setSelectedPath] = useState<string>(
    demoVideos[0]?.path ?? ""
  );
  const [uploading, setUploading] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [separateEngine, setSeparateEngine] = useState(
    config.defaults.separate_engine || "demucs_py"
  );
  const [asrEngine, setAsrEngine] = useState(config.defaults.asr_engine || "tinyasr");
  const [voice, setVoice] = useState(config.defaults.voice);
  const [ttsDevice, setTtsDevice] = useState(config.defaults.tts_device || "auto");
  const [ttsBatchSize, setTtsBatchSize] = useState(config.defaults.tts_batch_size || 8);
  const [skipSeparate, setSkipSeparate] = useState(config.defaults.skip_separate);
  const [embedSub, setEmbedSub] = useState(config.defaults.embed_sub);
  const [force, setForce] = useState(false);
  const [startFromStage, setStartFromStage] = useState(1);

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [domain, setDomain] = useState(config.defaults.domain);
  const [tone, setTone] = useState(config.defaults.tone);
  const [glossaryRows, setGlossaryRows] = useState<Array<{ key: string; val: string }>>([]);

  async function handleFile(file: File) {
    setError(null);
    setUploading(true);
    setUploadPct(0);
    try {
      const uploaded = await api.uploadVideo(file, setUploadPct);
      onUploaded(uploaded);
      setSelectedPath(uploaded.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload thất bại");
    } finally {
      setUploading(false);
    }
  }

  async function handleSubmit() {
    if (!selectedPath) {
      setError("Vui lòng chọn hoặc tải lên một file video trước.");
      return;
    }
    setError(null);
    const glossary: Record<string, string> = {};
    for (const row of glossaryRows) {
      if (row.key.trim() && row.val.trim()) {
        glossary[row.key.trim()] = row.val.trim();
      }
    }
    try {
      await onStartJob({
        video_path: selectedPath,
        separate_engine: separateEngine,
        asr_engine: asrEngine,
        voice,
        tts_device: ttsDevice,
        tts_batch_size: ttsDevice === "cpu" ? 1 : ttsBatchSize,
        skip_separate: skipSeparate,
        embed_sub: embedSub,
        force,
        start_from_stage: startFromStage,
        domain,
        tone,
        glossary,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể khởi chạy job");
    }
  }

  return (
    <div className="rounded-2xl border border-slate-800/80 bg-slate-900/70 p-5 shadow-xl backdrop-blur">
      <div className="mb-4 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="h-5 w-5 text-indigo-400" />
          <h2 className="text-base font-semibold text-white">
            1. Chọn Video & Cấu hình Lồng tiếng
          </h2>
        </div>
        <span className="rounded-full bg-indigo-500/10 px-2.5 py-0.5 text-xs font-medium text-indigo-300 ring-1 ring-indigo-500/30">
          Zero Paid API · Offline ZeroTTS
        </span>
      </div>

      {/* Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          const f = e.dataTransfer.files?.[0];
          if (f) void handleFile(f);
        }}
        onClick={() => fileInputRef.current?.click()}
        className={`group cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition ${
          dragOver
            ? "border-indigo-400 bg-indigo-500/10"
            : "border-slate-700/80 bg-slate-950/50 hover:border-indigo-500/60 hover:bg-slate-900/80"
        }`}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".mp4,.mkv,.mov,.webm,.avi"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void handleFile(f);
          }}
        />
        <UploadCloud className="mx-auto mb-2 h-8 w-8 text-indigo-400 transition group-hover:scale-105" />
        {uploading ? (
          <div className="space-y-2">
            <p className="text-sm font-medium text-indigo-300">
              Đang tải video lên... {uploadPct}%
            </p>
            <div className="mx-auto h-1.5 w-48 overflow-hidden rounded-full bg-slate-800">
              <div
                className="h-full bg-indigo-500 transition-all"
                style={{ width: `${uploadPct}%` }}
              />
            </div>
          </div>
        ) : (
          <>
            <p className="text-sm font-medium text-slate-200">
              Kéo thả video vào đây hoặc{" "}
              <span className="text-indigo-400 underline">chọn file từ máy</span>
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Hỗ trợ MP4, MKV, MOV, WEBM · Tự động lưu checkpoint từng stage
            </p>
          </>
        )}
      </div>

      {/* Existing videos picker */}
      {demoVideos.length > 0 && (
        <div className="mt-4">
          <label className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-slate-400">
            <Film className="h-3.5 w-3.5" /> Hoặc chọn nhanh video có sẵn trong workspace / video_demo
          </label>
          <select
            value={selectedPath}
            onChange={(e) => setSelectedPath(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">-- Chọn file video --</option>
            {demoVideos.map((v) => (
              <option key={v.path} value={v.path}>
                [{v.source}] {v.name} ({v.size_mb} MB)
              </option>
            ))}
          </select>
        </div>
      )}

      {/* Voice & Stage options */}
      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label className="mb-1 block text-xs font-medium text-slate-400">
            Engine Tách giọng & Nhạc nền (Stage 1)
          </label>
          <select
            value={separateEngine}
            disabled={skipSeparate}
            onChange={(e) => setSeparateEngine(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
          >
            <option value="demucs_py">
              Demucs PyTorch (Mặc định · GPU CUDA nhanh gấp ~3.6× trên GTX 1050 Ti)
            </option>
            <option value="demucs_rs">
              Demucs-RS (Rust · Burn Vulkan GPU, 0 phụ thuộc PyTorch, tự fallback)
              {!config.environment.demucs_rs_ready ? " [Tự tải lần đầu]" : ""}
            </option>
          </select>
        </div>

        <div className="sm:col-span-2">
          <label className="mb-1 block text-xs font-medium text-slate-400">
            Engine Nhận diện giọng nói (Stage 2 ASR)
          </label>
          <select
            value={asrEngine}
            onChange={(e) => setAsrEngine(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            <option value="tinyasr">
              TinyASR (Mặc định · Siêu nhanh CPU SIMD, 0 VRAM)
              {!config.environment.tinyasr_ready ? " [Chưa build CLI]" : ""}
            </option>
            <option value="whisperx">
              WhisperX {config.environment.whisper_model} (GPU CUDA · Chính xác cao cho thuật ngữ chuyên ngành)
            </option>
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-400">
            Giọng đọc ZeroTTS (48kHz Offline)
          </label>
          <select
            value={voice}
            onChange={(e) => setVoice(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            {config.voices.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label} ({v.gender}) — {v.id}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-400">
            Chạy từ Stage (Resumable)
          </label>
          <select
            value={startFromStage}
            onChange={(e) => setStartFromStage(Number(e.target.value))}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            <option value={1}>Stage 1 — Chạy đầy đủ từ đầu (tự skip checkpoint)</option>
            <option value={2}>Stage 2 — Bắt đầu từ Nhận diện giọng nói (ASR)</option>
            <option value={3}>Stage 3 — Dịch lại bằng agy.EXE</option>
            <option value={4}>Stage 4 — Đổi giọng đọc ZeroTTS</option>
            <option value={5}>Stage 5 — Khớp nhịp Sync Engine</option>
            <option value={6}>Stage 6 — Chỉ hòa âm & xuất MP4</option>
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-400">
            Thiết bị ZeroTTS (Stage 4)
          </label>
          <select
            value={ttsDevice}
            onChange={(e) => setTtsDevice(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            <option value="auto">Auto (Ưu tiên GPU, tự fallback CPU)</option>
            <option value="cuda">GPU (PyTorch CUDA)</option>
            <option value="cpu">CPU (ONNX Runtime)</option>
          </select>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-400">
            Batch size ZeroTTS (GPU Many texts at once)
          </label>
          <select
            value={ttsBatchSize}
            disabled={ttsDevice === "cpu"}
            onChange={(e) => setTtsBatchSize(Number(e.target.value))}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
          >
            <option value={1}>1 (Từng câu, tốn ít VRAM nhất)</option>
            <option value={2}>2 (An toàn VRAM thấp)</option>
            <option value={4}>4 (Nhanh & nhẹ VRAM)</option>
            <option value={8}>8 (Khuyến nghị GTX 1050 Ti 4GB)</option>
            <option value={16}>16 (~2.8 GB VRAM, tự hạ nếu OOM)</option>
          </select>
        </div>
      </div>

      {/* Toggles */}
      <div className="mt-4 flex flex-wrap gap-4 text-xs text-slate-300">
        <label className="flex cursor-pointer items-center gap-2">
          <input
            type="checkbox"
            checked={!skipSeparate}
            onChange={(e) => setSkipSeparate(!e.target.checked)}
            className="h-4 w-4 rounded border-slate-600 bg-slate-950 text-indigo-500 focus:ring-indigo-500"
          />
          Tách giọng & giữ nhạc nền (Demucs GPU)
        </label>

        <label className="flex cursor-pointer items-center gap-2">
          <input
            type="checkbox"
            checked={embedSub}
            onChange={(e) => setEmbedSub(e.target.checked)}
            className="h-4 w-4 rounded border-slate-600 bg-slate-950 text-indigo-500 focus:ring-indigo-500"
          />
          Nhúng soft-sub Tiếng Việt (vi.srt)
        </label>

        <label className="flex cursor-pointer items-center gap-2">
          <input
            type="checkbox"
            checked={force}
            onChange={(e) => setForce(e.target.checked)}
            className="h-4 w-4 rounded border-slate-600 bg-slate-950 text-amber-500 focus:ring-amber-500"
          />
          Ghi đè toàn bộ checkpoint (--force)
        </label>
      </div>

      {/* Collapsible Translation Context */}
      <div className="mt-4 border-t border-slate-800 pt-3">
        <button
          type="button"
          onClick={() => setShowAdvanced((s) => !s)}
          className="flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-slate-200"
        >
          {showAdvanced ? (
            <ChevronUp className="h-4 w-4" />
          ) : (
            <ChevronDown className="h-4 w-4" />
          )}
          Tùy chỉnh ngữ cảnh dịch thuật (Domain, Tone, Glossary cho agy.EXE)
        </button>

        {showAdvanced && (
          <div className="mt-3 space-y-3 rounded-xl bg-slate-950/70 p-3.5 ring-1 ring-slate-800">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs text-slate-400">Chủ đề (Domain)</label>
                <input
                  value={domain}
                  onChange={(e) => setDomain(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs text-slate-400">Giọng văn (Tone)</label>
                <input
                  value={tone}
                  onChange={(e) => setTone(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
                />
              </div>
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-xs text-slate-400">Từ điển thuật ngữ (Glossary)</span>
                <button
                  type="button"
                  onClick={() => setGlossaryRows((r) => [...r, { key: "", val: "" }])}
                  className="inline-flex items-center gap-1 rounded-md bg-slate-800 px-2 py-0.5 text-xs text-indigo-300 hover:bg-slate-700"
                >
                  <Plus className="h-3 w-3" /> Thêm từ
                </button>
              </div>
              {glossaryRows.map((row, idx) => (
                <div key={idx} className="mb-1.5 flex items-center gap-2">
                  <input
                    placeholder="Thuật ngữ gốc (vd: repo)"
                    value={row.key}
                    onChange={(e) =>
                      setGlossaryRows((rows) =>
                        rows.map((r, i) => (i === idx ? { ...r, key: e.target.value } : r))
                      )
                    }
                    className="w-1/2 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-100"
                  />
                  <input
                    placeholder="Cách dịch / đọc"
                    value={row.val}
                    onChange={(e) =>
                      setGlossaryRows((rows) =>
                        rows.map((r, i) => (i === idx ? { ...r, val: e.target.value } : r))
                      )
                    }
                    className="w-1/2 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-100"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      setGlossaryRows((rows) => rows.filter((_, i) => i !== idx))
                    }
                    className="text-slate-500 hover:text-rose-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      <button
        type="button"
        disabled={isSubmitting || uploading || !selectedPath}
        onClick={() => void handleSubmit()}
        className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white shadow-lg shadow-indigo-600/25 transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
      >
        <Play className="h-4 w-4 fill-current" />
        {isSubmitting ? "Đang gửi vào hàng đợi..." : "Bắt đầu Lồng tiếng Auto (Stage 1 → 6)"}
      </button>
    </div>
  );
}
