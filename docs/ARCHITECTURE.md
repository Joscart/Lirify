# Lirify architecture

Lirify is split into two independent stacks that share one gRPC contract and one
pair of databases:

* **Cloud serving** â€” read-only: `python-backend`, `go-webui`, `astro-webui`.
  They read committed songs from MongoDB Atlas and pre-computed LLM embeddings
  from Qdrant Cloud. They never scrape, embed, build matrices or write state.
* **Local indexing** â€” the standalone `local-indexer`, which owns ingestion, the
  `core.py` engine and every Atlas/Qdrant write. It does not call the cloud API
  and the cloud API does not call it.

```
CLOUD (read-only, three services)
                     â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
  browser â”€â”€HTTPSâ”€â”€â”€â–¶â”‚ astro-webui   (Cloud Run)    â”‚
                     â”‚  search â†’ Cloudflare Workers AI (+ gRPC Search)
                     â”‚  radio  â†’ gRPC Recommend (Qdrant embeddings)
                     â”‚  playlist â†’ browser YouTube IFrame (no media proxy)
                     â”‚  metadata/lyrics â†’ /api/player proxy
                     â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
                                     â”‚ gRPC / TLS :443
  browser â”€â”€HTTPSâ”€â”€â”€â–¶â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
                     â”‚ go-webui      (Cloud Run)    â”‚
                     â”‚  read-only dashboard         â”‚
                     â”‚  stats Â· tracks Â· jobs       â”‚
                     â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
                                     â”‚ gRPC
                     â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
                     â”‚ python-backend (Cloud Run)   â”‚
                     â”‚  SERVE_ONLY=true             â”‚
                     â”‚  no matrices, no workers     â”‚
                     â”‚  Atlas songs  Â·  Qdrant vecs â”‚
                     â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–²â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
                                     â”‚ writes
LOCAL (laptop)                       â”‚
  local-ui (Go, :8090) â”€â”€gRPCâ”€â”€â–¶ local-indexer (Python, :50051)
                                   â”‚  ingest â†’ core.py â†’ embeddings
                                   â”‚  Atlas songs Â· Qdrant vectors
                                   â””â”€â”€ core.py owns:
                                       terms, inverted index, TF-IDF,
                                       Qwen3-Embedding-0.6B vectors,
                                       search / recommend, publish
```

## Service boundaries

| Service | Owns | Never touches |
| --- | --- | --- |
| `python-backend` | read-only serving of committed songs + pre-computed vectors; metadata/lyrics for the player; revision checks | ingestion, embeddings, matrices, index writes, media resolution |
| `astro-webui` | SSR + player; Cloudflare Workers AI query understanding | Mongo, Qdrant, index state |
| `go-webui` | read-only dashboard: stats, jobs, tracks, index health | Mongo, Qdrant, local disk, write RPCs |
| `local-indexer` | scrape â†’ lyrics â†’ `core.py` index â†’ embeddings â†’ Atlas/Qdrant | the browser, HTTP, the cloud API |
| `local-ui` | the same dashboard plus index/publish controls; gRPC only | databases, business logic |
| browser | listening history, search history, playback session | any database |

## `core.py` â€” the single engine

`services/local-indexer/core.py` is the only implementation of the index:

| Area | Functions |
| --- | --- |
| Text | `normalizar_texto`, `tokenizar_texto`, `eliminar_stopwords`, `aplicar_stemming`, `procesar_texto` (one flat term list) |
| Index | `agregar_documento`, `agregar_cancion`, `indexar_canciones`, `construir_matriz_*`, `reconstruir_documento` |
| Embeddings | `construir_matriz_embeddings_llm`, `agregar_documento_con_embeddings` (Qwen3-Embedding-0.6B via sentence-transformers) |
| Query | `buscar(consulta, limite)`, `recomendar(video_ids, limite)` |
| Stats | `estadisticas()` |
| Persistence | `a_diccionario`, `desde_diccionario`, `guardar`, `cargar`, `publicar` |

