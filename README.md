# Magicpin Vera challenge bot

A deterministic FastAPI bot for the Magicpin Vera challenge. It selects eligible triggers, composes context-grounded merchant/customer messages, and exposes the challenge API plus a preview dashboard.

## Deploy to Vercel

This repository includes a root `index.py` that exports `bot.app`, which Vercel detects as a FastAPI entrypoint. `.python-version` pins Python 3.12; `requirements.txt` supplies the runtime packages. Import `Harsh2023UCI8026/intern-round1` from GitHub in Vercel, keep the project root as the Root Directory, and use the detected FastAPI preset. No custom build or start command is needed.

After the first deployment, verify these routes on the deployment's base URL:

- `GET /v1/healthz`
- `GET /v1/metadata`
- `POST /v1/context`
- `POST /v1/tick`
- `POST /v1/reply`

Set `TEAM_CONTACT_EMAIL` in Vercel project settings if you want it shown by `/v1/metadata`. The dashboard is available at `/` and previews use `POST /v1/preview`.

### Shared state on Vercel

The challenge API keeps contexts, conversations, dedupe history, and opt-out state. Vercel instances do not share Python process memory, so connect an Upstash Redis database before using the stateful challenge routes:

1. In the Vercel project, add the Upstash Redis integration from the Marketplace and connect a database.
2. Ensure the project has `KV_REST_API_URL` and `KV_REST_API_TOKEN` for Production (the integration supplies these names). The app also accepts `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN`.
3. Redeploy, then check `/v1/healthz`. It should report `state_storage: "upstash_redis"` and `stateful_api_ready: true`.

The API serializes state access with a short Redis lock so context pushes, ticks, and replies read and write the same snapshot across function instances. If Vercel has no shared store configured, the dashboard reports **Shared storage required** and `/v1/context`, `/v1/tick`, and `/v1/reply` return `503` rather than accepting state that could disappear or become inconsistent. `VERA_STATE_DB` is for local single-process development only; Vercel's filesystem is ephemeral.

The destructive `POST /v1/teardown` route is omitted from OpenAPI and returns `404` unless `VERA_TEARDOWN_TOKEN` is configured and sent as `Authorization: Bearer <token>`. Leave it unset in Production to disable teardown.

## Run locally

```powershell
python -m pip install -r requirements.txt
python -m uvicorn bot:app --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080/` for the dashboard. For local integration checks, start the API and the test process with the same `VERA_TEARDOWN_TOKEN` set; `python self_test.py` checks the HTTP routes, full context load, trigger selection, reply flows, and authenticated teardown. `python shared_state_test.py` starts two local API instances and a Redis REST mock to verify state sharing and teardown protection across instances. The optional judge simulator calls Gemini and may use your provider quota; it is not required to run the bot.

## Challenge data and submission file

`challenge_bundle/` contains the challenge briefs, simulator, seed data, expanded fixtures, and test pairs. The deployment ignores these development-only files; they remain in the GitHub repository. Regenerate the fixtures and canonical JSONL with:

```powershell
python challenge_bundle/dataset/generate_dataset.py --seed-dir challenge_bundle/dataset --out challenge_bundle/expanded
python generate_submission.py
```

## Design and tradeoffs

- Consent, identity matching, category restrictions, expiry, suppression, fatigue, and duplicate checks run before a message is sent.
- The composer uses deterministic templates and validates message length, category taboo terms, internal jargon, and numeric facts against supplied context.
- Responses handle auto-replies, opt-outs, intent, hostility, and off-topic requests.
- Deterministic templates provide low latency and traceable facts, with less wording variety than an LLM.
- The sample dataset is synthetic. The bot does not send merchant/customer context to an external service; only the optional judge simulator sends scoring prompts to its configured LLM provider.

The most useful extra inputs would be previous campaign suppression history, merchant outreach consent and quiet hours, and exact judge-approved templates for each trigger family.
