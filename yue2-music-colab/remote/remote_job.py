# -*- coding: utf-8 -*-
"""Runs ON the Colab VM. Started in the background by start.py; progress goes to /content/yue2job/status.json.

One batch = /content/yue2job/manifest.json (written by the local yue2run.py).
Engine: yue2.cpp as Ruach Studio ships it, prebuilt inside its Linux AppImage (CUDA 7.5-12.0, its own glibc).
  1 fetch the AppImage once and unpack it (no FUSE needed), ~1.5 min
  2 the GGUF backbone (Q8_0 by default) + the VAE-RS x3 v2 decoder
  3 every song x every seed: yue-synth -> wav -> ffmpeg mp3 -> /content/yue2job/out/<id>_s<seed>.mp3
T4 measured 2026-12-10: 120 s of music in 197 s.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

JOB = Path(os.environ.get("YUE2JOB_DIR", "/content/yue2job"))
OUT = JOB / "out"
STATUS = JOB / "status.json"
# Everything comes from one pinned mirror: unmodified copies of goldhub's GGUFs and Ruach Studio's AppImage
# (sources and licences in the mirror's README).
MIRROR = os.environ.get("YUE2JOB_MIRROR", "dseditor/yue2-colab-mirror")
GGUFS = {"q8": "models/YuE2-RS-FTW-4.6B-Q8_0.gguf",    # 4.9 GB, the default
         "q6": "models/YuE2-RS-FTW-4.6B-Q6_K.gguf"}    # 3.8 GB; on a T4 each token is 26% slower than Q8_0
VAE_FILE = "vae/YuE2-VAE-RS-x3_v2-F32.gguf"            # the RS decoder the FTW card recommends
RUACH_VERSION = "2.1.2"
APPIMAGE = f"engine/RuachStudio-{RUACH_VERSION}-core-x86_64.AppImage"
RUACH = Path("/content/ruach")
SYNTH_LOG = JOB / "synth.log"
STATE = {"stage": "starting", "log": [], "jobs": {}, "done": False, "error": None, "started": time.time()}


def save():
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(STATE, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATUS)


def log(msg, stage=None):
    if stage:
        STATE["stage"] = stage
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    STATE["log"] = (STATE["log"] + [line])[-60:]
    save()


def sh(args, **kw):
    subprocess.run(args, check=True, **kw)


# ---------------------------------------------------------------- gguf engine
def ruach_engine():
    """yue-synth from Ruach Studio's AppImage (CUDA for compute 7.5, 8.x, 9.0, 10.x, 12.0, its own glibc)."""
    synth = RUACH / "squashfs-root/opt/ruach-studio/build/build/yue-synth"
    if synth.is_file():
        log("engine: already unpacked")
        return synth
    from huggingface_hub import hf_hub_download
    import hashlib
    RUACH.mkdir(parents=True, exist_ok=True)
    log(f"engine: downloading Ruach Studio {RUACH_VERSION} AppImage (1.3 GB)", "install")
    img = Path(hf_hub_download(MIRROR, APPIMAGE, local_dir=str(RUACH)))
    want = Path(hf_hub_download(MIRROR, APPIMAGE + ".sha256", local_dir=str(RUACH))).read_text().split()[0]
    h = hashlib.sha256()
    with open(img, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    if h.hexdigest() != want:
        raise RuntimeError(f"AppImage checksum mismatch: {h.hexdigest()} != upstream {want}")
    img.chmod(0o755)
    log("engine: unpacking")
    sh([str(img), "--appimage-extract"], cwd=str(RUACH), stdout=subprocess.DEVNULL)
    img.unlink()
    if not synth.is_file():
        raise RuntimeError("the AppImage holds no build/build/yue-synth: Ruach Studio's layout changed")
    return synth


def gguf_models(choice):
    from huggingface_hub import hf_hub_download
    log(f"model: {GGUFS[choice]} + {Path(VAE_FILE).name}", "models")
    model = hf_hub_download(MIRROR, GGUFS[choice], local_dir="/content/hf")
    vae = hf_hub_download(MIRROR, VAE_FILE, local_dir="/content/hf")
    return model, vae


def request(song, seed):
    """The FTW model card's preset; dual guidance (music 2.4, lyrics 1.6) is native in Ruach's engine."""
    s = song.get("sampling", {})
    return {
        "style": song["style"], "lyrics": song["lyrics"], "cot": "full",
        "duration": int(song.get("max_duration", 180)),
        "cfg_scale": float(song.get("cfg", 2.4)), "cfg_lyrics": float(song.get("cfg_lyrics", 1.6)),
        "abc_sampling": {"temperature": s.get("score_temperature", 0.98), "top_p": 0.95, "top_k": 50,
                         "repetition_penalty": 1.005, "penalty_window": 100, "min_tokens": 200, "max_tokens": 6144},
        "semantic_sampling": {"temperature": s.get("music_temperature", 0.92), "top_p": 0.95, "top_k": 100,
                              "repetition_penalty": 1.3, "penalty_window": 100, "min_tokens": 750, "max_tokens": 12000},
        "steps": int(s.get("steps", 48)), "solver": "multistep", "plan_retries": 2,
        # wav, then ffmpeg: the engine's own mp3 encoder took 45 s for 2 min of music on Colab's 2 vCPUs
        "output_format": "wav16",
    }


def synth_where():
    try:
        lines = [l for l in SYNTH_LOG.read_text(errors="ignore").replace(chr(13), chr(10)).splitlines() if l.strip()]
        last = lines[-1][-160:] if lines else ""
    except Exception:
        last = ""
    gpu = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,power.draw", "--format=csv,noheader"],
                         capture_output=True, text=True).stdout.strip()
    return f"gpu {gpu} | {last}"


