# DummybackendGenerator

Describe a small backend in English. Nugen drafts a structured blueprint, you review it, and MockFlow runs it as a persistent local API that a frontend, Postman or the built-in playground can call.

The model only designs. After you approve a blueprint, a deterministic interpreter enforces every rule in SQLite transactions and mock traffic makes no model calls.

## Start (Windows PowerShell)

Needs Python 3.11 or newer.

```powershell
cd D:\MockFlow
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env      # then set NUGEN_API_KEY in .env (optional)
.\.venv\Scripts\python run.py    # http://127.0.0.1:8000
```

Without a key, live generation is off and the sample blueprints still work. Use another port with `run.py 8010`. Restart after editing `.env`. Data lives in `data\mockflow.db`.

## Test

```powershell
.\.venv\Scripts\python -m pytest -q
# Browser run of the demo, needs Chrome:
.\.venv\Scripts\python -m pip install playwright
$env:MOCKFLOW_UI = 1; .\.venv\Scripts\python -m pytest -q tests\test_ui.py
```

Tests use simulated provider replies and never touch the network or credits.

## Demo

1. Click **Rail reservations** to fill the description. With a key: **Refresh models**, choose one, **Generate**. Offline: **Use sample blueprint: Rail reservations**.
2. On Review, point out the reference, the transitions and the "On create / On cancel" capacity rule. **Launch locally**.
3. `POST /trains`: set seats to 1, send. 201.
4. `POST /bookings`: send. 201, PENDING, seats 0. The train ID is filled in for you.
5. **confirm** on the booking row. CONFIRMED, seats still 0.
6. Second reservation from Postman (or PowerShell, below), then **Refresh**. 409 CAPACITY_EXHAUSTED, no new record.
7. **cancel**. CANCELLED, seats 1. **cancel** again. 409 INVALID_TRANSITION, seats still 1.
8. `POST /bookings` once more. 201, new ID, seats 0.
9. Stop the server with Ctrl+C, start it, reopen the mock from the home page. State is intact.
10. Launch **Library loans** to show a second domain on the same engine.

Step 6 from PowerShell, after **Copy base URL**:

```powershell
$base = "<paste base URL>"
$train = (Invoke-RestMethod "$base/trains").items[0].id
Invoke-RestMethod "$base/bookings" -Method Post -ContentType application/json -Body (@{train_id=$train; passenger="Mira"} | ConvertTo-Json)
```

For Postman, import the file behind **OpenAPI for Postman**.

## How it fits together

| File | Owns |
|---|---|
| `backend/app/blueprint.py` | Contract v1, semantic checks, derived routes and OpenAPI |
| `backend/app/engine.py` | Generic create, read and actions; capacity effects |
| `backend/app/storage.py` | SQLite schema and transactions |
| `backend/app/nugen.py` | Every Nugen call, error mapping, output parsing |
| `backend/app/control.py` | `/api`: models, drafts, launch, logs |
| `backend/app/main.py` | App factory, error format, `/m` routes and request log |
| `frontend/` | Static UI, no build step |

- **Last unit is safe under concurrency.** A write takes SQLite's write lock (`BEGIN IMMEDIATE`) before reading, so check, decrement and insert are one transaction.
- **Release cannot repeat.** The contract requires a release action to end in a terminal state, so a second release has no valid transition.
- **Launching adds a row, not code.** Four static handlers serve every mock.
- **Model output is untrusted.** One JSON object, no unknown keys, then semantic checks. A rejected draft can be sent back to the model once, labeled "After one repair", or fixed by hand, labeled "Edited by hand".
- **The key stays on the server.** The browser learns only whether one is configured.

Three read-only endpoints go beyond the PRD table: `/api/samples`, `/api/mocks/{id}/records` (so the inspector does not fill the request log) and the P1 `openapi.json`.

## Nugen scripts (manual, possibly billable)

Both only preview until you pass `--execute`.

```powershell
.\.venv\Scripts\python scripts\align.py                                  # plan and saved progress
.\.venv\Scripts\python scripts\align.py --list-models                    # read-only
.\.venv\Scripts\python scripts\align.py --base-model <ID> --execute      # upload and align, resumable
.\.venv\Scripts\python scripts\align.py --execute --deploy               # deploy the result
.\.venv\Scripts\python scripts\align.py --undeploy --execute             # remove that deployment

.\.venv\Scripts\python scripts\evaluate.py --model <BASE> --model <ALIGNED> --execute
```

Alignment uploads `nugen\training.jsonl`, 70 description/answer pairs built and validated by `scripts\make_training.py`. Pass `--knowledge nugen\blueprint-guide.txt` to use the prose guide instead.

Evaluation makes 10 generation calls per model and writes to `evaluation\results\`. Totals are withheld if any case could not run. Add `--cases evaluation\cases-v2.json` for the second case set, or `--repair` to allow one extra call per rejected output. Results so far are in [STATUS.md](STATUS.md).

## Limits

- Single user on loopback, no authentication. Do not expose it.
- Contract v1: up to 4 resources, all fields required, create/read/actions only. No update, delete, pagination or variable quantities.
- Capacity moves one unit, on creation only.
- With the 3B model available today, about 4 in 10 held-out descriptions produce a correct blueprint, and it does not ask for clarification when it should.
