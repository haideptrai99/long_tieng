use std::env;
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::PathBuf;
use std::process;
use std::time::Instant;

struct Args {
    model: PathBuf,
    vad: PathBuf,
    lang: String,
    threads: usize,
    beam: usize,
    pcm: PathBuf,
    out: PathBuf,
    context: Option<String>,
}

fn print_usage() {
    eprintln!(
        "Usage: tinyasr_cli --model <model.tzf> --vad <silero_vad.onnx> --lang <code> \
         --pcm <input_16khz_mono_f32.raw> --out <words.json> \
         [--threads <N>] [--beam <1..8>] [--context <text>]"
    );
}

fn parse_args() -> Result<Args, String> {
    let mut model: Option<PathBuf> = None;
    let mut vad: Option<PathBuf> = None;
    let mut lang: Option<String> = None;
    let mut threads: usize = 1;
    let mut beam: usize = tinyasr::DEFAULT_BEAM;
    let mut pcm: Option<PathBuf> = None;
    let mut out: Option<PathBuf> = None;
    let mut context: Option<String> = None;

    let mut it = env::args().skip(1);
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--help" | "-h" => {
                print_usage();
                process::exit(0);
            }
            "--version" | "-V" => {
                println!("tinyasr_cli 0.1.0 (tinyasr api v{})", tinyasr::version());
                process::exit(0);
            }
            "--model" => model = Some(PathBuf::from(it.next().ok_or("Missing value for --model")?)),
            "--vad" => vad = Some(PathBuf::from(it.next().ok_or("Missing value for --vad")?)),
            "--lang" => lang = Some(it.next().ok_or("Missing value for --lang")?),
            "--threads" => {
                let v = it.next().ok_or("Missing value for --threads")?;
                threads = v.parse::<usize>().map_err(|_| format!("Invalid --threads: {v}"))?.max(1);
            }
            "--beam" => {
                let v = it.next().ok_or("Missing value for --beam")?;
                let parsed = v.parse::<usize>().map_err(|_| format!("Invalid --beam: {v}"))?;
                beam = if parsed == 0 { 1 } else { parsed };
            }
            "--pcm" => pcm = Some(PathBuf::from(it.next().ok_or("Missing value for --pcm")?)),
            "--out" => out = Some(PathBuf::from(it.next().ok_or("Missing value for --out")?)),
            "--context" => {
                let v = it.next().ok_or("Missing value for --context")?;
                if !v.trim().is_empty() {
                    context = Some(v);
                }
            }
            other => return Err(format!("Unknown argument: {other}")),
        }
    }

    Ok(Args {
        model: model.ok_or("Missing required --model")?,
        vad: vad.ok_or("Missing required --vad")?,
        lang: lang.ok_or("Missing required --lang")?,
        threads,
        beam,
        pcm: pcm.ok_or("Missing required --pcm")?,
        out: out.ok_or("Missing required --out")?,
        context,
    })
}

fn write_json_escaped(w: &mut impl Write, s: &str) -> std::io::Result<()> {
    w.write_all(b"\"")?;
    for ch in s.chars() {
        match ch {
            '"' => w.write_all(b"\\\"")?,
            '\\' => w.write_all(b"\\\\")?,
            '\n' => w.write_all(b"\\n")?,
            '\r' => w.write_all(b"\\r")?,
            '\t' => w.write_all(b"\\t")?,
            c if (c as u32) < 0x20 => write!(w, "\\u{:04x}", c as u32)?,
            c => write!(w, "{c}")?,
        }
    }
    w.write_all(b"\"")
}

