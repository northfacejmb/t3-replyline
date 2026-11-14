# Replyline

Read-aloud and turn widgets for [T3 Code](https://t3.codes). For T3 Code; not affiliated with ping.gg.

Each reply you send from the T3 phone app gets a small player row: play the reply aloud
(streamed as it is written), see context use, prompt-cache state, turn time and changed files.
Expand it for a full-screen transcript that highlights each word, and a `/clear` + hand-off button.

## Install

```sh
uv sync
uv run replyline setup        # interactive; every step also has flags (see AGENTS.md)
uv run replyline doctor
```

Needs T3 Code, Tailscale, ffmpeg and uv. Settings: `~/.config/replyline/config.json`.
