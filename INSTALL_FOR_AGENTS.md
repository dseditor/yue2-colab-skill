# Install guide for AI agents

You were asked to install **yue2-music-colab**. Follow these steps in order.

## Step 1 — Tell the user first, and wait for "yes"

Before installing anything, explain in the user's language:

1. **What it does**: it lets you (the agent) write lyrics and a style line, and have the open
   YuE2-RS-FTW-4.6B model sing them into a full song (vocals + accompaniment, Mandarin, Japanese, English…)
   on **the user's own Google Colab GPU**. The mp3 files come back to this computer; the GPU is released afterwards.
2. **Subscription**: Colab compute units (Google AI Pro includes them, or Colab Pro / pay-as-you-go).
3. **Cost**: the default T4 is the cheapest Colab GPU. Measured: a 2-minute song in about 3 minutes;
   one batch of two songs took 10 minutes and about 0.3 units, start-up included. Every start downloads
   the engine (1.3 GB) and the model (5.7 GB) **on Colab**, not on this computer.
4. **License**: the model is **CC BY-NC-SA 4.0 — non-commercial only**.
5. **What gets installed on this computer**: `uv`, Python 3.12 and Google's `google-colab-cli` 0.7.4
   (an isolated tool), plus this skill folder. Nothing else.
6. **Login**: once. You will show a Google sign-in link; the user signs in, clicks Allow and pastes the code back to you.

Only continue after the user agrees.

## Step 2 — Install

Clone (or download) this repository, then:

- Windows (PowerShell): `powershell -ExecutionPolicy Bypass -File install\install.ps1`
- macOS / Linux: `bash install/install.sh`

Pass a folder as the first argument if your skills live somewhere unusual
(e.g. `install.ps1 -SkillsDir C:\path\to\skills`). By default it copies the skill into every agent
skills folder it finds: `~/.claude/skills`, `~/.codex/skills`, `~/.hermes/skills`, `~/.agents/skills`.

## Step 3 — Login (needs the user)

```
python <skill>/scripts/colab_login.py url
```
Give the printed link to the user. When they paste the code:
```
python <skill>/scripts/colab_login.py code <CODE>
python <skill>/scripts/yue2run.py check
```
`check` prints the remaining compute units when everything works.

## Step 4 — First run

Read `<skill>/SKILL.md` and `<skill>/references/lyrics-guide.md`. Make a small first batch
(one short song, two seeds, `max_duration` 90) so the user hears the whole loop and sees the real time
on their account before anything bigger.
