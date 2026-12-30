# MockFlow | Product requirements and implementation roadmap

**Owner** Devashish Pundkar · **Target** Nugen SDE interview · **Version** 1.0 · **Delivery** Local, single-developer prototype

## 1. Product decision

A frontend developer describes a small backend in English. Nugen translates the description into a structured API blueprint. The developer reviews the inferred relationships and business rules, then launches a persistent local mock API. Postman and the built-in playground share the same state.

**Demo promise:** Reserve the last seat, see a second reservation rejected, cancel the original, then prove exactly one seat returned. Change the domain to library loans without touching engine code.

**User story:** As a frontend developer waiting for a backend, I need predictable success and failure paths so I can build and demonstrate user flows against a working URL today.

**Why Nugen:** The hard language task is to distinguish facts, references, allowed transitions and side effects from prose. That vocabulary can be taught through domain alignment and scored on unseen requirements. The engine owns correctness after approval. A well-formed plan can still misunderstand the requirement, so show it before launch.

**Definition of success**
- Generate a draft from a new supported description through a real Nugen model when credentials and credits are available. Record which model ran. A fixture demonstrates the runtime only.
- A valid reviewed draft becomes a usable local URL. A separately opened Postman client sees the same records and states.
- Invalid actions cause no mutation. Two simultaneous reservations for one remaining unit produce one success and one conflict. The state survives an app restart.
- Both example domains run through one generic interpreter. Zero model calls during mock traffic.
- Deliver green offline tests, a working browser demo, and an honest run log separating live checks from simulations.

## 2. Scope and trade-offs

| Priority | Ship |
|---|---|
| P0 | Nugen model selection and generation, strict validation, review, local launch, create/list/read, action routes, reference checks, one-unit capacity, persistent SQLite state, playground, recent request log, two offline examples, pytest |
| P1 | User-triggered Nugen alignment scripts, a real base vs aligned evaluation if available, per-mock OpenAPI download, request snippets for Postman, editable draft JSON |
| P2 | Seeded Faker data, simple updates/deletes with explicit reference and capacity semantics, latency simulation, exported Postman collections, version history, hosted multi-user workspaces |

No generated executable code, SQL, shell commands, arbitrary URLs, real payments, live email, production traffic proxying, remote deployment of generated software or arbitrary business expressions. Skip auth, Docker, Redis, RAG, WebSockets and multi-agent orchestration in the local MVP. Bind to loopback. Do not expose the single-user prototype publicly. Build original source and UI. MockBack is a conceptual reference only.

**Time assumption:** A four-to-six-hour focused build is a planning target for a coding agent with a developer reviewing checkpoints. External model preparation can run longer. When time is limited, keep a single FastAPI process with static HTML/JS and a JSON preview instead of a separate frontend. Keep the real inference adapter.

## 3. Golden demo and concrete acceptance trace

Paste this into Generate, or explicitly choose the bundled rail fixture if offline.

> Create trains with name string and seats integer. Create bookings with passenger string and train_id referencing trains. Creating a booking reserves exactly one seat immediately and starts PENDING. Action confirm moves PENDING to CONFIRMED. Action cancel moves either PENDING or CONFIRMED to CANCELLED and restores one seat. No other transitions.

A correct inferred blueprint is equivalent to this human-authored fixture. Array order may differ where it has no meaning.

```json
{
  "version": 1,
  "name": "Rail reservations",
  "resources": [
    {"name": "trains", "fields": {"name": "string", "seats": "integer"}},
    {"name": "bookings", "fields": {"train_id": "ref:trains", "passenger": "string"},
      "workflow": {
        "initial": "PENDING",
        "states": ["PENDING", "CONFIRMED", "CANCELLED"],
        "transitions": [
          {"action": "confirm", "from": "PENDING", "to": "CONFIRMED"},
          {"action": "cancel", "from": "PENDING", "to": "CANCELLED"},
          {"action": "cancel", "from": "CONFIRMED", "to": "CANCELLED"}
        ]
      },
      "capacity": {"ref": "train_id", "counter": "seats", "release_on": "cancel"}
    }
  ]
}
```

After launch use the returned base URL, e.g. `http://127.0.0.1:8000/m/{mock_id}`. Capture actual IDs instead of relying on fixed IDs. In this trace T and B refer to returned IDs.

