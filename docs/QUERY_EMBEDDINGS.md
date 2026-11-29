# Query embeddings (same model as the lyrics index)

The lyrics are indexed with `Qwen/Qwen3-Embedding-0.6B` (1024 dims) and stored in
Qdrant (`lirify_lyrics_qwen3`). To compare a free-text query in that same vector
space, `python-backend` must embed the query with the **same checkpoint**.
`main.search()` attaches the raw cosine as `lyrics_similarity` on every result
when that happens, and `course-search` displays it (the recommendation chips
already use this model).

Without a query embedder, search falls back to a lexical bag-of-words match and
`course-search` shows a lexical log-TF cosine instead. Nothing breaks, but the
percentages are not comparable with the recommendations.

Check what a deployment is using:

```bash
curl -s https://<api>/health        # or the local api on :8000
# "query_embeddings": true, "query_embedding_provider": "local" | "cloudflare" | "none"
```

Both options read these variables:

| Variable | Meaning |
| --- | --- |
| `QUERY_EMBED_URL` | Base URL of the local indexer admin app (`…/db/embed`). Preferred when the API can reach the laptop. |
| `QUERY_EMBED_TIMEOUT` | Seconds for that HTTP call (default `10`). |
| `CF_ACCOUNT_ID` | Cloudflare account id (Workers AI). |
| `CF_API_TOKEN` | Cloudflare API token with **Workers AI: Read**. |
| `CF_EMBED_MODEL` | `@cf/qwen/qwen3-embedding-0.6b` (must match the indexed vectors). |
| `CF_EMBED_TIMEOUT` | Seconds for the Workers AI call (default `20`). |

`QUERY_EMBEDDINGS` is derived: it is on when `QUERY_EMBED_URL` is set **or** both
Cloudflare values are set. `QUERY_EMBED_URL` wins when both are configured.

---

## Option A — local indexer (`QUERY_EMBED_URL`)

This uses the exact same checkpoint that indexed the library, with no third
party and no token. The local indexer exposes an admin HTTP app on container
port 8080 (host `127.0.0.1:8082`).

1. Start the local stack:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.local-indexer.yml \
     up -d local-indexer local-ui
   ```

   The overlay already sets `QUERY_EMBED_URL=http://local-indexer:8080` on the
   `api` service, so inside Compose there is nothing else to configure. If your
   `.env` defines `QUERY_EMBED_URL` explicitly, it wins.

2. For an API running on the host (not in Compose), point it at the published
   admin port instead:

   ```bash
   # .env
   QUERY_EMBED_URL=http://host.docker.internal:8082   # API in Docker
   # or
   QUERY_EMBED_URL=http://127.0.0.1:8082              # API on the host
   ```

