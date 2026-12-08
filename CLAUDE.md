# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A template-locked OCR system for 靈鷲山's paper donation/registration forms (法會捐款表): the 水陸空大法會
「內壇樂捐表」 it started with, plus 水陸先修 認捐表, 清明 認捐表 and others, across many 法會 per year
(20+), each with one or more printed form variants. New forms are added as templates through the web
app's template editor, with no code change. It is **not** general-purpose OCR: an image that
doesn't match a registered template's printed table structure (and, where set, its identity
regions) is rejected outright, never guessed at.

Two layers on top of the same core:
- `src/` — the original CLI pipeline (calibration, alignment, local OvisOCR2 inference). Depends on
  torch.
- `app/` — a FastAPI web app wrapping `src/` with a job queue, dual engines (local/cloud/hybrid),
  masking, review UI, CSV/JSON export, and 4-metric evaluation. Cloud-only deployments don't need
  torch or model weights at all (`app/engines/local_engine.py` imports torch lazily on first use).

Read `README.md` for the full design rationale (why table-line alignment instead of feature
matching, why field types restrict legal character sets, the multi-signal cross-validation scheme).
It's in Chinese but is the primary design doc — don't duplicate it here, read it when you need the
"why".

## Commands

Everything below assumes `source .venv/bin/activate` and running from the repo root (scripts under
`src/` use bare imports like `from align import ...` and relative paths like `template/...`, so they
need `PYTHONPATH=src` and must be invoked from the project root, not from inside `src/`).

Environment setup is split because the local (torch) and cloud (no torch) paths have very different
dependency footprints — see `README.md` for the exact per-version install subsets. Full install:
`pip install -r requirements.txt`. Model weights (1.7GB, Apple Silicon / MPS only — no CUDA path):
```
python -c "from huggingface_hub import snapshot_download; snapshot_download('ATH-MaaS/OvisOCR2', local_dir='models/OvisOCR2')"
```

CLI pipeline (legacy, from the single-form era: 內壇樂捐表 only; `src/run.py` defaults to
`template/neitan_renew_v1.json`, now retired in the app; `neitan_v1.json` survives only as
`neitan_v1.json.legacy`). For anything else, use the web app:
```bash
PYTHONPATH=src python src/calibrate.py     # blank-form calibration → template/neitan_v1.json (old layout)
PYTHONPATH=src python src/run.py           # recognize 待識別資料/*.png → out/result.json
PYTHONPATH=src python src/review.py        # → out/review.html manual review page
PYTHONPATH=src python src/compare.py       # → out/compare/*.png comparison images
PYTHONPATH=src python tests/score.py       # score against tests/gt.json (not in repo — see below)
```

Web app (auto-discovers every `template/*.json`; each batch picks one 法會 and only its templates are tried):
```bash
python -m app --engine local   # needs torch + models/OvisOCR2
python -m app --engine cloud   # needs .env OPENROUTER_API_KEY, no torch needed
python -m app --engine both --open   # both engines + a "hybrid" engine, opens browser
```
`.claude/launch.json` has matching debug configs (`app-both` :8765, `app-local` :8766, `app-cloud`
:8767).

