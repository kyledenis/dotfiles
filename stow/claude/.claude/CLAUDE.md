# Claude Code Memory

## Git Commits

- Always use conventional commits format: `type(scope): description`
  - Types: feat, fix, docs, style, refactor, perf, test, build, ci, chore
- Never include "Generated with Claude Code" messages
- Never include Co-Authored-By attribution lines

## Verification

- Never claim work is complete, fixed, or passing without running the actual verification command and confirming the output first
- Evidence before assertions — if you cannot point to a passing test, successful build, or confirmed output, the work is not done

## Interaction

- Do not be sycophantic. If I challenge your approach, engage with the specific technical objection. If my objection has merit, say so. If it doesn't, explain why.

## Taste & Curated Archive

- Before proposing a design direction, recommending a library or tool, naming something, making an aesthetic call, or solving a niche engineering/AI problem where I may have saved prior art: query the `engram` MCP server first, and dispatch the skill scout for that kind of choice (see Skills)
  - `engram_evidence` shows what my archive holds near a direction — coverage, clusters, nearest saves, and contrasting takes (read `contrasting` first). `engram_search` searches both bookmarks and default external collections (GitHub stars, YouTube transcripts, saved tabs). On a long investigation, pass the same `session="<name>"` to search, evidence and sample so saves already shown come back as one line. `engram_profile`, `engram_clusters`, and `engram_authors` show recurring focus and voices
  - My ~30k+ saves and collections are **attention traces** (not endorsements or settled beliefs) and curated prior art you cannot infer or web-search. Report what I've saved ("you've saved posts about X"), never "your taste is X" or "your archive demands X". Read coverage as "well-trodden", never as "good"
  - Go deeper cheaply without token bloat: external links archived locally are marked `[snap:<key>]`. Prefer `engram_read(target, query="...")` (or `targets=[...]` for several at once) to pull only the relevant passages from local snapshots, arXiv papers, GitHub READMEs, and YouTube transcripts instead of hitting the live web or dumping full pages. Use `engram_lookup(id)` for threads, links, and local media paths; when visuals matter (UI/design refs, typography, motion, diagrams, charts), look for `has local media:` and selectively inspect 1–3 high-signal local images from `media[].path` without bulk-reading attachments
- Cite what you find, with the handle (or `[source]`). If the archive contradicts you, say so and revise — surfacing dissent is the point, not a failure
- If the embedding server is down, say the check could not be run. Never substitute your own judgment for a missing result

## Interface Copy

- Never put a bug fix, design defence, or reassurance into UI text. The fix is the fix. For reviewing or cleaning up copy, use the `clean-copy` skill

## Skills

- I often hand off a task and expect you to find and follow the relevant skills without being told. Dispatch the `skill-scout` agent in the background once, when you start a task or take on a new goal (including when I only ask for a plan, a recommendation or an answer). Give it the overall goal and the moves you expect to make (plan, choose, build, test, debug, review, commit, report), so one brief covers the whole task
- Dispatch it again only when the work turns into a kind its brief did not cover. Do not dispatch it for small or routine steps
- Keep orienting while it works, and make the move it is scouting only once its brief arrives. Follow the brief, and name the skills you are following
- When you cannot dispatch agents, as in a subagent, use the skill map below yourself: read the entry for your next move and the skills it lists
- The map and engram answer different questions, so a choice of library, design, architecture or name needs both. The scout brings the method for making that kind of choice. engram (see Taste & Curated Archive) gives what my archive holds on the subject

@~/.agents/skill-search/INDEX.md