| Step | Request relative to mock URL | Expected | Seats |
|---|---|---|---|
| 1 | POST /trains with {"name":"Deccan Express","seats":1} | 201, save T | 1 |
| 2 | POST /bookings with {"train_id":"T","passenger":"Asha"} | 201, save B, PENDING | 0 |
| 3 | POST /bookings/B/confirm with {} | 200, CONFIRMED, no second deduction | 0 |
| 4 | POST /bookings with {"train_id":"T","passenger":"Mira"} | 409 CAPACITY_EXHAUSTED, no new record | 0 |
| 5 | POST /bookings/B/cancel with {} | 200, CANCELLED | 1 |
| 6 | Repeat step 5 | 409 INVALID_TRANSITION, no second release | 1 |
| 7 | GET /trains/T and GET /bookings | 200, one cancelled booking | 1 |
| 8 | Repeat step 4 | 201, PENDING, different ID | 0 |

Substitute T and B, including inside JSON. Repeat the full trace in a fresh mock for each take. Never silently reseed an existing mock.

**Second domain** — Ask for books with title string and copies integer. Loans have a reader string and book_id reference. Borrowing consumes one copy upon creation. Start BORROWED, action return moves to RETURNED and restores one copy. Run the same interpreter against this newly inferred design. The handoff also supplies examples/library.json.

## 4. Architecture and module ownership

```text
React + Vite + TypeScript (or static UI)        Postman
          |                                      |
    /api/* control plane                    /m/* mock API
          |                                      |
 Nugen client -> validator -> reviewed plan -> interpreter
                                 |               |
                                 +---- SQLite ---+
```

Prefer FastAPI, Pydantic v2, HTTPX, Python sqlite3 and pytest. Use one backend and one local database. Vite can proxy /api and /m. Configure the displayed copyable URL to point at the backend. Adapt to an existing repository if present. A possible layout follows.

```text
backend/app/
  main.py                 factory, error mapping, route registration
  blueprint.py            strict schema, semantic checks and route derivation
  nugen.py                selection, provider calls, error normalization
  control.py              draft, launch and metadata handlers
  engine.py               generic CRUD subset, actions and capacity effects
  storage.py              parameterized SQLite transactions and logs
frontend/src/
  Builder.tsx   Review.tsx   Playground.tsx   api.ts
tests/
  test_blueprint.py   test_engine.py   test_nugen.py   test_demo.py
scripts/
  align.py   evaluate.py
examples/   evaluation/   nugen/   README.md   STATUS.md   .env.example
```

### A. Blueprint contract v1

Model output must be exactly one blueprint or one nonempty clarification string inside {"clarification":"..."}. Other keys are forbidden throughout. Server-owned identifiers, provenance, URLs and request logs stay outside the model output.

- Version is integer 1. Name is a display string of 1–80 characters. One to four unique resources. Each has a unique collection name, one to eight required fields, optional workflow, and optional capacity.
- Identifiers match `^[a-z][a-z0-9_]{0,31}$`. Reject collisions with id, status, created_at and updated_at in fields. Strings are nonblank up to 256 characters. Integers are strict whole numbers in the signed 32-bit range. Booleans are strict JSON booleans. References take the form ref:collection and accept a server-issued ID from that collection in the same mock. Reject unknown, self or cyclic targets. Store server-assigned IDs as UUID strings and timestamps as UTC ISO 8601.
- Workflow requires 2–8 distinct uppercase state names, initial in states, and 1–16 transitions. Each edge has an action, from and to. Both states must exist and differ. No duplicate (from, action). All states reachable from initial. Cycles are fine for reopenable workflows. Store the resulting current state in status.
- A capacity rule requires a workflow, a declared child ref field, a nonnegative integer counter on the referenced parent, and at least one matching release action. Every release edge ends at a terminal state with no outgoing edges. Other actions never change capacity. Creation automatically consumes one. No variable quantities in v1.
- Reject unknown keys, executable expressions, arbitrary routes, invalid default states and unsupported effects. Give field-specific errors and preserve the draft. Never regex-convert generated text into runnable logic.
- Derive POST collection, GET collection, GET item and POST item/action routes from validated resources and distinct actions. One route per distinct action, even if multiple source states allow it. Derive preview, runtime and future OpenAPI from this same plan.

### B. Control API

| Method and path | Input | Result |
|---|---|---|
| GET /api/health | none | 200 with local readiness and key_configured boolean only |
| GET /api/models | explicit refresh | base text options, configured aligned option if verified, source and readiness |
| POST /api/drafts | description, model_id | 200 with draft_id, blueprint, preview, model_id, source and latency_ms, or clarification with no launchable ID |
| POST /api/drafts/validate | blueprint | validated manual or sample draft with new draft_id and derived preview. Label manual or sample honestly |
| POST /api/mocks | draft_id | 201 with mock_id, base_url and route list, copy frozen blueprint into the mock |
| GET /api/mocks | none | existing local mocks for reopening after restart |
| GET /api/mocks/{mock_id} | none | immutable blueprint, provenance, route list, base_url |
| GET /api/mocks/{mock_id}/logs | none | latest 50 events, newest first |
| GET /api/mocks/{mock_id}/openapi.json | P1 | generated OpenAPI document for only this mock |

