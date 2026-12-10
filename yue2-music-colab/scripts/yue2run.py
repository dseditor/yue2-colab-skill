# -*- coding: utf-8 -*-
"""Local side of the yue2-music-colab skill: sends one batch of songs (style + lyrics + seeds) to a Colab GPU,
watches it, brings the mp3 files back and releases the GPU.

  python yue2run.py check                          tools, login, compute units
  python yue2run.py run job/manifest.json [--gpu T4] [--session NAME] [--stop-after]
  python yue2run.py sessions                       runtimes still alive on your account (they cost units)
  python yue2run.py stop --session NAME            release one runtime
  python yue2run.py stop --all                     release every runtime this skill started

The batch runs in the background on the VM (start.py) and is polled with short `colab exec` calls (status.py):
a long-lived exec can drop its websocket; short ones do not. Results land in <manifest folder>/out/.
"""
import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
REMOTE = SKILL / "remote"
GPUS = ("T4", "L4", "G4", "A100", "H100")   # colab-cli turns an unknown name into A100 without a word: only these pass
PREFIX = "yue2skill-"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")


def colab_exe():
    for c in (shutil.which("colab"), Path.home() / ".local" / "bin" / "colab.exe", Path.home() / ".local" / "bin" / "colab"):
        if c and Path(c).exists():
            return str(c)
    sys.exit("找不到 colab 指令：請先照 INSTALL_FOR_AGENTS.md 安裝 google-colab-cli")


