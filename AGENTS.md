# AGENTS.md: working on Replyline

Replyline adds a read-aloud player and turn stats under T3 Code replies. A harness hook tells the
model to call `mcp__t3-code__html_render` with an iframe. The iframe loads the widget from a local
server, which Tailscale publishes over HTTPS. The full design and the hard-won facts are in
`docs/handoff.md`. Read that first.

## Setup and config: always use flags

Every interactive question has a flag. With `--yes`, or without a TTY, setup uses flags and then
defaults, or it stops and names the missing flag.

```sh
uv sync
uv run replyline setup --yes --engine kokoro --voice bm_fable --speed 1.2 \
  --kokoro-model PATH --kokoro-voices PATH --port 5188 --tailscale --service --claude --codex
uv run replyline setup --dry-run ...          # prints the changes and makes none
uv run replyline setup --machines             # TTY only: pick other machines, install in parallel
uv run replyline doctor --json
uv run replyline config get tts | config set context.red 250000 | config push HOST
uv run replyline config set-key ai-gateway --ref 'op://vault/item/field'   # or --env NAME, --stdin
uv run replyline uninstall [--purge]
```

Setup backs up every harness settings file (a timestamped copy) before it edits it. Hook entries
are ours when their command contains `replyline hook`.

## Layout

- `replyline/server.py`: the stdlib HTTP server and its endpoints (see the module docstring).
- `replyline/t3db.py`: read-only reads of T3's `statev2.sqlite`. Always use `t3db.db()`, because it closes the connection.
- `replyline/speech.py`: turns markdown into spoken text, splits sentences, builds the timing.
- `replyline/audio.py`: one Job per (thread, turn, voice). It builds HLS segments sentence by sentence.
- `replyline/tts/`: the TTS adapters.
- `replyline/widgets/`: `stats.py` and `handoff.py`.
- `replyline/widget.html`: the page. It has no build step and is read on every request.
- `replyline/hooks/`: `core.py` holds the shared logic. `claude.py` and `codex.py` are thin adapters.
- `replyline/setup/`: setup, the service, Tailscale, harness files, remote installs and doctor. Every side effect goes through `runner.py`.
  `tui.py` is the stdlib, cdb-style picker (pure `ListState`/`TextState`, tested without a terminal). `machines.py` is the install-on-other-machines screen.
- `replyline/secrets.py`: API keys and key references.

## Add a TTS adapter

1. Create `replyline/tts/<name>.py` with a subclass of `tts.Engine`. Set `name`, `label`, and `secret` if the engine needs a key.
2. Implement `synth(sentence) -> (float32 mono samples, rate)` and `voices(cfg)`.
3. Override `available(cfg)` if the engine needs something installed. Override `price(cfg)` if it is paid (USD per 1,000 characters).
4. Register it in `tts.ENGINES` as `"<name>": "replyline.tts.<name>:<Class>"`. Its settings live in `tts.<name>`. Voice ids are `<name>:<voice>`.
5. Add tests in `tests/test_tts_adapters.py`, copying the fake-HTTP pattern of the Gateway tests. **Never call a paid API in a test.** The `env` fixture blanks the key variables.

## Add a widget

1. Put the data in a pure function under `replyline/widgets/`. Use a `shape(facts)` style, as in `stats.py`, so it is easy to test.
2. Add one GET endpoint in `server.py` behind `resolve()`. The endpoint gets the code's own (thread, turn) and nothing else.
3. Draw it in `widget.html`. Keep the widget flat, with no card, background or border. Use labels only, with no explainer text.
4. Add tests next to `tests/test_widgets_stats.py`, plus a server test in `tests/test_server.py`.

## Add a harness hook

1. Create `replyline/hooks/<harness>.py` with `HARNESS`, `thread_id(event)` and `context_output(msg)`. See `claude.py` and `codex.py`.
2. Register it in `replyline/hooks/__init__.py` (`HARNESSES`, `run`) and in `replyline/setup/harness.py` (`settings_file`).
3. Add tests copying `tests/test_hooks_codex.py`, which uses `tests/hooks_support.py`.

A hook must stay silent and exit 0 in all of these cases: no thread, a surface not in `show.on`,
the server is down, or any error.

## Security rules (do not break)

- A random 10-character base62 code is the capability for exactly one (thread, turn). Do not add sequential or guessable ids.
- CORS is sent only for a valid code. T3 sandboxes the iframe, so its origin is `null`.
- Raw `thread`/`turn` parameters need the header `X-Replyline-Token`, which holds the 0600 local token.
- Actions such as `POST /handoff` and `POST /voice-settings` also need `X-Replyline: 1`. That header forces a CORS preflight, which the server never approves for other sites.
- Never trust tailnet origins. Public web pages can reach tailnet hosts through the browser.
- Keys never go in `config.json`, logs, error text or the page. Use `replyline.secrets`.
- The server binds only to `127.0.0.1`.

## Test

```sh
uv run pytest -q -m "not smoke"     # fast suite, about 20 s
uv run pytest -q                    # also smoke: reads a COPY of the real T3 DB
uv run ruff check replyline tests && uv run ruff format --check replyline tests
```

For a manual server run, use a free port and temporary directories:
`REPLYLINE_CONFIG_DIR=$(mktemp -d) REPLYLINE_CACHE_DIR=$(mktemp -d) uv run replyline serve --port N`.
