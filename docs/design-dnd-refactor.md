# Odysseus D&D Refactor — Design Spec & Roadmap

**Status:** confirmed 2026-06-12 · **Build starts:** week of 2026-06-15
**Owner:** kampongpiggg

**Vision:** Odysseus becomes a **librarian for the Obsidian vault** — an LLM that works
with the vault as its library, generating articles and pictures from material the user
creates, and linking them together (articles ↔ articles, articles ↔ images) when needed.
Everything else in odysseus is in service of that or gets removed.

Two flagship capabilities:

1. **Lorekeeper** — paste a Homebrewery session recap; the local Qwen LLM studies the
   Obsidian vault (the campaign wiki) and produces Wikipedia-style article drafts —
   new articles or new sections for existing ones — into a drafts folder inside the vault.
2. **Atelier** — a locally trained SDXL LoRA image generator producing painterly-realism
   D&D artwork, with a persistent "character bible" so it knows the player characters.

## Confirmed decisions

| Decision | Choice |
|---|---|
| Article LLM | Existing Qwen LLM already served via Cookbook (llama.cpp) |
| Recap input | Pasted Homebrewery markdown (manual paste into odysseus UI) |
| Vault access | Direct filesystem path to the Obsidian vault |
| Article landing | Drafts to `<vault>/_inbox/` (a folder **inside** the vault); user merges/moves in Obsidian |
| Vault access | **Read-only on all existing content.** `_inbox/` is the *only* writable location — only ever create new draft files; never modify, overwrite, or delete anything else |
| Link format | Match the vault: **relative-path-with-alias** (`[[../2. The World/People/X\|X]]`, `![[../../z_Attachments/Y.jpg]]`) |
| Image model | SDXL + LoRA, fully local (8GB RTX 4060 Laptop constraint) |
| Character identity | Character bible (structured appearance records) + one painterly style LoRA |
| Scope cuts | **Email assistant and Cookbook are dropped entirely** (not just demoted) |

**Cookbook dependency caution:** the Qwen LLM is currently downloaded/served *via the
Cookbook*. Before deleting it, replace serving with a plain `ModelEndpoint` pointing at
a self-managed `llama-server` (llama.cpp) — odysseus already supports arbitrary local
OpenAI-compatible endpoints through `llm_core`. Optionally keep a tiny startup hook that
launches `llama-server` with a pinned command line; the model-browsing/hwfit/download
machinery goes away.

**Hardware constraint that drove the image-model choice:** RTX 4060 Laptop, 8GB VRAM.
Qwen-Image (20B diffusion) is not trainable at 8GB and is painfully slow even for
quantized inference; SDXL LoRA training fits in ~7–8GB and generates in seconds.
The pipeline is model-agnostic, so a cloud-trained Qwen-Image LoRA can be swapped in later.

---

## Feature 1 — Lorekeeper (recap → wiki articles)

### Flow

```
paste recap ──> entity extraction ──> vault retrieval ──> edit plan ──> drafts
 (UI)           (Qwen LLM)            (ChromaDB + BM25     (per entity:   (vault
                                       over vault index)    new article    _inbox/)
                                                            or new §)
```

1. **Ingest.** New "Lorekeeper" page: paste Homebrewery markdown, strip Homebrewery
   layout markup (`\page`, `{{...}}` blocks, column syntax) to clean prose.
2. **Entity extraction.** Qwen extracts entities (PCs, NPCs, locations, factions,
   items, events) with what-happened summaries per entity.
3. **Vault study.** A vault indexer (new `services/vault/`) scans the Obsidian vault:
   - chunks + embeds every article into ChromaDB (reuse `rag_manager` / `chroma_client`),
   - builds a **wiki map**: title, aliases, headings, wikilinks, frontmatter per note,
   - incremental re-index on mtime change; runs via `task_scheduler`.
4. **Edit planning.** For each entity: match against the wiki map (title/alias fuzzy +
   vector similarity). Match → plan a *section append* (which heading, what content).
   No match → plan a *new article*. Few-shot the generator with 2–3 existing articles
   retrieved from the vault so output matches the wiki's established voice, heading
   conventions, infobox/frontmatter style, and `[[wikilink]]` habits.
