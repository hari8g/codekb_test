# RIAF_v2

RIAF_v2 is a local-only build of [awslabs/codekb](https://github.com/awslabs/codekb) (Apache-2.0,
forked at commit 9334d00). The console shows the name RIAF_v2; the code, settings (`CODEKB_*`) and data folder keep
the upstream names. It runs the same analysis pipeline and the same console on
`http://localhost:8000`, with no AWS account, no Docker and no sign-in.

## Start it

Needs `git` and [`uv`](https://docs.astral.sh/uv/). Tested on Linux; macOS should behave the
same. On Windows, run it inside WSL.

```bash
./scripts/run-local.sh
```

Then open http://localhost:8000. The first run creates `.env` in **demo mode**: no AI model,
no network, rough literal descriptions. That is enough to click through every screen.

## Try it on the example

`examples/tiny-shop` is an eight-function online shop.

1. **New space → Upload zip**, choose `examples/tiny-shop.zip`, start analysis.
2. Open the space: **Semantic Search** → "where is the customer card charged".
3. **Agent Hopper** → pick the space → ask a question.
4. To try **Refresh**, add it as a Git folder instead: copy `examples/tiny-shop` somewhere,
   run `git init && git add -A && git commit -m init` inside it, and enter the folder's full
   path under **New space → Git repository**. Change a function, commit, click **Refresh space**.

## Use a real AI model

The quickest way is in the console: **Settings → AI model and API key**. Choose
Anthropic API or an OpenAI-compatible gateway, paste the key, press **Save**, then **Test
connection**. It takes effect at once, with no restart. The key is encrypted on this
machine (`~/.codekb-local/settings/model.json`, sealed with the local master key), is
never shown again, and is never written to logs. Saved settings override `.env`;
**Remove saved settings** returns to `.env`.

The same settings can be put in `.env` instead (restart after editing). Stored data stays on your machine; the source code of the
functions being described is sent to the model you choose.

LiteLLM proxy or any OpenAI-compatible gateway:

```
CODEKB_LLM_PROVIDER=openai
CODEKB_LLM_BASE_URL=http://localhost:4000/v1
CODEKB_LLM_API_KEY=sk-...
CODEKB_LLM_MODEL=<model name on the gateway>
CODEKB_EMBEDDING_MODEL=<embeddings model name on the gateway>
```

Anthropic API:

```
CODEKB_LLM_PROVIDER=anthropic
CODEKB_LLM_API_KEY=sk-ant-...
CODEKB_LLM_MODEL=claude-sonnet-5-5
```

The Anthropic API has no embeddings, so with this option search uses built-in word
matching unless you also point `CODEKB_EMBEDDING_*` at a gateway. **Settings → Local
instance** shows what is active. After changing the embeddings provider or model, delete
and re-create your spaces.

## Look and feel

The console follows the Bosch web application language: stripe across the top, white
canvas, square corners, one interaction blue, signal colours for status only, and a
light and a dark theme (switch in the header; it follows the operating system until you
choose). The screens are still built from the upstream Cloudscape components, re-themed
in `frontend/src/theme/bosch.ts` and `bosch.css`, with a new header in
`frontend/src/components/BoschHeader.tsx`. They are not rebuilt with Bosch's own
frontend kit.

The official logo, supergraphic and Bosch Sans are not bundled: the stripe is a
placeholder gradient, no logo is shown, and the font falls back to Arial. Add the
official files as described in `frontend/public/brand/README.md`, then rebuild the
console (`cd frontend && npm ci && npm run build`, and copy `build/` to
`backend/src/static/dist/`, or delete that folder and rerun `scripts/run-local.sh`).

## What replaces AWS

| Upstream | Local stand-in | Code |
|---|---|---|
| Amazon S3 | Files under `~/.codekb-local/storage` | `backend/src/local/s3.py` |
| S3 Vectors | SQLite file, exact cosine search | `backend/src/local/vectors.py` |
| Bedrock (text) | Anthropic API, OpenAI-compatible gateway, or demo | `backend/src/local/runtime.py`, `agent_model.py` |
| Bedrock Titan embeddings | Gateway embeddings, or built-in word matching | `backend/src/local/embeddings.py` |
| Bedrock Guardrail | Pattern-based secret masking before model calls | `backend/src/local/masking.py` |
| KMS | Master key file, `~/.codekb-local/secrets/master.key` | `backend/src/local/kms.py` |
| Cognito sign-in | Off; the app listens on 127.0.0.1 only | upstream setting |

Each stand-in has the same method names and response shapes as the AWS client it
replaces, so the parsers, call graph, scoring, summarizer, refresh, agent and console are
upstream code. `CODEKB_LOCAL_MODE=false` switches back to the AWS path.

Added for local use: a Git folder on this machine can be a space source; a **Local
instance** panel on the Settings page.

## Build with RIAF

The **Build with RIAF** page turns a request in plain words into a context pack for a coding agent.

1. **Read the request.** The request is split into parts and each part is scored over eight intents (bug fix, new feature, refactor, explain, tests, configuration, review, other). The result is a set of probabilities, not one label. Scoring uses local word patterns, plus the AI model when one is configured and the patterns are unsure.
2. **Pick a path.** One clear reading uses its own retrieval policy. Several plausible readings are blended by weight. An even spread is checked against names in the repository; if it is still even, a general pack is compiled and one question is offered.
3. **Split the budget.** Each intent has a policy: shares of the token budget across the code named, what it calls, what calls it, neighbouring code, existing tests, background and recent history. When the reading is not fully certain the budget is raised 15%.
4. **Compile the pack.** Anchors come from names in the request and from search. Evidence is gathered along call edges (including probable edges, labelled as such), from test files on disk and from Git history. Items are included as source, or as a summary when source does not fit, or listed as left out. Every item records why it is there, where it came from, its file, lines and content hash.
5. **Hand it over.** Copy the prompt, call it from an agent over MCP (`compile_context`, `classify_request`), or press **Build with Claude Code**.

**Build with Claude Code** needs the `claude` command on this machine (or `CODEKB_CLAUDE_BIN`) and a space created from a local Git folder or Git URL. It works on a new branch `riaf/...` in a separate folder under the data directory, starting from the indexed commit. Claude Code may read, search, edit and create files there; it is given no shell. The result is committed on that branch. Your checkout is not touched and nothing is pushed. The page shows the files changed, how many of them were in the pack, and the command to review the diff. Set `CODEKB_CLAUDE_CODE_ENABLED=false` to disable it.

Intent, budget and sufficiency decisions are written to the same decision log as the calibrated layer, along with the outcome of each run.

## Calibrated layer

CodeKB makes several yes-or-no decisions with hand-set rules. The **Calibrated layer** page
makes the same decisions as probabilities, logs each one, and checks them against the
repository's Git history. Code is in `backend/src/calibrated/`.

| Decision | CodeKB's fixed rule | Calibrated |
|---|---|---|
| Is this function worth describing? | Points formula, skip below 25 | Probability a task will need it; skip only at 20% or less |
| Does this call reach that function? | Resolve by name and tracked types, else drop | Every edge has a confidence; dropped calls come back as probable edges |
| Is the answer in these search results? | Always return the 20 nearest | Reorder by closeness and relevance; state how likely the answer is present |

Modes (the toggle on the page, or `CODEKB_CALIBRATED`):

- `off`: CodeKB's rules only.
- `observe` (default): CodeKB's rules decide; calibrated decisions are logged next to them.
- `on`: calibrated decisions take effect in the cost saver, search order and dependency reports.

**Run calibration** (Calibration tab) on a space added by Git URL or folder path. It reads
recent commits, treats each message as a question and the functions it changed as the
answer, fits on the older half and scores on the newer half. If history shows a decision's
claims do not hold for that repository, the layer switches that decision off there: it
stops skipping, or keeps the fixed search order.

What is and is not checked: relevance and match probabilities are fitted and scored
against history. Edge confidences are stated priors, not yet checked. Signals are read from
today's code, "changed in history" stands in for "a task needed it", and small histories
give noisy numbers; the report shows the counts.

## Connect an IDE or coding agent (MCP)

Streamable HTTP at `http://localhost:8000/mcp/mcp`.

## Tests

```bash
cd backend && uv run pytest test -q
```

Runs the upstream suite on the AWS code path (mocked) plus `test_local_backends.py` for
the stand-ins.

## Known limits

- Secret masking is pattern-based and applies to the description pipeline. Chat and
  overview generation send retrieved code to the model without it.
- The vector store is an exact search held in one SQLite file. Fine for a laptop and
  hundreds of thousands of functions; it is not built for more.
- Demo mode and word-matching embeddings are for trying the app, not for judging quality.
- Anyone who can reach port 8000 on this machine can use the app. Keep it on localhost.

## Changes from upstream

New: `backend/src/local/`, `backend/src/calibrated/`, `backend/src/api/routes/local.py`,
`backend/src/api/routes/calibrated.py`, `frontend/src/pages/Calibrated.tsx`,
`backend/test/test_local_backends.py`, `backend/test/test_calibrated.py`, `scripts/run-local.sh`, `.env.local.example`,
`examples/`, this file. Modified: AWS client creation in `knowledge_base_manager.py`,
`s3_vectors_client.py`, `topdown_summarizer.py`, `repo_business_context_extractor.py`,
`llm_startup_check.py`, `gitcreds/store.py`, `api/routes/config.py`; model creation in
`agent/codekb_agent.py` and `vector/overview_common.py`; config loading in
`core/config.py`; Git URL validation and three calibrated-layer hooks in
`service/codekb_service.py` and `vector/topdown_summarizer.py`; `api/app.py`;
console files `Settings.tsx`, `CreateSpace.tsx`, `App.tsx`, `main.tsx`, `api/client.ts`,
`index.html`, plus new `theme/`, `components/BoschHeader.tsx`, `components/ModelSettings.tsx`
and `backend/src/local/model_settings.py`; `test/conftest.py`; `pyproject.toml` (adds numpy, anthropic, openai).
