# Replyline

Read-aloud and turn widgets for [T3 Code](https://t3.codes). For T3 Code; not affiliated with ping.gg.

Every reply gets a small player under it: listen to the reply as it is written, see how full the
context is, whether the prompt cache is still warm, how long the turn took, and which files changed.
It runs on your own machines. A local voice model reads the reply, so nothing leaves your computer.

<p align="center">
  <img src="docs/screenshots/inline.png" width="360" alt="The player row under a reply: play, context ring, turn time, changed files">
</p>

<p align="center">
  <img src="docs/screenshots/transcript.png" width="230" alt="Full-screen transcript that highlights the word being spoken">
  <img src="docs/screenshots/voices.png" width="230" alt="Voice picker: tap to hear a voice, star favorites, set the default">
  <img src="docs/screenshots/handoff.png" width="230" alt="/clear and hand off, with a preview of the hand-off message">
</p>

## What you get

- **Read aloud.** Streams while the model is still writing. Back/forward 15 s, speed, resume where you stopped, pauses when you send a new message.
- **Full-screen transcript.** The spoken word is highlighted. Tap a word to jump there. Pinch to zoom.
- **Your voice.** Pick any voice, hear a sample, star favorites, set a default. Favorites show as chips on the player.
- **Context ring.** Used tokens in k, yellow and red at thresholds you set.
- **Cache clock.** Warm, nearly cold (🥱) or cold (💤), for the latest turn.
- **Turn time and changed files** with `+`/`−` line counts.
- **`/clear` + hand off.** When the cache is cold, start a fresh session that picks up from the last exchange. You see a preview first and confirm with a second tap.

## Install

You need [T3 Code](https://t3.codes), [Tailscale](https://tailscale.com), `ffmpeg` and [uv](https://docs.astral.sh/uv/).
Replyline serves the widget over your tailnet, so your phone reaches it from anywhere and nobody else can.

**Copy this.**

```sh
git clone https://github.com/northfacejmb/t3-replyline.git
cd t3-replyline
uv sync
uv run replyline setup        # asks a few questions, then installs
uv run replyline doctor       # checks that everything is wired
```

**Or give this to your coding agent.** It works in Claude Code, Codex or any agent with a shell.

```text
Install Replyline for T3 Code on this machine.
Repo: https://github.com/northfacejmb/t3-replyline
Clone it, read AGENTS.md, then run `uv run replyline setup --yes` with flags (never answer
the prompts by hand), then `uv run replyline doctor --json` and fix anything that is not ok.
Use the local Kokoro voice. Ask me before installing system software.
```

Every question in `setup` has a flag, so an agent can run it without a TTY. See
[AGENTS.md](AGENTS.md) for all flags. `--dry-run` prints every change and makes none. Setup backs up
each settings file it edits.

## Works on all your machines

Install once, then add the other machines you run T3 Code on. Linux and macOS are supported.
At the end of `setup`, a screen lists your T3-linked machines and Tailscale peers. Tick the ones
you want and they install in parallel over SSH, with your answers. Open that screen again any time
with `uv run replyline setup --machines`.

```sh
uv run replyline hosts                                     # T3-linked environments + Tailscale peers
uv run replyline setup --yes --host my-server --host my-desktop    # installs over SSH (rsync + uv)
uv run replyline config set tts.default kokoro:af_heart
uv run replyline config push                               # copy your settings to every machine
```

There is no sync daemon. `config push` runs when you change something. API keys are copied only
when you pass `--include-keys`.

## Local voice, your choice of voice

The default is [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), an open model that runs on
your CPU: no account, no key, no network once the files are downloaded (about 350 MB). Setup
downloads them for you, or reuse files you already have with `--kokoro-model` and `--kokoro-voices`.

**You pick the voice.** Open the full-screen player and tap **Voices**. Kokoro ships 54 voices, such
as Heart, Bella, Fable and Michael. Tap ▶ to hear one, ☆ to make it a favorite, **Default** to
use it. Or set it from the shell:

```sh
uv run replyline setup --voice af_heart --speed 1.1
uv run replyline config set tts.default kokoro:bm_fable
```

Other engines, all optional:

| Engine | Needs |
| --- | --- |
| Kokoro (default) | local model files |
| Piper | `uv sync --extra piper` and a voice file |
| macOS `say` | nothing |
| Vercel AI Gateway (Gemini voices) | an API key |
| OpenAI-compatible `/v1/audio/speech` | an endpoint and key |
| Command | any program that reads text on stdin and writes a WAV |

Keys live in the OS keychain, or a `0600` file. A setting can also point at `env:NAME`,
`op://vault/item/field` or `cmd:...`. Keys are never written to the config, the logs or the page.

## How it works

A hook in Claude Code or Codex asks the model to render the widget under its reply. The widget is
a small page from a local server (`127.0.0.1`), published over HTTPS by `tailscale serve`. It reads
T3's own database read-only. Each reply gets its own random 10-character link, and only that link
can read that reply. Details and the security rules are in [AGENTS.md](AGENTS.md).

## Known limit

T3 Code shows the widget above the reply, not below it. A fix needs a change in T3; the plan is in
[docs/widget-below-reply.md](docs/widget-below-reply.md).

## Settings

`~/.config/replyline/config.json`. Change it with `replyline config get|set|unset`. Edits apply
without a restart.

```sh
uv run replyline config set context.yellow 200000   # tokens, or a % of the model's window
uv run replyline config set context.red 250000
uv run replyline config set show.on '["phone","desktop"]'
```

## Remove

```sh
uv run replyline uninstall          # service, tailscale entry, hooks (--purge also deletes data)
```

## Develop

```sh
uv run pytest -m "not smoke"        # about 30 s, no network, no real keys
uv run pytest                       # also runs smoke tests against a copy of your T3 database
uv run ruff check . && uv run ruff format .
```