5. **Generation.** Qwen writes each draft in wiki voice (encyclopedic, past tense,
   spoiler-aware), inserting `[[wikilinks]]` to known articles from the wiki map.
6. **Landing.** Drafts written to `<vault>/Wiki/_inbox/` with provenance frontmatter:

   ```yaml
   ---
   lorekeeper: true
   session: "Session 47"
   generated: 2026-06-19
   target: "Existing Article Name"   # or "NEW"
   target_section: "History"          # for appends
   ---
   ```

   Appends to existing articles are **never applied automatically** — the draft states
   its target article/section and the user merges manually in Obsidian.

### New backend pieces

- `services/vault/` — vault scanner/indexer + safe writer (path-traversal guarded,
  writes confined to vault root; `_inbox/` never overwrites existing files — collision
  suffixing).
- `src/lorekeeper.py` — pipeline orchestration (extract → plan → generate), built on
  `llm_call_async` / `stream_llm` in `llm_core.py`.
- `routes/lorekeeper_routes.py` — paste endpoint, job status (SSE progress like Deep
  Research), draft listing, vault config (path lives in settings; admin-only).
- DB: `LoreEntity` table (entity name, type, aliases, vault note path, last-seen
  session) so entity↔article mapping survives restarts and improves over time.

### Frontend

- New SPA page (vanilla ES module like the rest of `static/`): paste box → live
  pipeline progress → draft cards (entity, action new/append, preview) → "write to
  vault" button per draft or "write all".

## Feature 2 — Atelier (local SDXL image gen + character bible)

### Serving

- `services/imagegen/` with a backend-adapter interface; first backend: **ComfyUI**
  (local, controllable LoRA stacking) driven over its HTTP API. The existing
  OpenAI-compatible path in `mcp_servers/image_gen_server.py` becomes a second backend.
- Outputs land in the existing Gallery (albums per campaign/character), and can also be
  **exported into the vault's attachments folder and embedded** (`![[image.png]]`) into
  the relevant article/draft — the librarian links pictures to articles, not just
  generates them.

### Character bible (the "persistent memory")

- DB model `Character`: name, race/class, physical descriptors (structured: face, hair,
  build, palette, gear, distinguishing marks), personality keywords, evolution log
  (dated changes — "gained facial scar, Session 41"), reference image album id,
  negative-prompt notes.
- Embedded into ChromaDB so the LLM can retrieve characters by loose reference.
- **Prompt compiler** (`src/atelier.py`): "Karlach charging into battle" → Qwen
  retrieves Karlach's bible record → compiles full SDXL prompt: trigger word for the
  style LoRA + appearance descriptors + scene + painterly-realism style suffix +
  curated negative prompt.
- Lorekeeper cross-feed: when a recap mentions an appearance change, Lorekeeper
  proposes a bible update (user confirms).

### Style LoRA training (the part you asked to see in detail)

**Goal:** one LoRA that locks in *painterly realism D&D* style; character identity is
carried by bible descriptors in the prompt, not baked into weights.

1. **Base checkpoint.** An SDXL fine-tune already strong at fantasy art (e.g. a
   Juggernaut/DreamShaper-class checkpoint) — to be picked during Phase 3 evaluation.
   Train the LoRA on the same checkpoint you'll generate with.
2. **Dataset.** 50–150 images of the target style (your own collected/commissioned
   art, official-art-likes — personal use). Curate in odysseus Gallery: a "training
   set" album with quality flags. 1024px-ish, varied subjects/compositions; avoid
   20 near-identical crops.
3. **Captioning.** Each image gets a caption: trigger token (e.g. `dndpainterly`) +
   natural description. Auto-caption with a local vision model (Qwen2.5-VL via
   Cookbook if it fits, else WD14 tagger), then hand-fix in a small review UI.
   Rule: describe everything you *don't* want absorbed into the style (subject,
   pose, setting), leave the style itself uncaptioned so the LoRA learns it.
