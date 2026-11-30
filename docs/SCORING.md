# Search and recommendation scoring

UPSpotify ranks lyrics-first. A query is embedded with the same model that
indexed the catalogue, then blended with title/artist overlap taken from
MongoDB. Every displayed percentage (result and "similar songs") is this
weighted score, bounded to `[0, 1]`.

## Formula

For a query `q` and a song `s`:

```
score(q, s) = 0.85 · cos(E(q), E(s))          # lyrics, LLM embedding
            + 0.10 · J(tokens(q), tokens(title(s)))    # song name
            + 0.05 · J(tokens(q), tokens(artist(s)))   # artist
```

| Term | Where it comes from |
| --- | --- |
| `E(·)` | `Qwen/Qwen3-Embedding-0.6B`, 1024 dims, L2-normalised. Song vectors are written by `local-indexer` to Qdrant (`lirify_lyrics_qwen3`); the query is embedded by `python-backend` (Workers AI in the cloud, the local indexer locally). |
| `tokens(x)` | lowercase word tokens (`[^\W\d_]+`); the same tokenizer feeds the Jaccard terms. |
| `title`, `artist` | MongoDB Atlas `songs.track`/`songs.title` and `songs.artist`, hydrated into `STATE` at boot/reload (`main.load_state`). Qdrant only stores vectors, so the names/artists must come from Atlas. |
| `J(A, B)` | Jaccard: `|A ∩ B| / |A ∪ B|` (`1.0` if both are empty, `0.0` if only one is). |
| Weights | `main.WEIGHTS = {"name": 0.10, "artist": 0.05, "lyrics": 0.85}`. They sum to 1, so the score is a percentage. |

Recommendations for a returned song `r` use the same blend against `r` (not the
query), and exclude the ten results:

```
score(r, c) = 0.85 · cos(E(r), E(c)) + 0.10 · J(title(r), title(c)) + 0.05 · J(artist(r), artist(c))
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
| “Oye, cariño, solo pienso en ti” → Lo Que Siento | 39 | 5 | **1** | 3 | **1** |
| “Dreaming of you when I'm alone” → Lo Que Siento | 6 | 1 | **1** | 1 | **1** |
| “Amor completo” → Amor Completo | 3 | 1 | **1** | 1 | **1** |
| “Que probar un primer beso…” → Amor Completo | 8 | 1 | **1** | 1 | **1** |
| “Recuerdo poco a poco” → Fuimos Amor | 3 | 2 | **2** | 3 | **2** |
| “La ingrata” → La ingrata | 1 | 1 | **1** | 1 | **1** |
| “No me digas que me quieres” → La ingrata | 22 | 43 | 46 | **4** | 16 |

Fusion by max keeps the best rank of either task: it fixes distinctive lyric
lines without losing title queries. Very common phrases still share the top with
several songs (many lyrics contain “no me digas que me quieres”); the dense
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

Example (`hoy`): the song “Hoy” scores `0.85 · 0.6142 + 0.10 · 1.0 + 0.05 · 0 =
0.6221`, so the UI shows 62,2 % — not 100 %.

## Block diagram

```
                       ┌──────────────────────────────┐
  query ──────────────▶│ embed(q)  Qwen3-0.6B (1024d) │
                       └───────────────┬──────────────┘
                                       │ E(q)
                       ┌───────────────▼──────────────┐
                       │ Qdrant lirify_lyrics_qwen3   │
                       │ cosine top-K (K = 4 · limit) │
                       └───────────────┬──────────────┘
                                       │ (video_id, cos)
        ┌──────────────────────────────┼──────────────────────────────┐
        │                              │                              │
┌───────▼────────┐            ┌────────▼─────────┐          ┌─────────▼────────┐
│ MongoDB Atlas  │            │ main._jaccard    │          │ weighted score   │
│ songs.track    │──tokens───▶│ query vs title   │─0.10────▶│ 0.85·cos         │
│ songs.artist   │──tokens───▶│ query vs artist  │─0.05────▶│ + 0.10·name      │
└────────────────┘            └──────────────────┘          │ + 0.05·artist    │
                                                            └─────────┬────────┘
                                                                      │ sort desc
                                                       ┌──────────────▼──────────────┐
                                                       │ top 10 + snippet            │
                                                       │ recommend(seed) → 3 songs   │
                                                       │ excluding those top 10      │
                                                       └─────────────────────────────┘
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
displays a bounded lexical cosine instead so the percentage is still 0–100 %.
See [`QUERY_EMBEDDINGS.md`](QUERY_EMBEDDINGS.md) to enable the embedder.

## Project bonuses

- **Literal 5 — spoken lyric fragment.** The search boxes have a microphone
  button using the browser Web Speech API (`services/web/src/lib/dictation.ts`).
  The live transcript fills the input and the final transcript runs the same
  query pipeline; no audio reaches this backend.
- **Literal 6 — LLM embedding.** The cosine term is a Qwen3-Embedding-0.6B
  vector comparison (a small LLM embedding model), not TF-IDF, so the LLM bonus
  applies to both results and recommendations.