def colab(*args, timeout=600, check=True):
    """check=False: a call that hangs (colab-cli's websocket sometimes stalls) returns "" instead of raising."""
    try:
        # stdin closed: a backgrounded `colab exec` that inherits an open stdin can sit waiting on it
        p = subprocess.run([colab_exe(), *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=ENV, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        if check:
            raise RuntimeError(f"colab {' '.join(map(str, args))} 超過 {timeout} 秒沒有回應")
        return ""
    out = (p.stdout or "") + (p.stderr or "")
    if check and p.returncode != 0:
        raise RuntimeError(f"colab {' '.join(map(str, args))} 失敗（{p.returncode}）：\n{out[-2000:]}")
    return out


def token_ok():
    return (Path.home() / ".config" / "colab-cli" / "token.json").is_file()


def usage():
    out = colab("usage", timeout=120, check=False)
    m = re.search(r"([\d.]+)\s*(?:compute units|運算單元|units)", out, re.I)
    return (float(m.group(1)) if m else None), out.strip()


def sessions():
    out = colab("sessions", timeout=120, check=False)
    return re.findall(rf"({PREFIX}[\w-]+)", out), out.strip()


# ---------------------------------------------------------------- keep-alive (the GPU waits for the next batch)
KEEP = Path.home() / ".config" / "yue2skill" / "keep"


def keep_file(session):
    return KEEP / f"{session}.json"


def set_keep(session, expires, pid=None):
    """expires = epoch seconds, or None while a batch is running (the watchdog never stops a busy GPU)."""
    KEEP.mkdir(parents=True, exist_ok=True)
    old = json.loads(keep_file(session).read_text(encoding="utf-8")) if keep_file(session).exists() else {}
    keep_file(session).write_text(json.dumps({"session": session, "expires": expires,
                                              "watchdog_pid": pid or old.get("watchdog_pid")}), encoding="utf-8")


def drop_keep(session):
    keep_file(session).unlink(missing_ok=True)


def pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def start_watchdog(session):
    """A detached local process that releases the GPU when the keep time runs out, even after the agent's turn
    (or the whole chat) has ended. One per session."""
    info = json.loads(keep_file(session).read_text(encoding="utf-8"))
    if pid_alive(info.get("watchdog_pid")):
        return
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_watchdog", "--session", session], env=ENV, **kw)
    set_keep(session, info.get("expires"), p.pid)


def watchdog(session):
    log = KEEP / f"{session}.log"

    def say(msg):
        with log.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + msg + "\n")

    say("watchdog started")
    while True:
        time.sleep(30)
        if not keep_file(session).exists():
            say("keep file removed (stopped by hand): exit")
            return
        info = json.loads(keep_file(session).read_text(encoding="utf-8"))
        if info.get("expires") is None or time.time() < info["expires"]:
            continue
        st = poll(session)
        if st and st.get("alive"):  # a batch started meanwhile: wait for it
            say("time is up but a batch is running: wait")
            continue
        say("time is up: releasing the GPU")
        colab("stop", "-s", session, timeout=300, check=False)
        drop_keep(session)
        say("released")
        return


# ---------------------------------------------------------------- manifest
# Length guard: a max_duration below the lyrics' length cuts the song off before it ends, and the
# whole take is wasted. 2026-12 a batch on T4 lost every song this way: the agent kept the cap low
# out of a misplaced fear of OOM (T4 at 210 s peaked at 7.6 GB AR / 4.5 GB NAR / 3.9 GB VAE of 15 GB).
# Measured pace: 16 sung lines in 4 sections -> 120 s (~7 s per line with intro, gaps and outro).
SEC_PER_LINE, HEADROOM = 7, 45


def sung_lines(lyrics):
    return sum(1 for ln in lyrics.splitlines() if ln.strip() and not re.fullmatch(r"\s*\[[^\]]*\]\s*", ln))


def duration_floor(lyrics):
    """Smallest safe max_duration: estimated length + headroom, rounded up to 10 s."""
    need = sung_lines(lyrics) * SEC_PER_LINE + HEADROOM
    return int(-(-need // 10) * 10)


def load_manifest(path):
    path = Path(path).resolve()
    m = json.loads(path.read_text(encoding="utf-8"))
    songs, seen, problems = m.get("songs") or [], set(), []
    if not songs:
        problems.append("songs 是空的")
    if m.get("weights", "auto") not in ("auto", "q8", "q6"):
        problems.append("weights 只能是 auto(=q8)、q8 或 q6")
    for j in songs:
        jid = str(j.get("id", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", jid):
            problems.append(f"id 只能用英數、- 和 _：{jid!r}")
        if jid in seen:
            problems.append(f"id 重複：{jid}")
        if not str(j.get("style", "")).strip():
            problems.append(f"{jid}：沒有 style")
        if not str(j.get("lyrics", "")).strip():
            problems.append(f"{jid}：沒有 lyrics（純音樂也要寫段落標記，例如 [intro] [outro]）")
        elif not re.search(r"\[(verse|chorus|bridge|intro|outro|pre-chorus|hook|inst)", j["lyrics"], re.I):
            problems.append(f"{jid}：lyrics 要有英文段落標記 [verse] [chorus] [bridge]")
        j.setdefault("seeds", [random.randint(1, 2**31)])
        if not j["seeds"] or len(j["seeds"]) > 6 or not all(isinstance(x, int) for x in j["seeds"]):
            problems.append(f"{jid}：seeds 要是 1–6 個整數")
        if not 10 <= float(j.get("max_duration", 180)) <= 480:
            problems.append(f"{jid}：max_duration 要在 10–480 秒之間")
        elif str(j.get("lyrics", "")).strip():
            need = duration_floor(j["lyrics"])
            if need > 480:
                problems.append(f"{jid}：歌詞太長（{sung_lines(j['lyrics'])} 行，估計要 {need} 秒），上限 480，請刪段")
            elif float(j.get("max_duration", 0)) < need:
                print(f"⏱️ {jid}：max_duration {j.get('max_duration', '未設')} → {need} 秒"
                      f"（{sung_lines(j['lyrics'])} 行歌詞估 {need - HEADROOM} 秒＋{HEADROOM} 秒緩衝，上限太低會在唱完前被截斷）", flush=True)
                j["max_duration"] = need
        seen.add(jid)
    if problems:
        sys.exit("manifest 有問題，沒有開機：\n- " + "\n- ".join(problems))
    return m, path.parent


# ---------------------------------------------------------------- run
def remote_exec(session, code, timeout=120, tries=3):
    """A short `colab exec`; a stalled one is retried (the code is idempotent)."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
        f.write(code.rstrip("\n") + "\nprint('YUE2EXEC_OK')\n")  # proof it ran: some code prints nothing
    try:
        for k in range(tries):
            out = colab("exec", "-s", session, "-f", f.name, "--timeout", timeout, timeout=timeout + 30, check=False)
            if "YUE2EXEC_OK" in out:
                return out.replace("YUE2EXEC_OK", "").strip()
            print(f"…exec 沒有回應，重試（{k + 1}/{tries}）", flush=True)
        raise RuntimeError("colab exec 連續沒有回應")
    finally:
        os.unlink(f.name)


def poll(session):
    out = colab("exec", "-s", session, "-f", REMOTE / "status.py", "--timeout", 60, timeout=120, check=False)
    m = re.search(r"YUE2STATUS (\{.*\})", out)
    return json.loads(m.group(1)) if m else None


def skip_finished(m, base, force):
    """Resume: a take whose mp3 is already in out/ is not made again."""
    if force:
        return m
    songs, skipped = [], []
    for j in m["songs"]:
        left = [x for x in j["seeds"] if not (base / "out" / f"{j['id']}_s{x}.mp3").is_file()]
        skipped += [f"{j['id']}_s{x}" for x in j["seeds"] if x not in left]
        if left:
            songs.append(dict(j, seeds=left))
    if skipped:
        print(f"⏭️ 已經做好、這次跳過：{', '.join(skipped)}（要重做加 --force）", flush=True)
    if not songs:
        sys.exit("這一批全部都做好了（out/ 裡都有檔案）。要重做加 --force")
    return dict(m, songs=songs)


# minutes of GPU time per minute of music with the gguf engine, model loads included.
# T4 measured 2026-12-10 (Q8_0, 120 s song: 197 s + ~30 s loads); the others are guesses until measured.
PACE = {"T4": 2.0, "L4": 1.2, "G4": 0.6, "A100": 0.8, "H100": 0.5}


def spec_summary(m, gpu):
    takes = sum(len(j["seeds"]) for j in m["songs"])
    music = sum(float(j.get("max_duration", 180)) * len(j["seeds"]) for j in m["songs"]) / 60
    return (f"歌 {len(m['songs'])} 首、共 {takes} 個版本（最長約 {music:.0f} 分鐘音樂），GPU {gpu}；"
            f"估計生成約 {music * PACE.get(gpu, 2):.0f} 分鐘＋開機下載約 4 分鐘（引擎 1.3 GB＋模型 5.7 GB）")


def run(args):
    m, base = load_manifest(args.manifest)
    m = skip_finished(m, base, args.force)
    gpu = (args.gpu or m.get("gpu") or "T4").upper()
    if gpu not in GPUS:
        sys.exit(f"GPU 只接受 {GPUS}（打錯字 colab 會默默開成 A100）")
    print("📋 這批：" + spec_summary(m, gpu), flush=True)
    if not token_ok():
        sys.exit("還沒登入 Colab：先跑 python colab_login.py url，照指示登入")
    units, _ = usage()
    print(f"💳 剩餘運算單元：{units if units is not None else '（讀不到，請看 colab usage）'}", flush=True)
    if units is not None and units < 5:
        sys.exit("運算單元不到 5，先不開機")
    out_dir = base / "out"
    out_dir.mkdir(exist_ok=True)
    session, created = args.session, False
    alive, _ = sessions()
    if not session or session not in alive:
        session = session or f"{PREFIX}{time.strftime('%m%d-%H%M%S')}"
        print(f"🚀 開一台 {gpu}：{session}", flush=True)
        colab("new", "-s", session, "--gpu", gpu, timeout=900)
        created = True
    else:
        print(f"♻️ 沿用還開著的 {session}（模型已經在上面，可以省下安裝和下載）", flush=True)
    t0 = time.time()
    results = {"session": session, "gpu": gpu, "jobs": {}}
    set_keep(session, None)  # busy: an earlier batch's watchdog must not stop this one
    finished = False
    try:
        remote_exec(session, "import os\nos.makedirs('/content/yue2job', exist_ok=True)\nprint('ok')")
        for f in ("remote_job.py",):
            colab("upload", "-s", session, REMOTE / f, f"/content/yue2job/{f}")
        manifest_tmp = Path(tempfile.gettempdir()) / f"{session}_manifest.json"
        manifest_tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        colab("upload", "-s", session, manifest_tmp, "/content/yue2job/manifest.json")
        print(remote_exec(session, (REMOTE / "start.py").read_text(encoding="utf-8")).strip()[-300:], flush=True)
        got, last_line, misses, shown_log = set(), "", 0, set()
        while True:
            time.sleep(30)
            if time.time() - t0 > args.max_minutes * 60:
                raise RuntimeError(f"超過 {args.max_minutes} 分鐘上限，先停下來保護點數")
            st = poll(session)
            if not st:
                misses += 1
                print(f"…（這次沒讀到進度，下一輪再看；連續 {misses} 次）", flush=True)
                if misses >= 10:
                    raise RuntimeError("連續 10 次讀不到遠端進度（約半小時），先停下來保護點數")
                continue
            misses = 0
            line = f"[{(time.time() - t0) / 60:4.1f} 分] {st.get('stage')} {st.get('gpu', '')} · " + " ".join(
                f"{k}:{v['status']}" for k, v in st.get("jobs", {}).items())
            if line != last_line:
                print(line, flush=True)
                for l in st.get("log", [])[-2:]:
                    if l not in shown_log:  # the status line carries the elapsed minutes, so it changes every poll
                        print("    " + l, flush=True)
                        shown_log.add(l)
                last_line = line
            for jid, v in st.get("jobs", {}).items():
                if v.get("status") == "done" and jid not in got:
                    dst = out_dir / v["file"]
                    colab("download", "-s", session, f"/content/yue2job/out/{v['file']}", dst, timeout=1200, check=False)
                    if dst.is_file() and dst.stat().st_size == v.get("bytes", dst.stat().st_size):
                        got.add(jid)
                        print(f"⬇️ {dst}", flush=True)
                        print(f"   {v.get('song_seconds')} 秒的歌，生成 {v.get('seconds_used')} 秒", flush=True)
                        # the score the model wrote (gguf engine only); best effort, the song is what matters
                        colab("download", "-s", session, f"/content/yue2job/out/{jid}.abc", out_dir / f"{jid}.abc",
                              timeout=120, check=False)
                    else:
                        print(f"…{jid} 下載沒成功，下一輪再抓", flush=True)
                results["jobs"][jid] = dict(v, local=str(out_dir / v["file"]) if v.get("file") else None)
            if st.get("done"):
                for _ in range(3):  # anything whose download failed during the run gets two more tries
                    missing = [k for k, v in st.get("jobs", {}).items() if v.get("status") == "done" and k not in got]
                    for jid in missing:
                        f = st["jobs"][jid]["file"]
                        colab("download", "-s", session, f"/content/yue2job/out/{f}", out_dir / f, timeout=1200, check=False)
                        if (out_dir / f).is_file():
                            got.add(jid)
                            print(f"⬇️ {out_dir / f}", flush=True)
                    if not missing:
                        break
                results.update(stage=st.get("stage"), error=st.get("error"))
                finished = True
                break
    finally:
        results["minutes"] = round((time.time() - t0) / 60, 1)
        (out_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        if args.stop_after or not finished or args.idle_minutes <= 0:
            # an interrupted run is never left running: nobody knows what state that GPU is in
            print(f"🛑 釋放 GPU：{session}", flush=True)
            colab("stop", "-s", session, timeout=300, check=False)
            drop_keep(session)
        else:
            set_keep(session, time.time() + args.idle_minutes * 60)
            start_watchdog(session)
            print(f"⏸️ GPU 先留著：{session}（模型都在上面，下一批不用重新下載）", flush=True)
            print(f"   👉 請問使用者要不要保留。沒有回答的話 {args.idle_minutes:g} 分鐘後自動關閉"
                  f"（L4 一小時約 1.5 點）。", flush=True)
            print(f"   接著做：python yue2run.py run <manifest> --session {session}", flush=True)
            print(f"   多留一下：python yue2run.py keep --session {session} --minutes 60", flush=True)
            print(f"   現在關掉：python yue2run.py stop --session {session}", flush=True)
        left = [n for n in sessions()[0] if not keep_file(n).exists()]
        if left:
            print(f"⚠️ 帳號上還有其他開著的 runtime：{left}（會持續扣點，不用就 python yue2run.py stop --all）", flush=True)
    bad = {k: v for k, v in results["jobs"].items() if v.get("status") != "done"}
    print(f"✅ 完成 {len(results['jobs']) - len(bad)}/{sum(len(j['seeds']) for j in m['songs'])}，共 {results['minutes']} 分鐘 → {out_dir}", flush=True)
    if bad or results.get("error"):
        print("❌ " + json.dumps({k: v.get("error") for k, v in bad.items()} or results.get("error"), ensure_ascii=False)[:1500])
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("manifest")
    r.add_argument("--gpu")
    r.add_argument("--session")
    r.add_argument("--idle-minutes", type=float, default=15,
                   help="做完先留著 GPU 等下一批，幾分鐘沒有新工作就自動關（預設 15；0＝做完馬上關）")
    r.add_argument("--stop-after", action="store_true", help="做完馬上釋放 GPU")
    r.add_argument("--max-minutes", type=float, default=120)
    r.add_argument("--force", action="store_true", help="out/ 裡已經有的也重做")
    sub.add_parser("sessions")
    k = sub.add_parser("keep")
    k.add_argument("--session", required=True)
    k.add_argument("--minutes", type=float, required=True)
    w = sub.add_parser("_watchdog")
    w.add_argument("--session", required=True)
    s = sub.add_parser("stop")
    s.add_argument("--session")
    s.add_argument("--all", action="store_true")
    a = ap.parse_args()
    if a.cmd == "check":
        print("colab：", colab_exe())
        print("登入：", "✅ 已登入" if token_ok() else "❌ 還沒登入（python colab_login.py url）")
        if token_ok():
            units, raw = usage()
            print("運算單元：", units if units is not None else raw[-400:])
            alive, _ = sessions()
            print("開著的 runtime：", alive or "沒有")
    elif a.cmd == "run":
        run(a)
    elif a.cmd == "sessions":
        print(sessions()[1])
        for f in sorted(KEEP.glob("*.json")) if KEEP.exists() else []:
            info = json.loads(f.read_text(encoding="utf-8"))
            left = "跑批次中" if info.get("expires") is None else f"{max(0, info['expires'] - time.time()) / 60:.0f} 分鐘後自動關閉"
            print(f"⏸️ {info['session']}：{left}")
    elif a.cmd == "keep":
        minutes = min(a.minutes, 240)  # at most 4 hours: a forgotten GPU still stops by itself
        set_keep(a.session, time.time() + minutes * 60)
        start_watchdog(a.session)
        print(f"⏸️ {a.session} 再留 {minutes:g} 分鐘，之後沒有新工作就自動關閉")
    elif a.cmd == "_watchdog":
        watchdog(a.session)
    elif a.cmd == "stop":
        names = sessions()[0] if a.all else [a.session]
        if not names or names == [None]:
            sys.exit("要指定 --session NAME 或 --all")
        for n in names:
            print(n, colab("stop", "-s", n, timeout=300, check=False).strip()[-200:])
            drop_keep(n)


if __name__ == "__main__":
    main()