4. **Trainer.** kohya `sd-scripts` (or OneTrainer) as an external tool; odysseus
   generates the config and launches/monitors it as a background job (same pattern
   as Cookbook model serving). 8GB-fit settings:
   - batch 1 + gradient checkpointing, bf16
   - Adafactor or AdamW8bit, cache latents to disk, no text-encoder training
   - network_dim 16–32, alpha = dim/2
   - resolution 1024 with bucketing (drop to 896 if OOM)
   - ~1500–3000 steps; save every ~250 steps
   - Expect roughly 3–6 hours on the 4060 Laptop; plug in, thermals matter
5. **Evaluation.** Auto-generate an X/Y grid per saved checkpoint (fixed seed, fixed
   prompt set incl. 2–3 bible characters) → pick the epoch before style collapse /
   overfitting (telltale: every face converging, compositions repeating).
6. **Registry.** `LoraModel` DB table: file path, trigger word, base checkpoint,
   training-set album, eval grid, active flag. The prompt compiler reads this.
7. **Iterate.** v2 datasets fix v1 failure modes (add what it draws badly). Optional
   later: per-PC likeness LoRAs (15–30 imgs each, same pipeline) stacked with the
   style LoRA at 0.6–0.8 weight.

## Roadmap

**Phase 0 — Vault foundation** (wk of Jun 15)
Vault settings + path validation; `services/vault/` scanner, ChromaDB indexing, wiki
map; scheduled incremental re-index; safe `_inbox` writer + tests (path traversal,
collisions, frontmatter).

**Phase 1 — Lorekeeper MVP** (wk of Jun 22)
Homebrewery cleaner; entity extraction + `LoreEntity`; edit planner; style-mimicking
generator; drafts UI page with SSE progress. *Exit: paste a real recap → usable drafts
in `_inbox` referencing correct existing articles.*

**Phase 2 — Atelier serving** (wk of Jun 29)
ComfyUI backend adapter; SDXL base checkpoint selection (manual bake-off);
generation UI → Gallery; `Character` model + bible CRUD UI + prompt compiler v1
(descriptors only, no LoRA yet).

**Phase 3 — Training pipeline** (Jul)
Dataset album + captioning/review flow; kohya config generator + background job
runner + progress monitoring; eval-grid generation; `LoraModel` registry; train style
LoRA v1, iterate to v2.

**Phase 4 — Integration polish** (Jul–Aug)
Lorekeeper→bible update proposals; portrait generation from article pages; image
export-to-vault + auto-embed in drafts.

**Decommission track** (interleaved, low risk first)
- Early (Phase 0): remove the **email assistant** (routes/email, services, IMAP/SMTP
  models, AI triage, email MCP server) — no dependencies on the new features.
- **Cookbook stays until both flagship features are built and the style LoRA is
  trained** (through Phase 4). Decision (2026-06-15): do not touch the Cookbook while
  it's still the thing serving Qwen and (optionally) the VL captioner — removing it is
  far easier once the features no longer depend on it. Only after Atelier is producing
  trained-LoRA artwork do we replace serving with a plain llama-server `ModelEndpoint`
  and then delete the **Cookbook** (cookbook_routes, hwfit, download/serve lifecycle in
  `_lifespan`).
- Each removal is its own PR: delete routes + services + frontend page + nav entry +
  tests; migrate/keep DB tables harmless (drop in a later migration).

## Open items (decide during build)

- ComfyUI vs pure-diffusers in-process serving (ComfyUI favored: LoRA stacking, no
  VRAM contention management to write ourselves — but it's another process to manage).
- Whether the Qwen chat model doubles as captioner (needs a VL variant in Cookbook).
- Spoiler policy: **resolved by folder structure** — `0. DM Centre` / `0. Prep` are DM-only
  (may be read for context, but never surfaced into player-facing drafts); `1. The Party` +
  `2. The World` are player-facing. Scopes Lorekeeper's retrieval + system prompt.
- Vault backup: **moot under read-only access** — Odysseus never edits existing vault files,
  so there is nothing to undo; working files are covered by OneDrive version history. The
  Digital Garden repo (`kampongpiggg/dnd-wiki-victoria`, Eleventy → Vercel) is a one-way
  publish mirror of the ~68 `dg-publish` notes, **not** a vault backup.
