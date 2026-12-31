#!/usr/bin/env python3
"""Build one video from videos/specs/<name>.json: local TTS -> mix -> 9:16 MP4.
Usage: build.py <spec.json> --engine <explainer-video checkout> --voices <dir> --out <dir>
"""
import argparse, json, pathlib, re, shutil, subprocess, sys, unicodedata
import numpy as np, soundfile as sf
from piper import PiperVoice, SynthesisConfig

ap = argparse.ArgumentParser()
ap.add_argument("spec"); ap.add_argument("--engine", required=True)
ap.add_argument("--voices", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--assets", help="folder with the images named in the spec")
a = ap.parse_args()
spec = json.loads(pathlib.Path(a.spec).read_text(encoding="utf-8"))
out = pathlib.Path(a.out).resolve() / spec["id"]; out.mkdir(parents=True, exist_ok=True)
engine = pathlib.Path(a.engine).resolve()

if spec["voice"].startswith("kokoro:"):  # English voices, e.g. "kokoro:am_michael"
    from kokoro_onnx import Kokoro
    kdir = pathlib.Path(a.voices).resolve() / "kokoro"
    kokoro = Kokoro(str(kdir / "kokoro-v1.0.onnx"), str(kdir / "voices-v1.0.bin"))
    def say(text):
        wav, rate = kokoro.create(text, voice=spec["voice"].split(":")[1], speed=spec.get("speed", 1.0), lang="en-us")
        return wav.astype("float32"), rate
else:
    vdir = next(pathlib.Path(a.voices).resolve().glob(f"{spec['voice']}/vits-piper-*"))
    tts = PiperVoice.load(str(next(vdir.glob("*.onnx"))))
    # Older voices (e.g. kerstin) know the composed "ç" only; newer piper emits "c" + combining cedilla.
    if "\u00e7" in tts.config.phoneme_id_map and "\u0327" not in tts.config.phoneme_id_map:
        raw = tts.phonemize
        tts.phonemize = lambda text: [list(unicodedata.normalize("NFC", "".join(p))) for p in raw(text)]
    def say(text):
        parts = list(tts.synthesize(text, SynthesisConfig(length_scale=1 / spec.get("speed", 1.0))))
        return np.concatenate([c.audio_float_array for c in parts]).astype("float32"), parts[0].sample_rate

t, audio, caps, rate = 0.25, [], [], None
for s in spec["scenes"]:
    wav, rate = say(s["say"]); dur = len(wav) / rate
    s["start"] = 0 if not audio else s_end
    s_end = round(t + dur + 0.35, 3); s["end"] = s_end
    # caption chunks: split at punctuation, then by word count; time them by character share
    shown = s.get("caption", s["say"])
    words, chunks, buf = shown.split(), [], []
    for w in words:
        buf.append(w)
        if len(buf) >= 7 or (len(buf) >= 3 and re.search(r"[.!?:,]$", w)):
            chunks.append(" ".join(buf)); buf = []
    if buf: chunks.append(" ".join(buf))
    total, at = sum(map(len, chunks)), t
    for ch in chunks:
        d = dur * len(ch) / total
        caps.append({"start": round(at, 3), "end": round(at + d, 3), "text": ch}); at += d
    audio.append((int(t * rate), wav)); t = s_end

duration = round(t + 0.6, 2); spec["scenes"][-1]["end"] = duration
voice = np.zeros(int(duration * rate), dtype="float32")
for i, wav in audio: voice[i:i + len(wav)] += wav
sf.write(out / "voice.wav", voice, rate)
spec.update(duration=duration, captions=caps)
(out / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
shutil.copy(pathlib.Path(__file__).with_name(spec.get("template", "scene.html")), out / "index.html")
for s in spec["scenes"]:
    if s.get("image"): shutil.copy(pathlib.Path(a.assets) / s["image"], out / s["image"])
(out / "events.json").write_text(json.dumps([{"t": s["start"] + 0.02, "sfx": "pop"} for s in spec["scenes"][1:]]))
subprocess.run([sys.executable, str(engine / "core/audio/mix_master.py"), "--duration", str(duration),
    "--bgm", spec.get("bgm", "editorial_pulse"), "--events-json", str(out / "events.json"),
    "--voice", str(out / "voice.wav"), "--voice-offset", "0", "--out", str(out / "mix.wav")], check=True)
js = f"""import {{renderExplainer}} from "{engine}/core/render/render-video.mjs";
await renderExplainer({{target:{json.dumps(str(out / 'index.html'))},aspect:"9:16",fps:30,duration:{duration},
outMp4:{json.dumps(str(out / (spec['id'] + '.mp4')))},audioPath:{json.dumps(str(out / 'mix.wav'))}}});"""
(out / "render.mjs").write_text(js)
subprocess.run(["node", str(out / "render.mjs")], check=True)
print(spec["id"], duration, "s ->", out / (spec["id"] + ".mp4"))
