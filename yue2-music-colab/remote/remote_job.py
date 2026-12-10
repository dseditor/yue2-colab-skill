# -*- coding: utf-8 -*-
"""Runs ON the Colab VM. Started in the background by start.py; progress goes to /content/yue2job/status.json.

One batch = /content/yue2job/manifest.json (written by the local yue2run.py). Two engines:

gguf (default, weights q8 / q6): yue2.cpp as Ruach Studio ships it, prebuilt inside its Linux AppImage
  1 fetch the AppImage once and unpack it (no FUSE needed), ~1.5 min
  2 the GGUF backbone + the VAE-RS x3 v2 decoder
  3 every song x every seed: yue-synth -> wav -> ffmpeg mp3
  T4 measured 2026-12-10: 120 s of music in 197 s (ComfyUI int8: 99 s in 755 s)

comfyui (weights bf16 / int8): the older path, kept as a fallback
  1 install (skipped when the marker exists): ComfyUI + the 38-layer depth patch
  2 model: one YuE2-RS-FTW-4.6B checkpoint
  3 start ComfyUI (127.0.0.1:8188), private to the VM
  4 every song x every seed in order -> /content/yue2job/out/<id>_s<seed>.mp3
"""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

JOB = Path(os.environ.get("YUE2JOB_DIR", "/content/yue2job"))
OUT = JOB / "out"
STATUS = JOB / "status.json"
COMFY = Path(os.environ.get("YUE2JOB_COMFY", "/content/ComfyUI"))
MARK = Path("/content/.yue2skill_setup_v1")
COMFY_URL = os.environ.get("YUE2JOB_COMFY_URL", "http://127.0.0.1:8188")
REPO = "goldhub/YuE2-RS-FTW-4.6B"
CKPTS = {"bf16": "comfyui/yue2_rs_ftw_4.6b_bf16.safetensors",          # 9.8 GB, reference quality
         "int8": "comfyui/yue2_rs_ftw_4.6b_int8_convrot.safetensors"}   # 5.0 GB, needs an Ampere+ GPU
GGUFS = {"q8": "YuE2-RS-FTW-4.6B-Q8_0.gguf",    # 4.9 GB, the default
         "q6": "YuE2-RS-FTW-4.6B-Q6_K.gguf"}    # 3.8 GB
VAE_REPO, VAE_FILE = "goldhub/YuE2-VAE-RS-x3", "VAE-RS/YuE2-VAE-RS-x3_v2-F32.gguf"   # the RS decoder the FTW card recommends
RUACH_VERSION = os.environ.get("YUE2JOB_RUACH", "2.1.2")
RUACH = Path("/content/ruach")
SYNTH_LOG = Path("/content/yue2job/synth.log")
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


# ---------------------------------------------------------------- 1 install
def install():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("no GPU on this runtime")
    STATE["gpu"] = f"{torch.cuda.get_device_name(0)} {torch.cuda.get_device_capability(0)}"
    if MARK.exists():
        log("install: already done on this runtime")
        return
    log(f"install: GPU {STATE['gpu']}", "install")
    if not COMFY.exists():
        sh(["git", "clone", "--depth", "1", "https://github.com/Comfy-Org/ComfyUI.git", str(COMFY)])
    sh([sys.executable, "-m", "pip", "install", "-q", "-r", str(COMFY / "requirements.txt"), "huggingface_hub", "hf_xet"])
    # ComfyUI builds YuE2 with 28 layers whatever the checkpoint holds and loads with strict=False: without this
    # patch the 38-layer FTW model silently loses ten layers per tower and still makes sound. Once upstream ships
    # the fix, the patch no longer applies and the reverse check confirms the code is already there.
    patch = JOB / "comfyui-yue2-depth-from-checkpoint.patch"
    if subprocess.run(["git", "-C", str(COMFY), "apply", "--check", str(patch)], capture_output=True).returncode == 0:
        sh(["git", "-C", str(COMFY), "apply", str(patch)])
        log("install: 38-layer depth patch applied")
    elif subprocess.run(["git", "-C", str(COMFY), "apply", "--reverse", "--check", str(patch)], capture_output=True).returncode == 0:
        log("install: depth patch already in this ComfyUI")
    else:
        raise RuntimeError("the 38-layer depth patch neither applies nor is already present: ComfyUI's YuE2 code changed")
    MARK.write_text(time.ctime())
    log("install: done")


# ---------------------------------------------------------------- 2 model
def pick_weights(choice):
    import torch
    if choice in CKPTS:
        return choice
    # T4 (no bf16 math): int8 measured 21% faster than bf16 (754 s vs 952 s for ~95 s of music) and half the VRAM.
    # L4 and up: bf16 until int8 is measured there.
    return "int8" if torch.cuda.get_device_capability(0) < (8, 0) else "bf16"


def download(choice):
    from huggingface_hub import hf_hub_download
    name = CKPTS[choice]
    target = COMFY / "models" / "checkpoints" / Path(name).name
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        log(f"model: downloading {Path(name).name}", "models")
        got = Path(hf_hub_download(repo_id=REPO, filename=name, local_dir="/content/hf"))
        shutil.move(str(got), str(target))
    log(f"model ready: {target.name} ({target.stat().st_size / 2**30:.1f} GiB)")
    return target.name


