# Handoff: build Replyline (T3 Code reply widget)

Source thread: T3 thread 3d547084-ba50-4f45-b440-4b170602133c ("T3 Code on my phone…"), 2026-11-14.
Jeremy approved the plan below ("Build it"). You orchestrate: do the skeleton + renames yourself, then run sub-agents in worktrees, merge, switch the live Mac setup over, ask Jeremy to verify on his phone.

## What exists today (working prototype — the reference implementation)
All live on Jeremy's Mac, NOT in any repo yet:
- `~/.claude/scripts/say-server.py` — the server (stdlib http.server). Reads T3's DB read-only (`~/.t3/userdata/statev2.sqlite`), Kokoro TTS via `~/sidekick-pair/main.py` (imports `voice._get_kokoro`, `clean_for_speech`, `_chunk_for_speech`, `KOKORO_VOICE/SPEED`), HLS streaming (per-sentence synthesis → ≤6 s MPEG-TS segments, ffprobe-measured durations), sentence timeline, `/stats.json`, `/timing.json`, `/latest.json`, `/handoff(.json)`, short random codes, local token, CORS only for valid codes. Config read per request from `~/.config/t3-widgets/config.json`.
- `~/.claude/scripts/say-player.html` — the widget page (read per request; `__QS__`/`__CFG__` placeholders). Inline row + full-screen mode (frame height > 200).
- `~/.claude/hooks/say-button.sh` — actually Python. UserPromptSubmit (`prompt`) + Stop (`stop`) hook registered in `~/.claude/settings.json` (backup: `~/.claude/settings.json.bak-say-20261114`).
- launchd: `~/Library/LaunchAgents/is.rebar.say-server.plist` (port 5188, KeepAlive). Tailscale: `tailscale serve --bg --https=5188 http://127.0.0.1:5188`.
- Data: `~/Library/Caches/say-server/` (segments, `codes.jsonl`), `~/.config/t3-widgets/{config.json,local-token}`. Log `/tmp/say-server.log`.
- Port 5188 is claimed via `~/.claude/scripts/claim-port.sh`.
Read these three files first; they are the spec for behavior.

## Hard-won facts (don't rediscover)
- T3 shows a rendered page ONLY when the model calls `mcp__t3-code__html_render` in its turn (mobile reads tool items: `apps/mobile/src/lib/threadActivity.ts`). T3 has no message hooks. So each harness needs a hook that injects the instruction. A DB watcher adds nothing. A static tag can't identify the turn: the phone strips the iframe Referer to origin (tested).
- html_render always shows ABOVE the model's final message; text before tool calls is folded into "Worked for…". Min frame height 80. T3 overlays its expand button at top-right (right 6px, top 6px, 28px). Keep the widget flat: no background/border/card (Jeremy rejected it).
- T3 sandboxes the iframe (origin "null"): widget fetches need `Access-Control-Allow-Origin` — sent only for valid random codes.
- Mobile web view: iOS, plays HLS natively. Desktop (Electron) has no HLS → falls back to whole-file `/say`.
- Outer tag uses `@media(min-height:99px){iframe{position:fixed;inset:0;height:100%}}` for full screen; html_render rejects `vh` units.
- DB: messages `orchestration_v2_projection_messages` (payload `creationSource` mobile|web|server, `createdBy` user|agent — CLI-sent = agent), runs `..._runs` (status, requested/completed), token usage `..._provider_turns` (node_id = `node:run:<urlencoded run_id>:root`, payload.tokenUsage), changed files `..._checkpoints` payload.files [{path,kind,additions,deletions}], thread info `..._threads` (projectId, modelSelection, worktreePath, title). Thread ids may contain `:`/`%3A` → always urlencode.
- `sqlite3`'s `with conn:` does NOT close → fd leak crashed the server once. Use a closing context manager.
- `/clear` via `t3 thread send <thread> /clear --wait` resets a Claude session in place (tested: code word forgotten). Then `t3 thread send <thread> -` with the hand-off text. Non-Claude providers → `t3 thread start` a new thread.
- `t3` CLI: `~/.t3/bin/t3` (`thread start|send|show|list`). T3 source clone: `~/code/github/t3code` (`origin/main`).
- Security model: random 10-char base62 codes are the capability; raw thread/turn params need header `X-T3W-Token` (local token file 0600); `/handoff` POST needs header `X-T3W: 1`; legacy sequential codes read-only. Public web pages CAN reach tailnet hosts via the browser — never trust tailnet origin.

