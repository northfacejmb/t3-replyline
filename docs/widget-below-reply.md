# Plan: show the widget below the reply

Status: not started. Replyline works today with the widget **above** the reply. This is a T3 Code
limit, not a Replyline bug. Pick this up when you want the player under the text.

## Why it is above

- `html_render` has no placement option: only `html`, `title` and `height`
  (`apps/server/src/mcp/toolkits/html/tools.ts:73-84` at upstream `origin/main` `5211acfe95`, 2026-10-28).
- Web and mobile draw the frame **where the tool call falls in the turn** (`session-logic.ts:697-711`,
  `MessagesTimeline.logic.ts:1923-1930`, `apps/mobile/src/lib/threadActivity.ts:2248-2262`).
- A turn cannot end on a tool call: the harness demands one more message after it. That message is
  the final reply, so the frame always lands above it.

## What we tried (2026-11-14, on a phone)

| Try | Result |
| --- | --- |
| Call `html_render` as the last action | The harness rejects an empty ending ("no visible output") and forces another message. The frame is above it. |
| Reply text, then widget, then a closing message that is only U+200B (zero-width space) | The harness accepts it, it shows nothing, and the widget sits at the bottom. **But** T3 mobile folds every message except the last into "Worked for…", so the real reply is hidden in the fold. Not usable. |
| Reply text, widget, then a visible "·" | Same fold problem. |

Do not retry these. They cost a full extra model call each.

## The fix: an upstream option

Add an optional `placement: "afterReply"` to `html_render` (default unchanged), so T3 draws the frame
after the run's final assistant message.

Files, rough size 60–120 lines plus tests:

- the tool schema and the shared `htmlRender` type
- `MessagesTimeline.logic.ts`: move such rows after the run's final message. Web already moves rows
  like this for thread summaries (`attachCreatedThreadSummaries`, ~`:2132-2177`).
- `threadActivity.ts` (mobile, ~`:1143-1300`): same move; the fold must keep excluding `html-render`.
- the tool description, which today tells the model to render "above your final reply".

Open questions to check against the code first:

- How the server orders items inside one turn.
- That a Claude or Codex turn that ends on a tool result creates no empty assistant message.

## Steps

1. Update the T3 clone (`~/code/github/t3code`) and branch from `origin/main`.
2. Write the change and tests in the three places above. Check web, desktop and mobile.
3. Open an issue or PR upstream.
4. When T3 ships it: change the hook text in `replyline/hooks/core.py` to pass `placement`, bump the
   minimum T3 version in the README, and add a test to `tests/test_hooks_core.py`.