fn run() -> Result<(), String> {
    let args = parse_args()?;
    let t0 = Instant::now();

    let mut models = tinyasr::Models::load_file(&args.model, &args.vad)
        .map_err(|e| format!("Failed to load models: {e}"))?;
    models.set_threads(args.threads);

    let mut tx = tinyasr::Transcription::new(&models, &args.lang, args.beam)
        .map_err(|e| format!("Failed to create transcription for lang '{}': {e}", args.lang))?;

    if let Some(ref ctx) = args.context {
        tx.set_context(&[(ctx.as_str(), 2.0)], 0.0);
    }

    let pcm_file = File::open(&args.pcm)
        .map_err(|e| format!("Failed to open PCM file '{}': {e}", args.pcm.display()))?;
    let total_bytes = pcm_file.metadata().map(|m| m.len()).unwrap_or(0);
    let total_sec = (total_bytes as f64) / (4.0 * tinyasr::SAMPLE_RATE as f64);

    let mut reader = BufReader::with_capacity(256 * 1024, pcm_file);
    const CHUNK_SAMPLES: usize = tinyasr::SAMPLE_RATE as usize; // 1 second = 16,000 f32 samples
    let mut raw_buf = vec![0u8; CHUNK_SAMPLES * 4];
    let mut samples = Vec::with_capacity(CHUNK_SAMPLES);
    let mut all_words: Vec<tinyasr::Word> = Vec::new();

    let mut last_pct: usize = 0;
    let mut bytes_read_total: u64 = 0;

    loop {
        let mut filled = 0usize;
        while filled < raw_buf.len() {
            match reader.read(&mut raw_buf[filled..]) {
                Ok(0) => break,
                Ok(n) => filled += n,
                Err(e) => return Err(format!("Error reading PCM file: {e}")),
            }
        }
        if filled == 0 {
            break;
        }
        bytes_read_total += filled as u64;
        let sample_count = filled / 4;
        samples.clear();
        for chunk in raw_buf[..sample_count * 4].chunks_exact(4) {
            samples.push(f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]));
        }
        tx.push(&samples);

        while let Some(piece) = tx.next() {
            all_words.extend(piece);
        }

        if total_bytes > 0 {
            let pct = ((bytes_read_total * 100) / total_bytes) as usize;
            if pct >= last_pct + 10 {
                last_pct = (pct / 10) * 10;
                eprintln!(
                    "[tinyasr] progress: {}% ({:.1}s / {:.1}s, words={})",
                    last_pct.min(100),
                    tx.position(),
                    total_sec,
                    all_words.len()
                );
            }
        }
    }

    tx.finish();
    while let Some(piece) = tx.next() {
        all_words.extend(piece);
    }

    let out_file = File::create(&args.out)
        .map_err(|e| format!("Failed to create output file '{}': {e}", args.out.display()))?;
    let mut writer = BufWriter::new(out_file);

    writer.write_all(b"{\"language\":").map_err(|e| e.to_string())?;
    write_json_escaped(&mut writer, tx.lang()).map_err(|e| e.to_string())?;
    write!(
        writer,
        ",\"duration_sec\":{:.3},\"word_count\":{},\"words\":[",
        tx.duration(),
        all_words.len()
    )
    .map_err(|e| e.to_string())?;

    for (idx, w) in all_words.iter().enumerate() {
        if idx > 0 {
            writer.write_all(b",").map_err(|e| e.to_string())?;
        }
        writer.write_all(b"{\"word\":").map_err(|e| e.to_string())?;
        write_json_escaped(&mut writer, &w.text).map_err(|e| e.to_string())?;
        write!(
            writer,
            ",\"start\":{:.3},\"end\":{:.3},\"join\":{}}}",
            w.start, w.end, w.join
        )
        .map_err(|e| e.to_string())?;
    }
    writer.write_all(b"]}\n").map_err(|e| e.to_string())?;
    writer.flush().map_err(|e| e.to_string())?;

    let elapsed = t0.elapsed().as_secs_f64();
    let rtf = if total_sec > 0.0 { elapsed / total_sec } else { 0.0 };
    eprintln!(
        "[tinyasr] done: {} words in {:.2}s (audio={:.1}s, RTF={:.3}, threads={}, beam={})",
        all_words.len(),
        elapsed,
        total_sec,
        rtf,
        args.threads,
        args.beam
    );
    Ok(())
}

fn main() {
    if let Err(err) = run() {
        eprintln!("[tinyasr] ERROR: {err}");
        process::exit(1);
    }
}
