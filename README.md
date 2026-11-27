# RIAF_v2

RIAF_v2 is a local console for reading a codebase and then changing it. You add a repository from a Git address, a folder on this machine, or a zip. The console parses the source, builds a call graph, and lets you search it, ask questions, and hand a change to Claude Code. Nothing in the default run needs an AWS account, a container, or a sign-in. The app listens on this machine only.

The console calls itself RIAF_v2. The Python package, the `CODEKB_*` settings, and the data folder `~/.codekb-local` keep the names of the [awslabs/codekb](https://github.com/awslabs/codekb) code this build started from. That upstream project is Apache-2.0. This tree is the local console after the work described below: plain-language screens, a path that follows the repository you added, zip uploads that survive the symlinks inside `node_modules`, a live reading of what you are asking for, and a way to throw away finished build jobs.

## Start

You need `git` and [`uv`](https://docs.astral.sh/uv/). Node.js is needed the first time, because the script builds the console when no built copy is present.

```bash
./scripts/run-local.sh
```

Open http://127.0.0.1:8000. If that port is already taken, start it on another one:

```bash
PORT=8001 ./scripts/run-local.sh
```

The first run copies `.env.local.example` to `.env` and leaves the app in demo mode. Demo mode does not call a model. Descriptions and search stay local and literal, which is enough to walk the screens. A key saved later in **Settings** overrides `.env` without a restart. The key is encrypted under `~/.codekb-local/settings/model.json` and is not written back into `.env`.

After a change to the React console, the script will not rebuild while `backend/src/static/dist/index.html` already exists. Build again and replace that folder:

```bash
cd frontend && npm run build
rm -rf ../backend/src/static/dist && cp -R build ../backend/src/static/dist
```

Then restart `./scripts/run-local.sh`.

`examples/tiny-shop.zip` is a small Python shop. Upload it from **Add a repository** if you want the purchase path on Home. A JavaScript clock, or any other zip, gets its own path instead.

## What you can do in the console

The navigation is written in ordinary words. A **repository** is one codebase. A **group** is several repositories that belong to one system, so search and chat can cover all of them. The old names space and hyperspace remain in the code and in some stored records. The screens do not ask you to learn them.

**Home** is the front door. It lists the repositories that are ready, the groups, and a moving path through the code of the repository you added. Pause the path, or switch to another path in the same code. Click a step to see the function and open the repository.

**Repositories** is where a codebase is added and opened. Git URL, a local Git folder, or a zip all land here. A ready repository can be searched, asked about, and used as the target of a build.

**Groups** names repositories that belong together, such as a checkout service and the shop that calls it. A group is not a second copy of the code.

**Search** looks across the repositories you pick. With a real embeddings model, that search is by meaning. In demo mode, or when the Anthropic API is used without a separate embeddings endpoint, it falls back to word matching.

**Dev agent** answers a question from the repositories you select. The request goes through the console’s own API. When Settings has an Anthropic or OpenAI-compatible key, the answer comes from that model. When the provider is still demo and the `claude` command on this machine is logged in, the same question can be answered through that local login. The console does not copy a Claude subscription token into an API key.

**Build a change** is where a sentence becomes a job. You describe what should change. While you type, the page reads the sentence and says what kind of request it is. You can prepare a prompt, copy it, or send it to Claude Code. Claude Code works in a separate folder and on its own branch. Your checkout is not edited, and nothing is pushed.

**Git access** stores a token for a Git host, encrypted on this machine, so a private repository can be cloned.

**Settings** is where the model, the API key, and the local-instance status live. **Decision checks** is the calibrated layer: the same yes-or-no choices the indexer makes, stated as probabilities and, for a Git repository, checked against its history. **Guide** is the in-app explanation of the screens.

## How a repository becomes something you can ask about

Adding a repository starts a pipeline on this machine.

1. The source is cloned or the zip is extracted into a working folder. A copy of the source archive is kept under `~/.codekb-local/storage`.
2. Tree-sitter parsers pull out functions, methods, classes, and the other symbols in the supported languages: Python, JavaScript, TypeScript, Java, Kotlin, Go, Rust, C, C++, C#, PHP, Ruby, Terraform, and Dart. Files in other languages are counted and skipped. Tests, build output, and `node_modules` are left out of the index.
3. The call graph is rebuilt from those symbols, so a later question can walk from a function to what it calls and what calls it.
4. When a model is configured, each function can be described in ordinary language and that description can be embedded for search. Demo mode keeps a local stand-in for that step. The parsers and the call graph still run.
5. The repository becomes **Ready**. Search, Dev agent, the Home path, and Build a change all read that index.

Refreshing a Git repository re-reads the files that changed and the callers whose meaning depended on them. A zip has no remote to pull from. Upload a newer archive as another repository.

## The path on Home

Home used to draw one picture of “how the code is spread,” and then a single shopper story that never changed. A folder chart of one repository is one pale block. A checkout story on top of a clock is the wrong story.

The path is now chosen from the functions that were actually indexed.

- A pendulum clock, recognized by `boot`, `syncWithServer`, and `drawClock`, is told as a clock. **The clock runs** opens the face, asks `/api/time`, corrects the drift, draws the hands, updates the digits, and asks the browser for the next frame. **The hour strikes** polls `/api/chime` and rings up to twelve times. **Pick a team** starts in the team-profile file. France is the kit used when none is chosen.
- A shop, recognized by `checkout` and `place_order`, is told as a purchase. **Shopper pays** walks Pay, the order, the stock hold, the card, the receipt, and the confirmation. **Card declined** returns the stock and leaves the receipt and the confirmation on the list, quieter, because that path never reaches them. **Nightly cleanup** is the job that drops carts left unpaid for 30 minutes, and it does not pretend to join the purchase.
- Any other repository is told from its own functions, in the order they sit in the file, up to six steps, with a separate path for the next file when there is one. The newest ready repository is the one shown until you pick another.

Every step is on screen at once. A single token moves from step to step. **Pause** stops it. **Play** starts it. Click a step and the function name, the file, and a short note open under the list. The token is positioned on the active number, not on a fixed row height, so a taller caption does not leave the marker between two steps.

The motion is deliberately small. Entrances ease out and are staggered. The token’s travel is linear, about 1.4 seconds per hop, because the movement is progress along a path the person started. Springs, view transitions, and scroll-driven timelines are not spent on every hop. When the operating system asks for reduced motion, the token stays put and **Next step** only changes which number is marked. The labels were already there.

The write-up behind that picture is in `reports/Animated code journey visuals.md`, with the source notes under `research_notes/Animated code journey visuals/`.

## Build a change

The Build page is a conversation with the index, then a handoff.

While the sentence is being typed, the page classifies it. The method is a partial-utterance cascade. A lexicon scores the words so far. The score is smoothed in log space against the previous reading, so one extra character does not flicker a settled label. A model is asked only when that reading is still uncertain. The screen says which intent is strongest, and when the sentence has more than one part it says so. The intents are bug fix, new feature, refactor, explain, tests, configuration, review, and other.

Preparing the prompt compiles a context pack. Names in the sentence and search hits become anchors. Evidence is gathered along call edges, from tests on disk, and from Git history when the repository has it. Each item records why it is there, which file and lines it came from, and a content hash. The pack can be copied, or it can be sent to Claude Code.

**Build with Claude Code** runs `claude` headless in a worktree under `~/.codekb-local/worktrees`. A repository that came from Git is branched from the indexed commit. A repository that came from a zip has no Git history, so the indexed source is copied into a fresh repository, a baseline commit named `indexed` is made, and the agent works on a branch `riaf/<slug>-<run id>`. The tools it is given are Read, Edit, Write, Glob, and Grep. It is not given a shell. The live console on the page streams that run. When it finishes, the review diff is `git diff indexed...<branch>` inside that worktree.

Finished and failed jobs can be deleted one at a time, or as a group: all finished, all failed, or both. A job that is still running is left alone. Deleting a job also removes its worktree when that folder sits under the data directory’s `worktrees` folder.

## Dev agent

Dev agent is the chat that used to be labeled Agent Hopper. The page posts to `/api/agent/chat/stream` through the shared API client. The status line says where the answer is coming from: the Anthropic API, an OpenAI-compatible gateway, Claude Code on this machine, or demo mode.

A process that started before a key was saved keeps answering as demo until it is restarted. After a restart, Settings and the chat status line agree. Descriptions and embeddings do not silently become a hosted model just because chat did. If embeddings were left on the local word matcher, Search still says so.

## Zip uploads

A zip of a Node project almost always contains symlinks. `node_modules/.bin/nodetouch` is one of them: npm’s shim, not a source file. The extractor used to reject the whole archive at the first member that was not a regular file or a directory, and the repository was marked failed with `unsupported member type in zip`.

Those members are now skipped after their names are checked. A symlink, hard link, device, fifo, or socket is left out, so extraction cannot create a link and then write through it. An absolute path, a Windows drive path, or a `..` that escapes the destination folder still fails the upload, including when that member is itself a symlink. The uncompressed size is still capped, so a skipped member cannot hide a zip bomb. The upload that failed on `nodetouch` can be analyzed again from the zip that was kept beside it. `node_modules` remains excluded from the index. The source files around it are what become the repository.

## Decision checks

Several choices in the indexer are fixed rules: whether a function is worth describing, whether a call resolves, whether a search result is enough. The Decision checks page states those choices as probabilities and writes them to a decision log.

The page has three modes. **Off** uses the fixed rules only. **Observe**, the default, still uses the fixed rules and logs the probabilistic reading beside them. **On** lets the probabilistic reading change what is skipped, how search is ordered, and what a dependency report includes.

**Run calibration** applies to a repository that has Git history. Recent commit messages are treated as questions and the functions those commits changed are treated as the answers. The older half of that history fits the layer. The newer half scores it. A decision whose claims do not hold for that repository is switched off there. Edge confidences are stated priors. They are not yet checked against history.

## How it looks

The console uses a light canvas, a blue accent (`#007bc0`, and `#56b0ff` in the dark theme), rounded surfaces, and a stripe across the header. Cards, the journey, and the build page share that language. The theme follows the operating system until the header switch is used. The components are still the upstream Cloudscape set, re-themed in `frontend/src/theme/bosch.ts` and `frontend/src/theme/bosch.css`, with the header in `frontend/src/components/BoschHeader.tsx`.

The official Bosch logo, supergraphic, and Bosch Sans are not in the repository. The stripe is a gradient, and the type falls back to a system face. `frontend/public/brand/README.md` says where official files would go.

## What stays on this machine

| Upstream service | What this build uses | Where |
| --- | --- | --- |
| Amazon S3 | Files under `~/.codekb-local/storage` | `backend/src/local/s3.py` |
| S3 Vectors | One SQLite file, exact cosine search | `backend/src/local/vectors.py` |
| Bedrock text | Anthropic, an OpenAI-compatible gateway, Claude Code for chat when demo, or the demo stand-in | `backend/src/local/runtime.py`, `agent_model.py`, `claude_code.py` |
| Titan embeddings | Gateway embeddings, or built-in word matching | `backend/src/local/embeddings.py` |
| Bedrock Guardrail | Pattern masking before description calls | `backend/src/local/masking.py` |
| KMS | A master key file on disk | `backend/src/local/kms.py` |
| Cognito | No sign-in. The server binds to 127.0.0.1 | local runtime |

`CODEKB_LOCAL_MODE=false` returns the process to the AWS clients. The parsers, the call graph, and the console routes stay the same code.

## Limits worth knowing

- A repository is one branch or one zip at one moment. History is not indexed, except where Decision checks and a build pack read Git commits on purpose.
- Analysis parses at most 10,000 eligible files. Files over 10 MB are skipped. A zip may be up to 500 MB compressed and 5 GB extracted.
- Background jobs run inside the server process. A restart in the middle of an analysis leaves that repository in progress until a later status check marks it failed.
- Secret masking covers the description pipeline. Chat and overview generation send retrieved code to the model you configured.
- The vector store is one SQLite file. It is meant for a laptop, not a shared service.
- Anyone who can open the port on this machine can use the app. Leave it on localhost.
- Demo mode and word-matching search are for trying the screens. They are a poor basis for judging answer quality.

## Tests

```bash
cd backend && uv run pytest test -q
```

The suite covers the upstream paths with mocks, the local stand-ins, the intent smoothing, job deletion, and zip extraction that skips a symlink and still rejects a link whose name escapes the folder.

## License

Apache-2.0. See [LICENSE](LICENSE).