# ---------------------------------------------------------------- 3 ComfyUI
def start_comfy():
    try:
        urllib.request.urlopen(COMFY_URL + "/system_stats", timeout=2)
        log("ComfyUI already running")
        return
    except Exception:
        pass
    subprocess.Popen([sys.executable, "main.py", "--listen", "127.0.0.1", "--port", "8188"], cwd=str(COMFY),
                     stdout=open("/content/comfyui.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(180):
        try:
            urllib.request.urlopen(COMFY_URL + "/system_stats", timeout=2)
            log("ComfyUI started")
            return
        except Exception:
            time.sleep(2)
    raise RuntimeError("ComfyUI did not start:\n" + Path("/content/comfyui.log").read_text(errors="ignore")[-2000:])


def call(url, body=None, timeout=120):
    req = urllib.request.Request(url, headers={"Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{url} -> {e.code}: {e.read().decode('utf-8', 'replace')[:800]}")
    return json.loads(raw) if raw.strip() else {}


# ---------------------------------------------------------------- 4 songs
def graph(song, seed, ckpt):
    """Same wiring as ComfyUI's built-in blueprint "Text to Music (YuE2)"; sampling from the FTW model card."""
    s = song.get("sampling", {})
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "YuE2GenerateABC", "inputs": {
            "clip": ["1", 1], "style": song["style"], "lyrics": song["lyrics"], "seed": seed, "mode": "full",
            "max_abc_tokens": 8192, "temperature": s.get("score_temperature", 0.98), "top_p": 0.95,
            "top_k": 50, "repetition_penalty": 1.005, "penalty_window": 100}},
        "3": {"class_type": "YuE2GenerateMusic", "inputs": {
            "clip": ["1", 1], "style": song["style"], "lyrics": song["lyrics"], "abc": ["2", 0], "seed": seed,
            "mode": "full", "max_duration": float(song.get("max_duration", 180)),
            "temperature": s.get("music_temperature", 0.92), "top_p": 0.95, "top_k": 100,
            "repetition_penalty": 1.3, "cfg_scale": float(song.get("cfg", 2.0))}},
        "4": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["3", 0]}},
        "5": {"class_type": "EmptyYuE2LatentAudio", "inputs": {"seconds": ["3", 1], "batch_size": 1}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
            "seed": seed, "steps": int(s.get("steps", 48)), "cfg": 1.0, "sampler_name": "dpm_2",
            "scheduler": "sgm_uniform", "denoise": 1.0}},
        "7": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveAudioMP3", "inputs": {
            "audio": ["7", 0], "filename_prefix": f"yue2skill/{song['id']}_s{seed}", "quality": "320k"}},
    }


def where():
    """What the GPU is doing right now: the last ComfyUI log line (node / progress bar) and GPU load, so a slow
    run tells whether it is still loading weights or already sampling."""
    try:
        tail = Path("/content/comfyui.log").read_text(errors="ignore").replace(chr(13), chr(10)).strip().splitlines()
        last = [l for l in tail if l.strip()][-1][-160:] if tail else ""
    except Exception:
        last = ""
    gpu = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,power.draw", "--format=csv,noheader"],
                         capture_output=True, text=True).stdout.strip()
    return f"gpu {gpu} | {last}"


def run_take(song, seed, ckpt):
    pid = call(COMFY_URL + "/prompt", {"prompt": graph(song, seed, ckpt), "client_id": "yue2skill"})["prompt_id"]
    t0, last = time.time(), time.time()
    while time.time() - t0 < 3600:
        h = call(COMFY_URL + f"/history/{pid}").get(pid)
        if h and h.get("status", {}).get("completed") is not None:
            if h["status"].get("status_str") == "error":
                msgs = [m[1] for m in h["status"].get("messages", []) if m[0] == "execution_error"]
                m = msgs[0] if msgs else {}
                raise RuntimeError(f"ComfyUI: {m.get('node_type', '')} {m.get('exception_message', 'error')[:400]}")
            for node in h["outputs"].values():
                for f in node.get("audio", []):
                    if f.get("type") == "output":
                        return COMFY / "output" / f.get("subfolder", "") / f["filename"]
            raise RuntimeError("ComfyUI finished but saved no audio")
        if time.time() - last > 60:
            last = time.time()
            log(f"{song['id']} seed {seed}: generating ({time.time() - t0:.0f} s) | {where()}")
        time.sleep(2)
    raise RuntimeError("no result after 3600 s")


# ---------------------------------------------------------------- gguf engine
def ruach_engine():
    """yue-synth from Ruach Studio's AppImage (CUDA for compute 7.5, 8.x, 9.0, 10.x, 12.0, its own glibc)."""
    synth = RUACH / "squashfs-root/opt/ruach-studio/build/build/yue-synth"
    if synth.is_file():
        log("engine: already unpacked")
        return synth
    RUACH.mkdir(parents=True, exist_ok=True)
    img = RUACH / "ruach.AppImage"
    url = (f"https://github.com/igrbible/Ruach_Studio/releases/download/v{RUACH_VERSION}/"
           f"RuachStudio-{RUACH_VERSION}-core-x86_64.AppImage")
    log(f"engine: downloading Ruach Studio {RUACH_VERSION} AppImage (1.3 GB)", "install")
    sh(["curl", "-sSfL", "-o", str(img), url])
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
    model = hf_hub_download(REPO, GGUFS[choice], local_dir="/content/hf")
    vae = hf_hub_download(VAE_REPO, VAE_FILE, local_dir="/content/hf")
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
    if weights in GGUFS:
        synth = ruach_engine()
        model, vae = gguf_models(weights)
        take = lambda song, seed: run_take_gguf(song, seed, synth, model, vae)
    else:
        install()
        ckpt = download(pick_weights(weights))
        start_comfy()
        take = lambda song, seed: shutil.copy(str(run_take(song, seed, ckpt)), str(OUT / f"{song['id']}_s{seed}.mp3"))
    STATE["stage"] = "generating"
    for song, seed in takes:
        key = f"{song['id']}_s{seed}"
        st = STATE["jobs"][key]
        st.update(status="running", started=time.time())
        save()
        try:
            take(song, seed)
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