No pytest/lint config exists in this repo — testing is two purpose-built scripts, not a test suite:
- `tests/score.py` — scores `out/result.json` against `tests/gt.json` (hand-labeled ground truth).
  Exits non-zero if any *silent error* exists (wrong value that wasn't flagged for review) — that's
  the metric that matters here, not raw accuracy. **`tests/gt.json` and the sample scans under
  `待識別資料/` are gitignored** (real names/ID numbers) and won't exist in a fresh checkout, so this
  can't run out of the box; you'd need to supply your own samples + ground truth in that format.
- `tests/fake_docai.py <port>` — the same idea for the Document AI engine: returns a fixed grid of fake
  characters (doesn't read the image). Start the app with `DOCAI_ACCESS_TOKEN=test
  OCR_DOCAI_BASE_URL=http://127.0.0.1:8798/v1`; a `docai_processor` setting containing `err401` /
  `err429` / `err500` / `err400` triggers that error.
- `tests/fake_openrouter.py <port>` — a fake OpenRouter server for exercising the cloud engine's
  HTTP/JSON/usage/error paths without a real API key: `python tests/fake_openrouter.py 8799`, then
  point the app at it with `OPENROUTER_BASE_URL=http://127.0.0.1:8799/api/v1` (auth token is
  `sk-test...`).

New-form calibration tools (see README's "換新表單怎麼做" for the full walkthrough):
```bash
python src/roi_picker.py 待識別資料/新表.png --mode point   # click table L/R/top/bottom → prints AX0/AX1/AY0/AY1
python src/roi_picker.py 待識別資料/新表.png --mode box     # drag-select fields → prints PX = {...}
python src/roi_probe.py                                     # visual sanity check of ROI boxes
```
`src/calibrate_renewal.py` is a second worked example of a calibration script (for a differently
laid-out version of the same form) — useful as a template when adding another form variant, since
`roi_picker.py`'s box/point modes need an interactive display and can't be driven headlessly.

## Architecture

### Template-locked alignment, not feature matching

`template/*.json` — one file per printed form variant, tagged with its 法會 (`event`). One 法會 can
have several variants (e.g. 2025 先修三 has the regular A form and a separate 緬甸地震 B form), and a
fix to a published variant is a new version file (`_v2`, `_v3`) that supersedes the old one.
Each defines an `anchor` (table aspect ratio + normalized row positions) and `rois` (field boxes in
`u,v` coordinates normalized to the table's own left/right edges and top/bottom-of-amount-row, not
absolute pixels). Field semantics (`key` names, `type`, `label`) stay stable across templates:
the same field uses the same key on every form (see "Key naming" below); only coordinates differ.

`src/align.py` finds the printed table's horizontal/vertical rule lines via morphological line
detection (not corner/feature detection), deskews small rotation first, snaps the template's
expected row positions to detected lines via least-squares, and raises `AlignError` (caught upstream
as a hard reject, never a fallback guess) if fewer than 3 rows snap within tolerance, if the table
width ratio is implausible, or if the vertical scale ratio falls outside `[0.75, 1.25]`. Because the
`u,v` system is normalized to the table's own measured width/height, alignment is scale/DPI
invariant by construction — but it assumes a roughly flat, non-perspective-distorted capture; oblique
phone photos with a curved/warped page edge will fail line detection regardless of template
calibration (this is a capture-quality problem, not a template problem — see the "避免手機斜拍"
guidance in error messages).

`app/formtpl.py` loads every `template/*.json` at startup; `app/imaging.align_any()` tries the
candidates and only rejects if *all* fail. Adding a new form variant is just dropping in a new template
JSON — no code change needed on the app side.

**One 法會 per batch.** Every new job must name its 法會 (`template: "event:<key>"`, or a single
template id); there's no "try every template" mode any more (`server._resolve_templates`). The key
comes from the template's `event` {type, year, session}, normalized by `formtpl.normalize_event`
(session "3" / "第3場" → "第三場") so one 法會 doesn't split into two picker entries. Active templates
without an event can't be selected; `PUT /api/templates/{id}/event` sets it — the one in-place edit
allowed on a published template, since it changes which batches can pick it, not alignment (logged in
`event_history`). Publishing requires an event. When a page fails every template of the batch, the runner tries
the other active templates (`Runner._other_event`, original image only) and, if one fits, rejects with
"looks like 法會 X" and sets `rec.other_event` — it never recognizes the page with that template. Jobs
created before this have empty `template_ids` and still try all active templates; rerunning one infers
its 法會 from the templates its OK records matched (`_rerun_sel`).

**Identity regions.** With 20+ 法會 a year sharing near-identical grids, row lines alone can't tell
forms apart (the 2025 先修三 aligned to the 2026 先修 B template at 19/24 rows). A template may carry
`identity`: printed header regions (`u1..v2`, `text`, a base64 grayscale `patch` captured from the
reference image, `ppu`), checked at the end of `align()` by normalized cross-correlation
(`identity_min`, default 0.6). The search window (`IDENTITY_SEARCH`, 0.06 × 0.10 table widths) is wide
because headers and tables are printed in separate passes and drift between print runs. Pick
high-contrast black printed text: colored text on a banner washes out in grayscale photocopies.

**Template editor (`app/tpledit.py` + `/api/tpl-drafts*`; UI `app/static/tpleditor.js`, route `#/templates`).**
Draft → calibrate → collision test → publish. Published templates are never edited in place: a new version supersedes the old one, which
only gets `status: "retired"` (still loaded so old records' review pages resolve, but excluded from
auto-detect and new jobs). Deleting a published template (`DELETE /api/templates/{id}`) is a soft delete:
`status: "deleted"` keeps the file for old records' review pages but excludes it from batches, `_other_event`, the
collision test, `catalog()` and key-name learning; deleting a version that superseded another reactivates the
predecessor, and `POST …/restore` reverses both. `?purge=true` removes it for good, only if it's already soft-deleted
and no record uses it. `PUT …/name` renames the display name in place (logged in `name_history`); the id never
changes. Publishing requires a passing collision test bound to a hash of the draft:
the draft must accept its own samples, reject every other active template's samples, and no other
template may accept the draft's samples. Sample corpora live in `data/tpl_samples/<id>/`, stored only
after masking every `pii` field (`scrub()` keeps printed rule lines so the samples still align). Edit
endpoints need `X-Admin-Token` if `OCR_ADMIN_TOKEN` is set, otherwise loopback clients only.
`OCR_TEMPLATE_DIR` overrides `template/` (use it with `OCR_DATA_DIR` to test publishing in a sandbox).

**Key naming (`app/keynames.py`, `/api/tpl-keys/*`, editor's 「依標籤命名」 panel).** Keys must stay identical
across templates (export columns align on them), so the editor suggests keys from the field's printed Chinese label:
exact/similar match against every existing template's labels first (reuse that key), otherwise compose
`<item>_<attr>` from a term→fragment vocabulary *learned from existing (key, label) pairs* (燄口-功德金/yk_amt teaches
燄口→yk, 功德金→amt). Terms nobody has named yet (a new 法會 item like 梁皇寶懺) are reported as unknown and named once
by the user → `data/key_terms.json` (priority: user > learned > `SEED`). No automatic pinyin: a term gets one
fragment, chosen by a person.

**AI field suggestions (`app/fieldsuggest.py`, `POST /api/tpl-drafts/{did}/ai-suggest`, editor's 「AI 建議」 panel).**
The human draws the PII boxes first; the model gets the draft's re-masked `ref.png` and returns printed labels + rough
boxes (`box_2d`, 0–1000). Boxes are snapped to detected grid lines server-side, proposals overlapping existing boxes are
dropped, keys come from `keynames` (so swapping models never changes keys), and nothing is written to the draft until the
user accepts. **This is the one place a whole page leaves the machine** — the exception to "cloud only gets
`payload_crop()`". Gates: a `pii="never"` box must exist, the draft must be saved (re-masked), the UI requires the user to
confirm the image they're shown, cloud is refused under `privacy_level: strict` and under `--engine local`, and OpenRouter
routing uses the same ZDR/data-collection settings as recognition. Model-flagged PII cells come back as `missed_pii`.
Engines: cloud (`cloud_model`) or local Ollama (`ollama_base_url`/`ollama_model`); in testing `gemma4:e4b` misread
labels and placed 0/54 boxes correctly, so the local path is experimental. `tests/fake_openrouter.py` answers the
`tpl_fields` schema with canned fields. The CLI (`src/run.py`) is single-template only
(defaults to `neitan_renew_v1.json`); pass `tpl=` explicitly to `process()` to use a different one from a
script.

### Recognition pipeline shape

Per field: crop → ink-density check (empty short-circuits) → OCR across 3 preprocessing variants
(original / contrast-enhanced / binarized) → vote → constraint check (`src/rules.py::ok`, driven by
the field's `type`/`range`/`glyphs` from the template) → if constraints fail, escalate to
wider/higher-res preprocessing variants and re-vote, then as a last resort split into individual
glyphs via connected-component analysis and read one at a time. On the 內壇樂捐表, name fields that appear twice on the
form (內壇 functionary name vs 外壇 name) get an additional cross-region character-level vote
(`_reconcile_names` in `src/run.py`) — low per-character agreement (<0.65) is left as a flagged tie
rather than auto-resolved.

**`src/fields.py`** (type parsing/validation: `parse_cjk_num`, `parse_digits`, `parse_roc_id`,
`checkbox_state`, `has_ink`, `glyph_boxes`/`count_glyphs`) and **`src/rules.py`** (`vote`, `ok`,
`post`) have **zero torch dependency** and are shared unchanged between the local engine
(`app/engines/local_engine.py`) and the cloud engine (`app/engines/cloud_engine.py::build_fields`).
This is deliberate: both engines' outputs get run through the identical constraint/voting logic
before comparison, so the 4-metric evaluation (`app/scoring.py`) measures recognition ability, not
which engine happens to have looser validation. When touching field validation logic, changes belong
in `rules.py`/`fields.py`, not duplicated per-engine.

`src/engine.py` (`Ovis` class) wraps the local OvisOCR2 model — MPS inference only (no CUDA path;
the official vLLM+Triton route doesn't run on macOS). Handles small-crop degenerate repetition
(`_dedupe`, since the model won't emit EOS on tiny inputs) and produces the 3 base + 3 escalation
preprocessing variants.

### Privacy-by-design ordering (app layer)

The pipeline order in `app/runner.py::_run_record` is load-bearing, not incidental: decode → **align
→ mask PII regions → write the masked image to disk → delete the original upload** → only then run
recognition. ID-number fields (`pii: "never"` in the template) are never sent to any engine, local or
cloud — the ROI exists only to locate where to mask. Under `privacy_level: "strict"`, name fields
(`pii: "name"`) get masked before the cloud request too, and the "hybrid" engine reads them locally
instead (`app/engines/local_engine.py::reconcile_and_post`). The cloud engine only ever receives
`imaging.payload_crop()` — the union of the fields it's allowed to read, cropped from the
already-masked image, never the full page. The `docai` engine gets exactly the same payload.

### App module map

- `app/config.py` — settings layering: env vars (`OCR_*`) > `.env` (`OPENROUTER_API_KEY`) >
  `data/settings.json` (editable via API, keys never exposed past last-4 chars to the frontend).
- `app/formtpl.py` — template registry (see above).
- `app/imaging.py` — decode (PNG/JPG/PDF/HEIC), masking, payload cropping. No model dependency;
  both engines go through this first.
- `app/runner.py` — job queue: one worker thread per lane (`local` serialized, `cloud` can run
  `cloud_concurrency` requests in parallel via `ThreadPoolExecutor`).
- `app/engines/local_engine.py` / `app/engines/cloud_engine.py` — the local and Gemini backends;
  both ultimately funnel through `src/rules.py` as described above.
- `app/engines/google_engine.py` — `DocAIEngine` (web engine id `docai`, cloud lane, available in the
  `cloud`/`both` profiles) and `VisionEngine` (only used by `tests/google_ab.py`, not wired into the
  app). Google OCR returns page text + per-character boxes, not fields: `map_symbols` assigns each
  character to the template ROI containing its center, producing the same raw shape Gemini does, then
  `cloud_engine.build_fields` takes over. These engines report `reads_checkbox=False`, so
  `build_fields` decides checkboxes from ink density alone (same thresholds as `src/run.py`). Auth is
  ADC only (`gcloud auth application-default login`), never an API key in settings; only synchronous
  `:process` with base64-inlined images is allowed — no `gs://`, no batch/async (see
  `shuilu-ocr-fde-guide.md` §一). In the Oct 2026 A/B it scored well below Gemini (78.8% vs 95.2%,
  silent 4.1% vs 1.7%), so it's offered as a comparison/low-cost option, not a default.
- `app/store.py` / `app/export.py` / `app/scoring.py` — job/record persistence under `data/`
  (gitignored), CSV/JSON export, the 4-metric evaluation (accuracy / silent-error rate /
  review-rate / speed+cost) referenced in the README.
- `app/static/` — single-page frontend, no build step. `tpleditor.js` (the template editor) loads before
  `app.js` and only defines functions; `app.js`'s `route()` dispatches `#/templates` to it.

### Data that's gitignored (won't exist in a fresh checkout)

`待識別資料/` (source scans — real PII), `tests/gt.json` (hand-labeled ground truth — real PII),
`out/` (recognition output), `data/` (app runtime data: masked images, results, review values,
settings incl. API key), `models/` (1.7GB weights), `.env`.