Use a 1–2000 character description. Revalidate at launch. Launching twice intentionally creates independent stores. Editing an existing draft makes a new version. Never mutate an already running mock's rules. No key supplied means a visible setup message and explicit sample option.

### C. Mock runtime

- POST /m/{mock}/{resource} returns 201 and a flat created record. GET collection returns 200 with {"items":[...],"total":n}. GET item returns a flat record or 404. POST /m/{mock}/{resource}/{id}/{action} accepts {} or empty body and returns 200 with the updated record. Require the same method and concrete path as the preview.
- Missing resource, record, reference or action returns 404. Invalid field, unknown property, negative capacity or direct status write returns 422. Known action disallowed in the current state or capacity unavailable returns 409. Unsupported methods return 405. Use {"error":{"code":"INVALID_TRANSITION","message":"Cannot cancel a CANCELLED booking","field":"status"}}. Field is optional.
- Use static parameterized handlers with collection and action lookups scoped to a mock. Never generate Python source or register fresh global handlers per launch. Never forward mock requests to a real service.
- Tables: drafts(id, blueprint_json, source, model_id, latency_ms, created_at), mocks(id, name, blueprint_json, source, model_id, created_at), records(mock_id, resource, id, data_json, created_at, updated_at), logs(id, mock_id, method, path, status_code, elapsed_ms, error_code, created_at). Composite primary key for records is (mock_id, resource, id). Keep status in data_json. Restrict logs to redacted metadata.
- Use one DB connection per transaction, a bounded busy timeout and BEGIN IMMEDIATE before reading records for a write. Verify the reference, load the latest counter, check capacity, decrement, insert child and commit in one transaction. On errors roll back every change. For actions, load the current state inside the same write lock, resolve the edge, restore exactly one unit only for a valid release, then persist both records atomically. Prevent overflow. Do not await network calls while holding the lock. Write request logs after commit/rollback, including failures. Logs never change the outcome of a committed operation.

## 5. Nugen integration

### P0 · Real inference path

1. Put NUGEN_API_KEY, optional NUGEN_BASE_MODEL_ID and optional NUGEN_ALIGNED_MODEL_ID in backend environment variables. Ignore .env, local databases and provider state. Supply empty .env.example. Never bundle credentials in the browser, send them to mock endpoints or persist them in logs.
2. Use a fixed provider base https://api.nugen.in/api/v3 and the server-side Authorization Bearer header. On user refresh call GET /models/base with type=text-generation and inference_ready=true. Respect pagination. Let the user select one available ID. Do not infer readiness from name or assume yesterday's catalog. For aligned models check GET /models/aligned with deployment_status=DEPLOYED. Keep the actual selected source visible.
3. Send POST /inference/chat/completions only when Generate is clicked. Use the bundled system prompt or its equivalent plus the description as a separate user message. No tool execution. Start with the following representative body. Replace the placeholders server-side.

```json
{
  "model": "<selected-model-id>",
  "messages": [
    {"role":"system","content":"<contents of nugen/system-prompt.txt>"},
    {"role":"user","content":"<developer description>"}
  ],
  "stream": false,
  "temperature": 0,
  "max_tokens": 1500
}
```

4. Read choices[0].message.content, parse one complete JSON object, enforce the contract and apply semantic checks. A single enclosing JSON code fence may be stripped for display or repair, and counts as a raw-format failure in evaluation. No assumption that the provider enforces a JSON schema. A valid clarification keeps the developer in the editor. A valid blueprint produces preview only.
5. Use bounded provider timeouts, e.g. 5 seconds to connect and 60 to read. Disable duplicate submits. Separate missing credentials, rejected credentials, rate limiting, timeouts, malformed content and validation errors in the UI. Never present a saved sample as the live response. Keep the original description and allow explicit retry. Optional one user-triggered repair with validation feedback. No automatic paid retry loops. A failed call must never erase an existing mock.
6. Keep model ID, source (base, aligned, sample or manual), prompt version and measured duration. Never label a manually corrected result as an untouched generation. Existing mocks require no network access.

### P1 · Alignment path, independently runnable

Start this only with account access, organization membership and an approved credit budget. Perform as a separate CLI with preview by default, explicit execution switches and resumable state. No automatic cloud writes while building. If alignment is mandatory for the interview, prioritize it ahead of frontend polish and start early.

