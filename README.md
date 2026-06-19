# Odysseus

![Odysseus](docs/odysseus.jpg)

Odysseus started as PewDiePie's self-hosted, local-first AI workspace, where he sought to self-host a version of the UI experience you get from ChatGPT and Claude, but private (on your own hardware with your own data). However, it is currently being refactored around a single north star: be a **librarian for an Obsidian vault**. As a Dungeon Master for me and my friends' DND campaign, I wanted to use AI to power our sessions and automate the boring stuff. The solution, in my mind, was an LLM that treats my obsidian vault (a D&D campaign wiki) as its library, studies the notes we write, generates Wikipedia-style article drafts and original artwork from our own material, and then link it all together (article <-> article, article <-> image). 

The two flagship features below -- **Lorekeeper** and **Atelier** -- *are* that vision; everything else is in service of it or is being retired. See the [design spec](docs/design-dnd-refactor.md) and the [refactor roadmap](#the-refactor-roadmap).

## Features

  - **Lorekeeper** ⚓ *flagship* -- paste a D&D session recap; the local LLM studies your Obsidian vault and drafts Wikipedia-style wiki articles (new pages, or new sections for existing ones) into the vault's `_inbox/`, with `[[wikilinks]]` back to notes that already exist.<br>　<sub>Homebrewery cleaner · entity extraction · ChromaDB + BM25 vault retrieval · house-style few-shot · read-only vault, drafts-only writes</sub>
  - **Atelier** 🎨 *planned* -- a locally trained SDXL LoRA image generator for painterly-realism D&D artwork, with a persistent character bible so it knows your party, and export-and-embed straight into vault articles.<br>　<sub>SDXL + LoRA · ComfyUI backend · character bible · prompt compiler · 8GB-VRAM-fit training</sub>
  - **Chat** -- chat with any local model or API; adding them is super simple.<br>　<sub>vLLM · llama.cpp · Ollama · OpenRouter · OpenAI · GitHub Copilot</sub>
  - **Agent** -- hand it tools and let it run the whole task itself.<br>　<sub>built on [opencode](https://github.com/anomalyco/opencode) · MCP · web · files · shell · skills · memory</sub>
  - **Deep Research** -- multi-step runs that gather, read, and synthesize sources into a nice visual report.<br>　<sub>adapted from [Tongyi DeepResearch](https://github.com/Alibaba-NLP/DeepResearch)</sub>
  - **Documents** -- YOU write the text, AI is there to assist, not the opposite.<br>　<sub>multi-tab editor · markdown · HTML · CSV · syntax highlighting · AI edits · suggestions</sub>
  - **Memory / Skills** -- Persistent memory and skills, your agent evolves over time as it better understands you and your tasks!<br>　<sub>ChromaDB · fastembed (ONNX) · vector + keyword retrieval · import/export</sub>
  - **Notes & Tasks** -- Quick notes with reminders, a todo list, and scheduled tasks the agent can act on.<br>　<sub>note pings · checklist · cron-style tasks · ntfy / browser / webhook channels</sub>
  - **Calendar** -- Local-first calendar with CalDAV sync to Radicale / Nextcloud / Apple / Fastmail.<br>　<sub>CalDAV pull · .ics import/export · per-calendar colors · agent-aware</sub>
  - **Extras** -- more to explore, happy if you give it a go!<br>　<sub>image editor · theme editor · file uploads (vision + PDF) · web search · presets · sessions · 2FA</sub>

## The Refactor Roadmap

Odysseus began as a general self-hosted AI workspace. It is being refactored to **be the best possible librarian for an Obsidian vault.** Each capability
either serves that goal or is retired. Full detail lives in [`docs/design-dnd-refactor.md`](docs/design-dnd-refactor.md); the engineering
help-wanted list is in [`ROADMAP.md`](ROADMAP.md). 

**Build phases**

- **Phase 0 — Vault foundation** *(done)* — vault settings + path validation, the
  `services/vault/` scanner, ChromaDB index + wiki map, scheduled incremental re-index,
  and a safe `_inbox/` writer that is **read-only on all existing vault content**.
- **Phase 1 — Lorekeeper MVP** *(in progress)* — Homebrewery recap cleaner, entity
  extraction + the `LoreEntity` registry, the edit planner (append-to-existing vs.
  new-article), a house-style-mimicking generator, and the drafts UI with live progress.
- **Phase 2 — Atelier serving** — a ComfyUI SDXL backend, generation into the Gallery,
  and the `Character` bible + prompt compiler (descriptors first, LoRA later).
- **Phase 3 — Training pipeline** — dataset/caption review flow, a kohya LoRA trainer run
  as a monitored background job, evaluation grids, and the `LoraModel` registry.
- **Phase 4 — Integration polish** — Lorekeeper proposing character-bible updates, portrait
  generation from article pages, and image export + auto-embed into drafts.

**Decommission track** (each its own PR, low-risk first)

- **Email assistant — being removed.** IMAP/SMTP, compose/triage, and the email MCP server
  do not serve the librarian vision and are deleted whole. (Contacts/CardDAV and the Gmail
  MCP stay — they are not the email assistant.)
- **Cookbook — to be replaced.** The model-download / hardware-fit / serve-lifecycle
  machinery is retired once the flagships no longer depend on it; local serving moves to a
  plain `llama-server` `ModelEndpoint` (Odysseus already speaks OpenAI-compatible endpoints).

**Standing refactor targets** (details in [`ROADMAP.md`](ROADMAP.md)) — `static/style.css`
cleanup, a shared `tour-core.js` helper, modal/window positioning, mobile `@media`
discoverability, and a dead-code pass for retired routes and feature flags.

## License
MIT -- see [LICENSE](LICENSE) and [ACKNOWLEDGMENTS.md](ACKNOWLEDGMENTS.md).