def run_take_gguf(song, seed, synth, model, vae):
    key = f"{song['id']}_s{seed}"
    req = JOB / f"{key}.request.json"
    req.write_text(json.dumps(request(song, seed), ensure_ascii=False), encoding="utf-8")
    wav, mp3 = JOB / f"{key}.wav", OUT / f"{key}.mp3"
    env = dict(os.environ, RUACH_LIBRARY_PATH="/usr/lib64-nvidia")   # the wrapper drops outside LD_LIBRARY_PATH
    cmd = [str(synth), "--model", model, "--vae", vae, "--request", str(req), "--device", "CUDA0",
           "--lm-seed", str(seed), "--seed", str(seed), "--score", str(OUT / f"{key}.abc"), "--out", str(wav)]
    t0, last = time.time(), time.time()
    with open(SYNTH_LOG, "w") as lf:
        p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env, cwd=str(JOB))
        while p.poll() is None:
            if time.time() - t0 > 3600:
                p.kill()
                raise RuntimeError("no result after 3600 s")
            if time.time() - last > 60:
                last = time.time()
                log(f"{key}: generating ({time.time() - t0:.0f} s) | {synth_where()}")
            time.sleep(2)
    if p.returncode != 0 or not wav.is_file():
        tail = SYNTH_LOG.read_text(errors="ignore")[-1500:]
        if "not found. Available: CPU" in tail:
            raise RuntimeError("yue-synth saw no CUDA device (driver path?)\n" + tail)
        raise RuntimeError(f"yue-synth exit {p.returncode}\n{tail}")
    sh(["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav), "-b:a", "320k", str(mp3)])
    wav.unlink()
    shutil.copy(str(SYNTH_LOG), str(OUT / f"{key}.log"))
    return mp3


def duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True).stdout.strip()
        return round(float(out), 1)
    except Exception:
        return None


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((JOB / "manifest.json").read_text(encoding="utf-8"))
    takes = [(song, int(seed)) for song in manifest["songs"] for seed in song["seeds"]]
    for song, seed in takes:
        STATE["jobs"][f"{song['id']}_s{seed}"] = {"status": "queued"}
    save()
    weights = manifest.get("weights", "auto")
    weights = "q8" if weights == "auto" else weights
    STATE["weights"] = weights
    synth = ruach_engine()
    model, vae = gguf_models(weights)
    STATE["stage"] = "generating"
    for song, seed in takes:
        key = f"{song['id']}_s{seed}"
        st = STATE["jobs"][key]
        st.update(status="running", started=time.time())
        save()
        try:
            run_take_gguf(song, seed, synth, model, vae)
            dst = OUT / f"{key}.mp3"
            st.update(status="done", file=dst.name, bytes=dst.stat().st_size, seed=seed,
                      seconds_used=round(time.time() - st["started"], 1), song_seconds=duration(dst))
            log(f"{key}: done in {st['seconds_used']} s ({st['song_seconds']} s of music)")
        except Exception as e:
            st.update(status="error", error=str(e)[:1500])
            log(f"{key}: ERROR {e}")
        save()
    STATE.update(done=True, stage="finished", finished=time.time())
    save()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        STATE.update(done=True, stage="failed", error=f"{e}\n{traceback.format_exc()[-1500:]}")
        save()
        raise