| Step | Nugen v3 operation | Verification |
|---|---|---|
| Select | GET /models/base | Prefer a base with both readiness flags for a fair comparison |
| Prepare | Local file review | Use original nugen/blueprint-guide.txt. Keep held-out prompts and answers out of training. Developer plain-text knowledge files need at least 500 words each |
| Upload | POST /knowledge/upload as multipart files | Store each returned document ID locally. Do not re-upload on every run |
| Wait | GET /knowledge/{document_id}/status | Proceed only at READY. Handle FAILED and timeout. Preserve initial ID while pending |
| Align | POST /alignment-projects/create | Supply alignment_name, base_model_id, document_ids. Add benchmark_id only for a separately prepared valid provider benchmark. Save alignment_id |
| Track | GET /alignment-projects/{alignment_id}/status then GET /alignment-projects/{alignment_id} | Wait for READY. Check degraded and stage failures. Stop on failure or cancellation. Resolve exact resulting model_id from details or matched /models/aligned data, never guess |
| Serve | POST /models/{model_id}/deployment if needed, then GET /models/{model_id}/deployment/status | Use an already deployed model when possible. Check status and error fields. READY alignment alone is insufficient |
| Compare | POST /inference/chat/completions | Same held-out prompts, parameters and parsing for base and aligned. Show real outcomes |
| Finish | Optional DELETE /models/{model_id}/deployment | Explicit owner action only for the deployment created for this demo. Verify it returns to UNDEPLOYED. Do not remove shared resources |

Save IDs after each step, never secrets. Poll unfinished jobs with increasing delay and a finite deadline. On deadline show "pending, resume later". Reconcile uncertain creation results before retrying. If deployment fails, keep the base model accessible with the correct label. No promise of free usage or completion by the interview.

### Prove value

Use evaluation/cases.json and evaluation/README.md in the handoff bundle. This is a local rubric, separate from Nugen's native benchmark format. Eight supported prompts and two unsupported prompts. Keep them out of training, few-shot examples and automatic repairs. Do not optimize against held-out answers. If the base model used for alignment cannot run directly, declare the comparison as different models and avoid causal claims.

For each model record first-pass JSON validity, valid blueprints, exact entity and transition agreement, correct clarification, behavioral tests and latency. Compare identical prompt versions. Record raw and repaired outcomes separately. A full comparison uses 20 generation attempts before any manual retry. Show failure examples and possible trade-offs even when alignment does not improve results. Never fabricate an aligned run, metrics or latency.

## 6. User experience

**Builder.** Open straight into a prompt editor with the two sample descriptions, model picker and Generate button. Separate buttons for "Use sample blueprint" and live generation. Show an explicit no-key state. List previously launched mocks below the form. No marketing screen.

**Review.** Display resource names, fields, references, one row per transition and a human-readable capacity explanation. Make the distinction between consume-on-create and release-on-cancel visible. Show the computed endpoint list with HTTP verbs, collapsible raw JSON and validation issues. Offer Back and Launch locally. If edited, validate again. Display provenance and last generation duration.

**Playground.** Use a left endpoint list, editable JSON request, action buttons, status-code and response pane, and a record inspector with actual state and capacity. Prefill IDs from successful calls. Include a copyable full URL for Postman. Update records and recent logs after requests. Refresh external changes on demand. A second cancellation should show the 409 and unchanged capacity simultaneously. Distinguish empty, loading, failed and successful states with text as well as color. No secret values or real personal data in examples.

**Optional comparison.** Show one row per evaluation case, model name, expected outcome, actual outcome, error category and latency. Display "Not run" for missing evidence. A CLI-generated Markdown report is sufficient.

## 7. Implementation order and gates

| Step | Target | Work | Pass before continuing |
|---|---:|---|---|
| M0 · scaffold | 15 min | Inspect project, add local config, health and test harness. Do a small opt-in provider check early if permitted | App starts even with no key. No external calls in default tests |
| M1 · contract | 30 min | Strict models, semantic validator, derived routes, example fixtures | Both sample plans validate. Ambiguous actions and wrong references fail. Rail produces eight routes |
| M2 · engine | 65 min | SQLite, launch from validated sample, generic API, reference and capacity rules, event log | Eight-step rail trace passes through HTTP. Library runs without code changes. Add concurrency and rollback tests |
| M3 · Nugen | 45 min | Catalog, provider adapter, prompt, response parser, drafting and recoverable errors | Provider mocks pass. Live generation verified when possible, otherwise record the precise blocker |
| M4 · demo UI | 55 min | Build, review and playground, copy URL, log refresh | One can launch a mock and exercise it from UI and Postman without source edits |
| M5 · readiness | 30 min | Run acceptance suite, restart test, demo rehearsal, README and STATUS.md | Clean startup documented. No fake provider results. Failures and skips explained |
| M6 · optional | 60–120+ min | Resumable alignment CLI, local comparison runner and reports, OpenAPI export | Reproducible evaluation output or explicit pending status. Cloud waiting time excluded |