3. Recreate the API so it reads the new value:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.local-indexer.yml \
     up -d --force-recreate api
   ```

4. Verify the embedder and the API:

   ```bash
   curl -s -X POST http://127.0.0.1:8082/db/embed \
     -H 'content-type: application/json' -d '{"texts":["amor"]}' | head -c 120
   # {"model":"Qwen/Qwen3-Embedding-0.6B","dim":1024,...,"vectors":[[...]]}

   curl -s http://127.0.0.1:8000/health | python3 -m json.tool | grep query_embed
   # "query_embeddings": true
   # "query_embedding_provider": "local"

   curl -s 'http://127.0.0.1:8000/api/player/course-search?q=amor' \
     | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['results'][0]['score'])"
   # a cosine in ~0.4–0.8, matching lyrics_similarity
   ```

Cloud Run cannot reach the laptop, so this option only applies to the local
stack (or a tunnel — do **not** expose the admin app publicly).

---

## Option B — Cloudflare Workers AI (Cloud Run)

Workers AI serves the same model family (`@cf/qwen/qwen3-embedding-0.6b`,
1024 dims), so vectors stay in the same space. No reindex is needed.

1. **Create the token.** Cloudflare dashboard → **Workers AI** → **Use REST API**
   → create an API token with `Workers AI: Read` (account-scoped). Copy the
   **Account ID** shown on the same page and the token secret.

2. **Verify it before touching the deployment** (from the repo root):

   ```bash
   export CLOUDFLARE_ACCOUNT_ID=<account-id>
   export CLOUDFLARE_API_TOKEN=<token>
   scripts/local/verify_cloudflare_embed.py "amor de verano" "winter love"
   ```

   It prints the vector size (must be **1024**), the equivalent `curl`, and the
   cosine matrix. If the size differs, the collection and the model do not
   match — do not continue.

3. **Store the credentials in GitHub.** Both naming conventions work
   (`CF_*` and `CLOUDFLARE_*`), as a variable or a secret; the deploy workflow
   forwards them as `TF_VAR_cf_account_id` / `TF_VAR_cf_api_token`.

   ```bash
   # repository level (visible to every environment)
   gh variable set CF_ACCOUNT_ID --body "<account-id>"
   gh secret   set CF_API_TOKEN  --body "<token>"

   # or the CLOUDFLARE_* names used by verify_cloudflare_embed.py
   gh variable set CLOUDFLARE_ACCOUNT_ID --body "<account-id>"
   gh secret   set CLOUDFLARE_API_TOKEN  --body "<token>"
   ```

   > **Environment scoping.** Environment secrets/variables are only visible to
   > jobs that declare that environment. The workflow defaults to `Lirify`; if
   > you stored the values in an environment with another name (for example
   > `test`), either set the repository variable
   > `gh variable set DEPLOY_ENVIRONMENT --body test` or start the workflow with
   > the `deploy_environment` input:
   >
   > ```bash
   > gh workflow run deploy.yml --ref main -f deploy_environment=test
   > ```
   >
   > Repository-level values are visible regardless of the environment.

   The deploy log now prints `query embeddings: enabled/disabled` (and which
   environment it used) without revealing any secret value, so a mismatch is
   obvious.

   Terraform then:
   - creates the `lirify-cf-api-token` Secret Manager secret (only when both
     values are present),
   - sets `CF_ACCOUNT_ID`, `CF_EMBED_MODEL` and the `CF_API_TOKEN` secret
     reference on the `python-backend` Cloud Run service.

4. **Re-run the deploy** (push to `main`, or Actions → *Deploy Lirify to Cloud
   Run* → Run workflow). With both values present the API logs the provider as
   `cloudflare`.

5. **Verify production.** The API is private; the simplest check is the site:
   search a phrase and confirm the percentages are in the ~40–80 % range and
   that results are semantically related. For the raw health values:

   ```bash
   gcloud run services proxy lirify-api --region <region> --port 8080
   curl -s http://127.0.0.1:8080/health | python3 -m json.tool | grep query_embed
   ```

6. **Rollback:** delete the `CF_API_TOKEN` secret (or unset `CF_API_TOKEN` and
   `CF_ACCOUNT_ID`), re-run the deploy. Terraform removes the secret/env and the
   API returns to lexical search automatically.

---

## Behaviour and caveats

- **Same model, same space.** The query is embedded with the checkpoint that
  produced the stored vectors; `search()` then returns Qdrant cosine hits. The
  `lyrics_similarity` shown by `course-search` is that raw cosine. The blended
  relevance (`0.85 lyrics + 0.10 title + 0.05 artist`) is still used for
  ordering inside the backend.
- **Instruction prefix (two tasks).** Queries are sent as
  `Instruct: <task>\nQuery: <text>` because Qwen3-Embedding is instruction-aware
  and asymmetric (documents are plain). `python-backend` queries two tasks — one
  for exact lyric fragments, one for passage relevance with explicit ordering —
  and fuses the weighted score per song (max). `QUERY_EMBED_INSTRUCT` overrides
  them as a pipe-separated list (`"task A|task B"`); empty disables the prefix.
  See [`SCORING.md`](SCORING.md) for the measured prompt comparison.
- **Percentages.** Cosine values are not uniform: short lyric queries typically
  land between 0.4 and 0.8 because Qwen embeddings share a common direction
  (anisotropy). Do not read them as “fraction of the song matched”.
- **Cost/latency.** One embedding request per search. Workers AI has a free
  daily allocation and then per-token pricing; the local model is free but runs
  on the laptop.
- **Timeouts.** `QUERY_EMBED_TIMEOUT` defaults to 10 s,
  `CF_EMBED_TIMEOUT` to 20 s. A failure is logged and the request falls back to
  lexical automatically; it never fails the search.
- **Changing the model or dimension** still requires a new
  `QDRANT_COLLECTION` plus a full publish. Only switch to a 1024-dim embedding
  model; `vector.py` refuses a collection with a different size.