`publicar()` is the only cloud write path: it upserts songs into Atlas and LLM
embeddings into Qdrant, then bumps `index_stats.revision`. **No matrix is ever
written to a database.** Tests live in `services/local-indexer/tests/test_core.py`
and run offline with a deterministic fake encoder.

## Search on the web

The query is embedded with the **same Qwen3-Embedding-0.6B model** that indexes
the lyrics, so query vectors and document vectors share one space:

1. The browser calls Astro `/api/player/search?q=â€¦`.
2. Astro runs gRPC `Search` (with `SEMANTIC_SEARCH=true` it sends the raw query;
   otherwise Cloudflare Workers AI may expand it into 1â€“3 keywords).
3. `python-backend` embeds the text with a 1024-dim vector:
   - `QUERY_EMBED_URL/db/embed` (the local indexer's admin app) when configured,
   - otherwise Cloudflare Workers AI
     `@cf/qwen/qwen3-embedding-0.6b` (`CF_ACCOUNT_ID` + `CF_API_TOKEN`).
4. It searches Qdrant with that vector and blends `.85` cosine + `.10` title /
   `.05` artist Jaccard.

Without `QUERY_EMBED_URL`, `Search` falls back to lexical matching over titles,
artists and lyrics. Without Cloudflare credentials the web route simply skips
keyword expansion.

Results are ranked with the weighted comparison
`0.85 Â· cosine(lyrics) + 0.10 Â· Jaccard(title) + 0.05 Â· Jaccard(artist)`; the
title/artist tokens come from the Atlas rows in `STATE` and the cosine from the
Qdrant vectors. The formula, a block diagram and pseudocode are documented in
[`SCORING.md`](SCORING.md).

### Course search view

`GET /api/player/course-search?q=â€¦` (HTTP, proxied by Astro) exposes the same
ranking to the UPSpotify search page. `services/api/app/course_search.py` keeps
the response shape deterministic:

- at most 10 results, ordered by the `search()` score, zero scores dropped;
- each result carries the full track, its score and a lyric snippet chosen by
  intersecting the query with each line;
- up to 3 recommendations per result from `recommend_songs()`, excluding every
  id in the top 10.

When `search()` used embeddings it also returns `lyrics_similarity` (the raw
Qwen3 cosine between the query and the song vector); the course view shows that
value. Without a query embedder it computes a lexical log-TF cosine so the
percentage is still bounded. See
[`docs/QUERY_EMBEDDINGS.md`](QUERY_EMBEDDINGS.md) for enabling
`QUERY_EMBED_URL` (local indexer) or Cloudflare Workers AI.

`scanned` is the number of committed songs the replica considered. The local
indexer still owns the TF-IDF/cosine engine for coursework; the cloud replica
ranks with the published embeddings, so no matrix is built at serving time.

### Playlist import

`POST /api/player/import` exists so the player can queue work without exposing
the laptop. `player_api` validates nothing itself: it forwards the URL to
`LOCAL_INDEXER_TARGET` over gRPC (`QueuePlaylists`, which applies
`ingest.validar_url_playlist`) and returns the job id. `GET
/api/player/import/{job_id}` maps `GetJob` to `status/stage/added/error`. Cloud
Run has no `LOCAL_INDEXER_TARGET`, so both routes answer `503` there and the UI
explains that indexing is local.

## Recommendations

1. The browser sends up to five newest ids from `localStorage`.
2. Astro calls `Recommend` over gRPC.
3. `python-backend` averages Qdrant cosine neighbours per seed and blends the
   title/artist Jaccard terms:

```python
WEIGHTS = {"name": 0.10, "artist": 0.05, "lyrics": 0.85}
score = .85 * qdrant_similarity + .10 * jaccard(title) + .05 * jaccard(artist)
```

There is no matrix fallback in the cloud: when Qdrant is empty the response is
`engine: "none"` and the player shows no recommendations. Run the local indexer
and publish once to populate the vectors.

## Where state lives

| State | Home | Writer |
| --- | --- | --- |
| Committed tracks (title, artist, lyrics, language) | Atlas `songs` | `local-indexer` |
| Index statistics + `revision` | Atlas `index_stats` | `local-indexer` |
| Resolved media durations | Atlas `media_durations` | `python-backend` (player metadata only) |
| Qwen3-Embedding-0.6B vectors (1024-dim) | Qdrant `lirify_lyrics_qwen3` | `local-indexer` |
| In-memory terms / TF-IDF / similarity | process memory of `local-indexer` | rebuilt by `core.py` |
| Listening/search history, playback clock | browser `localStorage` | browser |

Nothing is written to disk by any container. There are no vocabulary or
inverted-index files: `core.py` keeps them in memory and the cloud never needs
them.

## gRPC surface

`proto/lirify.proto` is still the single contract, generated into Python, Go and
TypeScript by `scripts/gen_proto.sh` and drift-checked in CI.

| Call | Consumer | Cloud behaviour |
| --- | --- | --- |
| `Search`, `Recommend`, `GetTrack`, `ListTracks`, `GetLyrics`, `Stream` | astro | served from songs + Qdrant |
| `GetIndexStats`, `WatchIndexStats`, `GetFailedSongs`, `MatrixPreview` | go-webui | read-only; matrices are empty in the cloud |
| `IndexPlaylist`, `QueuePlaylists`, `ExtractVideoIds`, `RetryFailed`, `IndexPlaylistFromBot` | local-ui, agents | `UNIMPLEMENTED` in the cloud |
| `LirifyIndexerService.PublishToCloud` / `GetLocalIndex` | local-ui | only registered by `local-indexer` |

The local indexer implements the read RPCs too, so the same dashboard binary
works against either target (`DASHBOARD_MODE=local` adds the controls).

## Local database admin

`local-indexer` also exposes a small HTTP admin app (`admin_api.py` â†’
`db_admin.py`) used by the **Databases** panel in `local-ui`:

| Route | Effect |
| --- | --- |
| `GET/POST/PUT/DELETE /db/songsâ€¦` | Atlas song CRUD (keeps the in-memory index and the Qdrant point in sync) |
| `GET /db/vectors`, `DELETE /db/vectors/{id}`, `POST /db/vectors/{id}/embed` | Qdrant point CRUD / single re-embed |
| `POST /db/vectors/rebuild` | Re-embed every Atlas song over the current collection |
| `POST /db/vectors/reset` | Drop the collection, reload from Atlas, re-embed from zero |
| `POST /db/index/reload` | Drop the in-memory index and rehydrate terms from Atlas |

go-ui proxies these under `/api/db/*` in local mode (`ADMIN_API_URL`). The admin
port is bound to `127.0.0.1:8082` on the host and is never part of the cloud
deployment.

## Health and routes

`python-backend` owns `/health` (liveness), `/readyz` (index hydrated), `/stats`,
`/search`, `/recommend/{id}`, `/song/{id}`, `/songs`, `/tracks` and the read-only
player API. Index routes answer `403`. `go-webui` exposes `/api/stats`,
`/api/queue`, `/api/cache`, `/api/tracks`, `/api/events` and the readonly
`/api/*` surface; `/health` is always `200` and `/readyz` probes python-backend.

## Invariants

- The index is accumulative: jobs add tracks, they never reset the library.
- A track is committed only with non-empty lyrics; any language is indexable.
  `core.detectar_idiomas()` scans the lyrics line by line and Atlas stores both
  the primary ISO code (`language`) and the ordered unique list
  (`languages`).
- Duplicates are skipped per `video_id`.
- Only LLM embeddings are published to the cloud; matrices stay in the local
  process.
- `index_stats.revision` is bumped once per publish; the cloud replica re-reads
  songs when it changes.
- A capped load never prunes.

---

# Search and recommendation scoring

UPSpotify ranks lyrics-first. A query is embedded with the same model that
indexed the catalogue, then blended with title/artist overlap taken from
MongoDB. Every displayed percentage (result and "similar songs") is this
weighted score, bounded to `[0, 1]`.

## Formula

For a query `q` and a song `s`:

```
score(q, s) = 0.85 Â· cos(E(q), E(s))          # lyrics, LLM embedding
            + 0.10 Â· J(tokens(q), tokens(title(s)))    # song name
            + 0.05 Â· J(tokens(q), tokens(artist(s)))   # artist
```

| Term | Where it comes from |
| --- | --- |
| `E(Â·)` | `Qwen/Qwen3-Embedding-0.6B`, 1024 dims, L2-normalised. Song vectors are written by `local-indexer` to Qdrant (`lirify_lyrics_qwen3`); the query is embedded by `python-backend` (Workers AI in the cloud, the local indexer locally). |
| `tokens(x)` | lowercase word tokens (`[^\W\d_]+`); the same tokenizer feeds the Jaccard terms. |
| `title`, `artist` | MongoDB Atlas `songs.track`/`songs.title` and `songs.artist`, hydrated into `STATE` at boot/reload (`main.load_state`). Qdrant only stores vectors, so the names/artists must come from Atlas. |
| `J(A, B)` | Jaccard: `|A âˆ© B| / |A âˆª B|` (`1.0` if both are empty, `0.0` if only one is). |
| Weights | `main.WEIGHTS = {"name": 0.10, "artist": 0.05, "lyrics": 0.85}`. They sum to 1, so the score is a percentage. |

Recommendations for a returned song `r` use the same blend against `r` (not the
query), and exclude the ten results:

```
score(r, c) = 0.85 Â· cos(E(r), E(c)) + 0.10 Â· J(title(r), title(c)) + 0.05 Â· J(artist(r), artist(c))
```

## Query encoding (instruction-aware model)

Qwen3-Embedding is **instruction-aware and asymmetric**: the stored documents
(the lyrics) are embedded as plain text, while a search query must carry a task
instruction. Without it the vectors collapse toward a shared direction and
unrelated lyrics dominate.

Prompt engineering was measured against the live collection. Two tasks are now
queried per search and the weighted score is fused per song (max):

```
Instruct: Retrieve the song that contains this lyric fragment
Query: <text>

Instruct: Given a web search query, retrieve relevant passages that answer the
query; order the results by relevance
Query: <text>
```

The second task explicitly states that **the order of the results matters**.

Measured weighted ranks (`rank@1` per query; lower is better):

| Query (target) | no instruct | old prompt | exact-fragment task | relevance+order task | fused (current) |
| --- | --- | --- | --- | --- | --- |
| â€œOye, cariÃ±o, solo pienso en tiâ€ â†’ Lo Que Siento | 39 | 5 | **1** | 3 | **1** |
| â€œDreaming of you when I'm aloneâ€ â†’ Lo Que Siento | 6 | 1 | **1** | 1 | **1** |
| â€œAmor completoâ€ â†’ Amor Completo | 3 | 1 | **1** | 1 | **1** |
| â€œQue probar un primer besoâ€¦â€ â†’ Amor Completo | 8 | 1 | **1** | 1 | **1** |
| â€œRecuerdo poco a pocoâ€ â†’ Fuimos Amor | 3 | 2 | **2** | 3 | **2** |
| â€œLa ingrataâ€ â†’ La ingrata | 1 | 1 | **1** | 1 | **1** |
| â€œNo me digas que me quieresâ€ â†’ La ingrata | 22 | 43 | 46 | **4** | 16 |

Fusion by max keeps the best rank of either task: it fixes distinctive lyric
lines without losing title queries. Very common phrases still share the top with
several songs (many lyrics contain â€œno me digas que me quieresâ€); the dense
embedding cannot separate them perfectly, which is a property of phrase
frequency, not of the weights.

`QUERY_EMBED_INSTRUCT` overrides the tasks as a pipe-separated list,
e.g. `"task A|task B"`; an empty value disables the instruction (plain query).
Changing the instruction changes only the query vectors, so no reindex is
needed. Each search costs one embedding request per task.

## Exact title candidates

A song whose normalized title equals the query (case- and accent-insensitive,
whole title only) is **guaranteed to be a candidate**, even when it falls
outside the vector top-K: its stored embedding is fetched from Qdrant and
compared with the query vectors. It is **not** pinned at 100 %; it is scored with
the same formula as everything else, so a 100 % result would still require a
perfect lyrics cosine *and* a perfect artist match. The row carries
`exact: true` only for the tooltip.

Example (`hoy`): the song â€œHoyâ€ scores `0.85 Â· 0.6142 + 0.10 Â· 1.0 + 0.05 Â· 0 =
0.6221`, so the UI shows 62,2 % â€” not 100 %.

## Block diagram

```
                       â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
  query â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–¶â”‚ embed(q)  Qwen3-0.6B (1024d) â”‚
                       â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
                                       â”‚ E(q)
                       â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
                       â”‚ Qdrant lirify_lyrics_qwen3   â”‚
                       â”‚ cosine top-K (K = 4 Â· limit) â”‚
                       â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
                                       â”‚ (video_id, cos)
        â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¼â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
        â”‚                              â”‚                              â”‚
â”Œâ”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”            â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”€â”          â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”
â”‚ MongoDB Atlas  â”‚            â”‚ main._jaccard    â”‚          â”‚ weighted score   â”‚
â”‚ songs.track    â”‚â”€â”€tokensâ”€â”€â”€â–¶â”‚ query vs title   â”‚â”€0.10â”€â”€â”€â”€â–¶â”‚ 0.85Â·cos         â”‚
â”‚ songs.artist   â”‚â”€â”€tokensâ”€â”€â”€â–¶â”‚ query vs artist  â”‚â”€0.05â”€â”€â”€â”€â–¶â”‚ + 0.10Â·name      â”‚
â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜            â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜          â”‚ + 0.05Â·artist    â”‚
                                                            â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”˜
                                                                      â”‚ sort desc
                                                       â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–¼â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
                                                       â”‚ top 10 + snippet            â”‚
                                                       â”‚ recommend(seed) â†’ 3 songs   â”‚
                                                       â”‚ excluding those top 10      â”‚
                                                       â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
```

## Pseudocode

```
function search(query, limit = 10):
    q_tokens  = tokens(query)
    q_vector  = embed(query)                    # Qwen3-Embedding-0.6B
    candidates = qdrant.search(q_vector, limit * 4)

    for song in songs:
        if normalize(song.title) == normalize(query):
            ensure song is a candidate (fetch its vector if outside the top-K)
            mark it exact = true

    results = []
    for (song, cosine) in candidates:
        name_j   = jaccard(q_tokens, tokens(song.track))
        artist_j = jaccard(q_tokens, tokens(song.artist))
        score    = 0.85 * cosine + 0.10 * name_j + 0.05 * artist_j
        results.append(song with score, cosine, name_j, artist_j)

    sort results by score descending
    return results[0:limit]


function recommend(seed_video_id, limit = 3):
    seed = songs[seed_video_id]
    neighbours = qdrant.neighbours(seed.vector, limit * 3)
    for candidate in neighbours:
        score = 0.85 * candidate.cosine
              + 0.10 * jaccard(tokens(seed.track), tokens(candidate.track))
              + 0.05 * jaccard(tokens(seed.artist), tokens(candidate.artist))
    return top `limit` by score


function course_search(query):
    results = search(query, CANDIDATE_LIMIT = 60)
    top10   = results[0:10]
    for song in top10:
        song.snippet = best_line(song.lyrics, query)
        song.recommendations = recommend(song.id, 13)
                               .filter(not in top10)
                               .take(3)
    return top10
```

## Capped replicas (Cloud Run)

The serving replica keeps at most `MAX_INDEXED_SONGS` rows in `STATE`, while
Qdrant holds every published vector. A vector can therefore match a song that
the capped load skipped. `main.hydrate_songs()` fetches those ids from Atlas in
one `$in` query (bounded cache, 512 rows) and `main.song_meta()` falls back to a
single fetch, so search, recommendations and the player never drop a legitimate
result. Locally `MAX_INDEXED_SONGS=-1`, so the whole library is already in
memory.

## Where the code lives

| Step | File |
| --- | --- |
| Weights + weighted search/recommend | `services/api/app/main.py` (`WEIGHTS`, `search`, `recommend_songs`) |
| Atlas hydration (titles/artists) | `services/api/app/main.py` (`load_state`), `store.py` |
| Qdrant cosine | `services/api/app/vector.py` (`search_vector`, `neighbours`) |
| Top-10 + snippet + 3 recommendations | `services/api/app/course_search.py` |
| HTTP surface | `services/api/app/player_api.py` (`/api/player/course-search`) |
| UI (percentage + tooltip breakdown) | `services/web/src/lib/course-view.ts` |

When no query embedder is configured (`QUERY_EMBEDDINGS = false`) search falls
back to lexical matching over titles, artists and lyrics, and `course_search`
displays a bounded lexical cosine instead so the percentage is still 0â€“100 %.
See [`QUERY_EMBEDDINGS.md`](QUERY_EMBEDDINGS.md) to enable the embedder.

## Project bonuses

- **Literal 5 â€” spoken lyric fragment.** The search boxes have a microphone
  button using the browser Web Speech API (`services/web/src/lib/dictation.ts`).
  The live transcript fills the input and the final transcript runs the same
  query pipeline; no audio reaches this backend.
- **Literal 6 â€” LLM embedding.** The cosine term is a Qwen3-Embedding-0.6B
  vector comparison (a small LLM embedding model), not TF-IDF, so the LLM bonus
  applies to both results and recommendations.

---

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
| `QUERY_EMBED_URL` | Base URL of the local indexer admin app (`â€¦/db/embed`). Preferred when the API can reach the laptop. |
| `QUERY_EMBED_TIMEOUT` | Seconds for that HTTP call (default `10`). |
| `CF_ACCOUNT_ID` | Cloudflare account id (Workers AI). |
| `CF_API_TOKEN` | Cloudflare API token with **Workers AI: Read**. |
| `CF_EMBED_MODEL` | `@cf/qwen/qwen3-embedding-0.6b` (must match the indexed vectors). |
| `CF_EMBED_TIMEOUT` | Seconds for the Workers AI call (default `20`). |

`QUERY_EMBEDDINGS` is derived: it is on when `QUERY_EMBED_URL` is set **or** both
Cloudflare values are set. `QUERY_EMBED_URL` wins when both are configured.

---

## Option A â€” local indexer (`QUERY_EMBED_URL`)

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
   # a cosine in ~0.4â€“0.8, matching lyrics_similarity
   ```

Cloud Run cannot reach the laptop, so this option only applies to the local
stack (or a tunnel â€” do **not** expose the admin app publicly).

---

## Option B â€” Cloudflare Workers AI (Cloud Run)

Workers AI serves the same model family (`@cf/qwen/qwen3-embedding-0.6b`,
1024 dims), so vectors stay in the same space. No reindex is needed.

1. **Create the token.** Cloudflare dashboard â†’ **Workers AI** â†’ **Use REST API**
   â†’ create an API token with `Workers AI: Read` (account-scoped). Copy the
   **Account ID** shown on the same page and the token secret.

2. **Verify it before touching the deployment** (from the repo root):

   ```bash
   export CLOUDFLARE_ACCOUNT_ID=<account-id>
   export CLOUDFLARE_API_TOKEN=<token>
   scripts/local/verify_cloudflare_embed.py "amor de verano" "winter love"
   ```

   It prints the vector size (must be **1024**), the equivalent `curl`, and the
   cosine matrix. If the size differs, the collection and the model do not
   match â€” do not continue.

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

4. **Re-run the deploy** (push to `main`, or Actions â†’ *Deploy Lirify to Cloud
   Run* â†’ Run workflow). With both values present the API logs the provider as
   `cloudflare`.

5. **Verify production.** The API is private; the simplest check is the site:
   search a phrase and confirm the percentages are in the ~40â€“80 % range and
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
  and asymmetric (documents are plain). `python-backend` queries two tasks â€” one
  for exact lyric fragments, one for passage relevance with explicit ordering â€”
  and fuses the weighted score per song (max). `QUERY_EMBED_INSTRUCT` overrides
  them as a pipe-separated list (`"task A|task B"`); empty disables the prefix.
  See [`SCORING.md`](SCORING.md) for the measured prompt comparison.
- **Percentages.** Cosine values are not uniform: short lyric queries typically
  land between 0.4 and 0.8 because Qwen embeddings share a common direction
  (anisotropy). Do not read them as â€œfraction of the song matchedâ€.
- **Cost/latency.** One embedding request per search. Workers AI has a free
  daily allocation and then per-token pricing; the local model is free but runs
  on the laptop.
- **Timeouts.** `QUERY_EMBED_TIMEOUT` defaults to 10 s,
  `CF_EMBED_TIMEOUT` to 20 s. A failure is logged and the request falls back to
  lexical automatically; it never fails the search.
- **Changing the model or dimension** still requires a new
  `QDRANT_COLLECTION` plus a full publish. Only switch to a 1024-dim embedding
  model; `vector.py` refuses a collection with a different size.

---

# MongoDB schema

`local-indexer` is the only writer of index state: it publishes songs and bumps
`index_stats.revision` through `core.publicar()`. The Cloud Run `python-backend`
is read-only and refuses every index write at the `store.py` boundary (resolved
media durations remain an allowed player-metadata write). Documents are
Mongo-native (`_id`) with camelCase fields, `schemaVersion` and
`createdAt`/`updatedAt` timestamps.

`services/api/app/store.py` creates the collections, `$jsonSchema` validators
(`validationLevel: moderate`, `validationAction: warn`) and indexes on boot, so a
fresh Atlas M0 cluster needs no manual setup.

`jobs`, `stashes`, `lyrics_cache`, `failed_songs` and the two `bot_*` collections
are legacy: the standalone indexer keeps jobs in memory and has no retry ledger.
They are listed below because the schema layer still defines them.

```js
// docs/mongo/lirify.models.js â€” reference Mongoose models (not used at runtime)
import mongoose from "mongoose";

const opts = { timestamps: true, versionKey: false };

const Song = mongoose.model("Song", new mongoose.Schema({
  videoId:       { type: String, required: true, unique: true, match: /^[A-Za-z0-9_-]{11}$/ },
  title:         { type: String, required: true },   // normalised track title
  youtubeTitle:  { type: String, default: "" },
  artist:        { type: String, default: "" },
  language:      { type: String, required: true },   // primary label; any language indexed
  languages:     { type: [String], default: [] },    // every language detected line by line
  lyrics:        { type: String, required: true },
  backend:       { type: String, default: "" },      // lyrics provider that resolved it
  duration:      { type: Number, default: null },
  schemaVersion: { type: Number, default: 1 },
}, opts));

const LyricsCache = mongoose.model("LyricsCache", new mongoose.Schema({
  videoId:      { type: String, required: true, unique: true },
  title:        { type: String, default: "" },
  youtubeTitle: { type: String, default: "" },
  artist:       { type: String, default: "" },
  language:     { type: String, default: "" },
  lyrics:       { type: String, required: true },
  backend:      { type: String, default: "" },
  cachedAt:     { type: Date, default: Date.now },
  schemaVersion:{ type: Number, default: 1 },
}, { versionKey: false }));

const FailedSong = mongoose.model("FailedSong", new mongoose.Schema({
  videoId:  { type: String, required: true, unique: true },
  title:    { type: String, default: "" },
  artist:   { type: String, default: "" },
  duration: { type: Number, default: null },
  attempts: { type: Number, default: 0 },
  reason:   { type: String, default: "no lyrics" },
  lastTry:  { type: Date, default: Date.now },
  schemaVersion: { type: Number, default: 1 },
}, { versionKey: false }));

const Job = mongoose.model("Job", new mongoose.Schema({
  jobId:   { type: String, required: true, unique: true },
  action:  { type: String, enum: ["queue", "index", "extract", "retry_failed"], default: "queue" },
  url:     { type: String, default: "" },
  limit:   { type: Number, default: null },
  status:  { type: String, required: true },  // queued|indexing|matrix_pending|committed|skipped|error|retry_wait
  stage:   { type: String, default: "" },
  attempts:{ type: Number, default: 0 },
  error:   { type: String, default: null },
  errorCode:{ type: String, default: null },  // bot_api.classify_playlist_error
  retryMode:{ type: String, default: null },  // never | agent-jitter
  added:   { type: Number, default: 0 },
  source:  { type: String, default: "manual" }, // go-webui | bot:<name> | manual
  batchId: { type: String, default: null },
  lastEvent: { type: String, default: null },
  schemaVersion: { type: Number, default: 1 },
}, opts));

const Stash = mongoose.model("Stash", new mongoose.Schema({
  jobId: { type: String, required: true, unique: true },
  songs: { type: [mongoose.Schema.Types.Mixed], required: true },
  stash: { type: mongoose.Schema.Types.Mixed, required: true }, // {index, terms, tokens, docs}
  createdAt: { type: Date, default: Date.now },
  schemaVersion: { type: Number, default: 1 },
}, { versionKey: false }));

const IndexStats = mongoose.model("IndexStats", new mongoose.Schema({
  _id:   { type: String, default: "global" },
  build: { type: mongoose.Schema.Types.Mixed, required: true },
  updatedAt: { type: Date, default: Date.now },
  schemaVersion: { type: Number, default: 1 },
}, { versionKey: false }));

const MediaDuration = mongoose.model("MediaDuration", new mongoose.Schema({
  videoId:  { type: String, required: true, unique: true },
  duration: { type: Number, required: true },
  updatedAt:{ type: Date, default: Date.now },
}, { versionKey: false }));

const BotRateLimit = mongoose.model("BotRateLimit", new mongoose.Schema({
  _id:     { type: String, required: true },  // "bot:<sha256(key)[:32]>"
  count:   { type: Number, default: 0 },
  resetAt: { type: Date, required: true },    // TTL index, expireAfterSeconds = 0
}, { versionKey: false }));

const BotIdempotency = mongoose.model("BotIdempotency", new mongoose.Schema({
  _id:     { type: String, required: true },  // client Idempotency-Key or bot:sha(url)
  jobId:   { type: String, required: true },
  createdAt: { type: Date, default: Date.now }, // TTL index, 7 days
}, { versionKey: false }));
```

## Collection and index summary

| Collection | Unique index | Other indexes | TTL |
| --- | --- | --- | --- |
| `songs` | `videoId` | `language` | â€” |
| `lyrics_cache` | `videoId` | â€” | â€” |
| `failed_songs` | `videoId` | `lastTry` | â€” |
| `jobs` | `jobId` | `status`, `createdAt` | â€” |
| `stashes` | `jobId` | â€” | â€” |
| `index_stats` | `_id = "global"` | â€” | â€” |
| `media_durations` | `videoId` | â€” | â€” |
| `bot_rate_limits` | `_id` | â€” | `resetAt` + 1 h |
| `bot_idempotency` | `_id` | `createdAt` | `createdAt` + 7 d |

## Size planning (M0 = 512 MB)

A track with a 4 KB lyric blob is â‰ˆ 5 KB in BSON; 1000 tracks â‰ˆ 5 MB. The
`lyrics_cache` mirrors successful lookups (another â‰ˆ 7.5 MB) and `stashes` are
transient. An M0 cluster is comfortably large for several thousand tracks.

## Index statistics document

`index_stats` stores the last computed `build` object:

```json
{
  "songs_indexed": 412,
  "video_ids": 412,
  "vocabulary_size": 18234,
  "inverted_terms": 18234,
  "lyrics_tokens": 138294,
  "languages": {"en": 377, "es": 35},
  "detected_languages": {"en": 390, "es": 48, "fr": 6},
  "backends": {"lrclib": 260, "boidu": 152},
  "embedding_model": "Qwen/Qwen3-Embedding-0.6B",
  "embedding_dim": 1024,
  "embedding_provider": "sentence-transformers"
}
```

It is rewritten on every publish together with `revision`. Only counts and
embedding metadata are stored: no matrices ever reach Atlas or Qdrant, and the
cloud replica reads this document for `/stats`.