**Cut line:** For a short live round, use the supplied fixtures, FastAPI's local interactive docs or a minimal static page and Postman. Show one real Nugen draft, one launch, one successful state change and one invalid repeat. Defer visual polish and M6. If Nugen is unavailable, demonstrate the labeled offline runtime and explain what remains unverified.

## 8. Required test matrix

Use a temporary file-backed SQLite database, one fresh app per test group and simulated provider responses. Keep real calls in a separate opt-in command. Run through HTTP where possible.

| ID | Acceptance check |
|---|---|
| T01 | Both example JSON files parse and derive the correct routes. A renamed resource with different action names works too |
| T02 | Reject unknown fields, invalid references, invalid initial state, unreachable states, duplicate edges, ambiguous (from,action) pairs and nonterminal release destinations |
| T03 | Reject invalid JSON, missing choices and truncated output. No running mock created. A clarification stays editable |
| T04 | Simulate provider timeout, invalid credential and rate-limit responses. Preserve user input. Do not retry automatically or expose credentials |
| T05 | Rail trace in section 3 passes with exact codes, counts and capacity after each step |
| T06 | Two pending requests for the same last unit using different DB connections yield exactly one 201 and one 409. Verify one child and zero capacity |
| T07 | Force a local exception after decrement but before child insertion using a test-only hook. Rollback leaves one seat and no child |
| T08 | Reject manual status edits, negative seats, boolean in integer fields, invalid parent, duplicate cancellation and confirmation after cancellation |
| T09 | Launch two copies. Data in one never appears in the other. Restart against same DB and confirm persistence |
| T10 | Library return restores one copy. Second return returns 409. Confirm mock requests never touch the provider |
| T11 | UI shows source, real model ID when used, errors, empty lists and redacted logs. Postman requests appear on refresh |
| T12 | Test a synthetic non-streaming provider response end to end. Verify one generation call, explicit stream=false, launch with zero further model calls |

## 9. Demo script and delivery

**0–20 seconds.** "I want my frontend team to test what happens when the last seat is gone. I describe that behavior once and Nugen turns it into a reviewable API design."

**20–45 seconds.** Generate the rail draft. Show the reference, available actions, initial state and the rule that creates one reservation per seat. Explain how weak model outputs are rejected.

**45–90 seconds.** Launch, add one train, create a booking and confirm it. Send the second reservation from Postman. Point out the 409. Cancel twice and show one restored seat. Display the request log.

**90–120 seconds.** Open the library example to show a second domain. Explain how an approved blueprint runs locally without inference calls. Show the actual evaluation table if available or identify the next experiment. If a live request is slow, switch to a clearly labeled saved draft and return when it finishes.

**Expected handoff from the coding agent:** source, minimal dependency manifests, example environment, Windows startup instructions, test results, two local examples, a demo transcript, actual provider steps executed, known limitations and any resources left running. No credentials or confidential data. The brief itself is a design document, not a built or tested service.

## 10. Primary references

Nugen API reference pages consulted for this spec. Check current account behavior before live operations. Never copy outdated endpoints from third-party repos.

- [List base models](https://docs.nugen.in/api-reference/models/list-base-models) and [chat completions](https://docs.nugen.in/api-reference/inference/generate-chat-completions)
- [Upload knowledge](https://docs.nugen.in/api-reference/knowledge/add-knowledge) and [knowledge status](https://docs.nugen.in/api-reference/knowledge/get-knowledge-status)
- [Create alignment](https://docs.nugen.in/api-reference/alignment-projects/create-alignment), [alignment status](https://docs.nugen.in/api-reference/alignment-projects/get-alignment-status) and [project details](https://docs.nugen.in/api-reference/alignment-projects/get-alignment-project)
- [Aligned models](https://docs.nugen.in/api-reference/models/list-aligned-models), [deploy](https://docs.nugen.in/api-reference/models/deploy-aligned-model), [deployment status](https://docs.nugen.in/api-reference/models/get-deployment-status) and [undeploy](https://docs.nugen.in/api-reference/models/undeploy-model)
- [MockBack](https://github.com/MohitMadhu1/MockBack) as product inspiration. The bounded blueprint, workflow semantics, demo and evaluation protocol in this document are original design choices.