## Approved plan (build exactly this)
Name: **Replyline**. Command `replyline`, repo `t3-replyline` (private, Jeremy's GitHub account, local first; do not publish). README: "for T3 Code, not affiliated with ping.gg". T3-only (no terminal mode). Settings dir `~/.config/replyline`, cache `~/Library/Caches/replyline` (Linux: XDG), models `~/.local/share/replyline`.
1. Skeleton + renames (you, first): repo at `~/code/github/t3-replyline`; port the prototype into modules: t3 db reads, audio (jobs/HLS/timing), tts adapters, widgets (stats, handoff), http+security, config, secrets. Widget page → `replyline/widget.html`. Keep behavior identical; keep live setup running until switch-over.
2. Widgets (keep all current behavior): read-aloud (stream, ±15s, speed, resume, pause on new message in thread, ✕ stops), full-screen transcript (word highlight, tap word to seek, pinch zoom, text dims only while playing), context ring in k with configurable thresholds (Jeremy: yellow 200000, red 250000; default 60%/80%), cache (hidden `showAfterMin` 15, 🥱 at `yawnMin` 10, 💤 cold; latest turn only), turn duration, files (Lucide "files" icon, +/−), `/clear` + hand off (full screen only, preview, double-tap confirm; Lucide eraser + `/clear` code label), show on phone/desktop setting.
3. TTS adapters: Kokoro (default), Piper, macOS `say`, OpenAI-compatible `/v1/audio/speech`, Command (stdin text → WAV). Interface: sentence → (samples, rate).
4. Keys: OS keychain (`keyring`) → 0600 `secrets.json` fallback; refs `env:`, `op://`, `cmd:`; masked entry + test call; never in config/logs/page.
5. Hooks: one shared hook core + thin adapters for Claude (`~/.claude/settings.json`) and Codex (`~/.codex/hooks.json`, events UserPromptSubmit/Stop exist). Prompt match against DB (retry ≤1.5 s), silent when server down. Other harnesses = later PRs.
6. CLI/TUI: `setup`, `config` (get/set/push), `uninstall`, `doctor --json`. Every step has flags for non-interactive agent use; no TTY → defaults or clear error; `--key-ref`/`--key-env`. Tailscale mode only. launchd (mac) / systemd user unit (Linux). Back up harness settings before editing. Multi-machine: list T3-linked environments + Tailscale peers, install over SSH, `config push` over SSH on change (no sync daemon); keys copied only if opted in.
7. AGENTS.md: setup/config via flags; how to add a widget, a TTS adapter, a harness hook (interfaces + tests to copy); security rules not to break; how to test.
8. Security as today; drop legacy sequential codes in the new repo.
9. Tests: pytest units (text cleanup, codes/security, timing, hand-off text, stats, CLI flags) + smoke test against a COPY of statev2.sqlite + Codex hook test on a throwaway thread.
10. Switch-over: point launchd/tailscale/hooks at the repo, remove old `say-*` files + old hook entries + `is.rebar.say-server`, verify with Jeremy on phone.
Dependencies: system T3, Tailscale, ffmpeg, uv (installed). Python: numpy, soundfile, keyring, questionary, kokoro-onnx(+onnxruntime), optional piper-tts, pytest. Server/hooks/page stdlib/no-build. On this Mac reuse existing Kokoro model files from `~/sidekick-pair` (kokoro-v1.0.onnx, voices-v1.0.bin) instead of downloading. Voice `bm_fable`, speed 1.2.
Out of scope: T3 Connect mode, publishing, more harnesses, paid TTS adapters (Google/ElevenLabs/Azure), terminal support.

## Execution
- Sub-agents in worktrees (`delegate_task` with `isolation: "worktree"` per Jeremy's CLAUDE.md), one area each: A TTS+keys (opus), B CLI/TUI+service+multi-machine (opus), C hook core + Codex adapter (sonnet), D tests (sonnet). Set model on every spawn.
- Commit on a feature branch, never main. Jeremy's CLAUDE.md: Code style, ask before global installs, no real paid-API keys in tests, fallow hooks.
- Widget/hook keep working during the build: the current hook in `~/.claude/settings.json` still injects the old tag; don't break it until switch-over.
- Phone-turn rule in this thread: the hook asks the model to call html_render before the final reply; follow it.

## Open / next
- Delete throwaway T3 thread "clear test (delete me)" (Jeremy, in app).
- Offered but not done: audit other tailnet-served ports (5173–5179, 7844) for the same CSRF exposure.

## Suggested skills
commit, pr-workflow (when it's time for a PR on the private repo), bug-fix (for regressions), skill-creator not needed.

## Added scope (2026-11-14, from Jeremy, after the skeleton)
Owner: agent A (TTS + keys + widget UI), except item 4 (agent C).
1. **Vercel AI Gateway TTS adapter** (was out of scope). Reference: `gemini_tts()` / `gateway_key()` in `~/.claude/scripts/say-server.py`. POST `https://ai-gateway.vercel.sh/v4/ai/speech-model`; headers `ai-gateway-protocol-version: 0.0.1`, `ai-speech-model-specification-version: 4`, `ai-model-id: <model>`, `Authorization: Bearer <key>`; body `{text, voice, instructions, outputFormat:"wav"}`; response `{audio: base64}`; cost in `providerMetadata.gateway.cost`. Key: env `VERCEL_AI_GATEWAY_KEY` / `AI_GATEWAY_API_KEY`, else a key reference in Replyline secrets. Never hard-code the jev-zone path in the shipped code (that is only Jeremy's local source). Default model `google/gemini-3.8-flash-tts`, measured ≈ $0.016 per 1,000 chars.
2. **Full-screen voice picker + tester**: browse every voice from the installed adapters (Kokoro voices, Gemini voices, …), tap to hear a short sample (samples cached, so each costs once), star favorites, set one default. Saved in config. Make it nice and easy.
3. **Voice chips**: small widget with more than one favorite → tapping play first shows the favorites as chips (current/default highlighted); tapping one plays in that voice. ✕ stops and resets, so the next play asks again and resumes the position. Full screen shows the favorites as chips too. Reference: `pickVoice`/`voices` in `~/.claude/scripts/say-player.html` (the prototype gained this after the skeleton port). Jeremy's favorites today: Kokoro `bm_fable`; Gemini `Achird`, `Orus`, `Puck`. Audio cache key = reply + voice.
4. **Fresh context for hand-off**: T3's `t3_thread_send` MCP tool has `freshContext` (new provider session, like /clear). Checked 2026-11-14: upstream T3 main (2eb8829) has it only in the WebSocket command `message.dispatch` / `thread.turn.start` (`packages/client-runtime/src/operations/commands.ts`), gated by the server capability `freshContext`. `t3 thread send` has no flag for it (`apps/server/src/cli/thread.ts`: only `--wait`, `--json`). So: feature-detect a fresh-context flag in `t3 thread send --help` and use it for every provider when present; otherwise keep today's behavior (Claude: literal /clear; others: new thread). Adding the CLI flag is a T3 change, outside this repo.

## Status (2026-11-14, orchestrator)
- Built on branch `feat/replyline`: the skeleton plus agents A (TTS, keys, voices UI), B (CLI, setup, service), C (hook core, Codex, fresh-context detection) and D (tests), merged and reconciled. 313 tests pass, including smoke.
- Switch-over done on Jeremy's Mac: service `is.rebar.replyline` on port 5188, the same Tailscale URL, Claude and Codex hooks from the repo venv. The old random codes were migrated, so earlier widgets keep working. The old prototype files and plist are in `~/.claude/backups/say-server-20261114/`.
- Open: Codex in T3 lacks `AI_GATEWAY_API_KEY` (Jeremy decides); Codex may ask to trust the new hooks (`/hooks`); `t3 thread send` has no fresh-context flag yet; throwaway threads "clear test (delete me)" and "replyline hook test (delete me)" (`mcp:46fc964e-c82c-440b-870f-5a63d4ff94d8`) to delete; Piper untested against the real package.
