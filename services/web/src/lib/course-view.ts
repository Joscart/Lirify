import { api } from "./api";
import { emit } from "./bus";
import { createDictation, dictationSupported } from "./dictation";
import { escapeHtml, highlight } from "./format";
import { iconMarkup } from "./icons";
import { text } from "./locale";
import type { CourseMatch, CourseResult, CourseSearchPayload, SearchMode, Track } from "./types";

function fmtPercent(value: number): string {
  return new Intl.NumberFormat(text("es-EC", "en-US"), {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(value);
}

/** Tooltip with the weighted comparison behind a percentage. */
function scoreBreakdown(track: Track, prefix?: string): string {
  const label = track.exact
    ? text("Coincidencia exacta de título", "Exact title match")
    : prefix;
  if (typeof track.lyrics_similarity !== "number") {
    const fallback = text(
      "Similitud léxica entre la consulta y la letra",
      "Lexical similarity between the query and the lyrics",
    );
    return label ? `${label}: ${fallback}` : fallback;
  }
  const percent = (value?: number) => fmtPercent(value || 0);
  const detail = text(
    `0,85·letra ${percent(track.lyrics_similarity)} + 0,10·título ${percent(track.name_similarity)} + 0,05·artista ${percent(track.artist_similarity)}`,
    `0.85·lyrics ${percent(track.lyrics_similarity)} + 0.10·title ${percent(track.name_similarity)} + 0.05·artist ${percent(track.artist_similarity)}`,
  );
  return label ? `${label}: ${detail}` : detail;
}

function renderExplainBars(track: Track): string {
  if (typeof track.lyrics_similarity !== "number") return "";
  const lyr = Math.round((track.lyrics_similarity || 0) * 100);
  const tit = Math.round((track.name_similarity || 0) * 100);
  const art = Math.round((track.artist_similarity || 0) * 100);
  return `
    <details class="score-explain">
      <summary>${text("¿Por qué coincide?", "Why it matches")}</summary>
      <div class="score-bars">
        <div class="score-bar-row">
          <span>${text("Letra (85%)", "Lyrics (85%)")}</span>
          <div class="score-bar-track"><div class="score-bar-fill" style="width:${lyr}%"></div></div>
          <span class="score-bar-val">${fmtPercent(track.lyrics_similarity)}</span>
        </div>
        <div class="score-bar-row">
          <span>${text("Título (10%)", "Title (10%)")}</span>
          <div class="score-bar-track"><div class="score-bar-fill" style="width:${tit}%"></div></div>
          <span class="score-bar-val">${fmtPercent(track.name_similarity || 0)}</span>
        </div>
        <div class="score-bar-row">
          <span>${text("Artista (5%)", "Artist (5%)")}</span>
          <div class="score-bar-track"><div class="score-bar-fill" style="width:${art}%"></div></div>
          <span class="score-bar-val">${fmtPercent(track.artist_similarity || 0)}</span>
        </div>
      </div>
    </details>`;
}

export function renderModeSwitch(
  activeMode: SearchMode,
  onSelect: (mode: SearchMode) => void,
): HTMLElement {
  const wrap = document.createElement("div");
  wrap.className = "ml-mode-switch";
  wrap.setAttribute("role", "group");
  wrap.setAttribute("aria-label", text("Motor de búsqueda ML", "ML search engine"));
  const options: Array<{ mode: SearchMode; label: string }> = [
    { mode: "auto", label: text("Semántico (LLM)", "Semantic (LLM)") },
    { mode: "tfidf", label: text("Clásico (TF-IDF)", "Classic (TF-IDF)") },
  ];
  for (const opt of options) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `ml-mode-btn ${activeMode === opt.mode || (opt.mode === "auto" && activeMode === "llm") ? "is-active" : ""}`;
    btn.dataset.mlMode = opt.mode;
    btn.setAttribute("aria-pressed", String(activeMode === opt.mode || (opt.mode === "auto" && activeMode === "llm")));
    btn.textContent = opt.label;
    btn.addEventListener("click", () => onSelect(opt.mode));
    wrap.append(btn);
  }
  return wrap;
}

export function courseLanding(
  search: (query: string, mode?: SearchMode) => void,
  activeMode: SearchMode = "auto",
  onModeChange?: (mode: SearchMode) => void,
): HTMLElement {
  const landing = document.createElement("section");
  landing.className = "course-landing";
  let currentMode: SearchMode = activeMode;
  landing.innerHTML = `
    <div class="page-head"><div>
      <h1>${text("Encuentra una canción por su letra", "Find a song by its lyrics")}</h1>
      <p>${text("Escribe una frase, emoción o verso incompleto, o usa tu voz para buscar en el catálogo.", "Enter a remembered line, mood or spoken lyric fragment to search the catalogue.")}</p>
    </div></div>
    <form class="course-form" role="search">
      <label class="sr-only" for="course-query">${text("Palabra o frase de la canción", "Word or phrase from the song")}</label>
      <input id="course-query" type="search" name="q" maxlength="200" required autocomplete="off" spellcheck="false" enterkeyhint="search" placeholder="${text("Vivo por amarte", "Somewhere in the night")}" />
      <button type="button" class="btn btn-outline" id="course-dictate" aria-label="${text("Dictar búsqueda", "Dictate search")}" aria-pressed="false" data-tip="${text("Dictar por micrófono", "Dictate with microphone")}" hidden>${iconMarkup("mic", "", 18)}<span class="sr-only">${text("Dictar", "Dictate")}</span></button>
      <button type="button" class="btn btn-outline" id="course-audio-btn" aria-label="${text("Subir clip de audio", "Upload audio clip")}" data-tip="${text("Transcribir audio (Whisper)", "Transcribe audio clip (Whisper)")}">${iconMarkup("upload", "", 18)}</button>
      <input type="file" id="course-audio-file" accept="audio/*" hidden />
      <button type="submit" class="btn btn-primary">${iconMarkup("search", "", 18)} ${text("Buscar", "Search")}</button>
    </form>
    <div class="ml-toolbar">
      <div class="course-examples"><span>${text("Prueba con", "Try")}</span>
        <button type="button" class="chip" value="Vivo por amarte">Vivo por amarte</button>
        <button type="button" class="chip" value="corazón">corazón</button>
        <button type="button" class="chip" value="midnight">midnight</button>
      </div>
      <div id="ml-mode-slot"></div>
    </div>
    <section id="course-catalogue" class="course-catalogue">
      <div class="shelf-head"><div><h2>${text("Tu catálogo", "Your catalogue")}</h2></div>
      <a class="shelf-link" href="#/library">${text("Ver todas", "View all")}</a></div>
      <div id="course-catalogue-content" role="status" class="muted">${text("Cargando canciones…", "Loading songs…")}</div>
    </section>
    <a class="btn btn-outline" href="#/import">${iconMarkup("plus", "", 18)} ${text("Agregar una canción o playlist al catálogo", "Add a song or playlist to the catalogue")}</a>`;

  const modeSlot = landing.querySelector<HTMLElement>("#ml-mode-slot")!;
  const mountModeSwitch = () => {
    modeSlot.replaceChildren(
      renderModeSwitch(currentMode, (next) => {
        currentMode = next;
        onModeChange?.(next);
        mountModeSwitch();
      }),
    );
  };
  mountModeSwitch();

  const form = landing.querySelector<HTMLFormElement>("form")!;
  const input = form.querySelector<HTMLInputElement>("input")!;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (input.value.trim()) search(input.value.trim(), currentMode);
  });
  for (const button of landing.querySelectorAll<HTMLButtonElement>(".course-examples button")) {
    button.addEventListener("click", () => search(button.value, currentMode));
  }

  const audioBtn = landing.querySelector<HTMLButtonElement>("#course-audio-btn");
  const audioFile = landing.querySelector<HTMLInputElement>("#course-audio-file");
  audioBtn?.addEventListener("click", () => audioFile?.click());
  audioFile?.addEventListener("change", async () => {
    const file = audioFile.files?.[0];
    if (!file) return;
    audioBtn!.disabled = true;
    emit("toast", text("Transcribiendo fragmento de audio…", "Transcribing audio clip…"));
    try {
      const res = await api.transcribe(file);
      if (res.text) {
        input.value = res.text;
        search(res.text, currentMode);
      } else {
        emit("toast", text("No se detectó letra hablada en el audio.", "No spoken lyrics detected in the clip."));
      }
    } catch (err) {
      emit("error", String((err as Error).message || err));
    } finally {
      audioBtn!.disabled = false;
      audioFile.value = "";
    }
  });

  const dictate = landing.querySelector<HTMLButtonElement>("#course-dictate");
  if (dictate) {
    if (!dictationSupported()) {
      dictate.hidden = true;
    } else {
      dictate.hidden = false;
      let submitTimer: number | undefined;
      const controller = createDictation({
        onText: (value) => {
          input.value = value;
        },
        onState: (listening) => {
          dictate.classList.toggle("is-listening", listening);
          dictate.setAttribute("aria-pressed", String(listening));
        },
        onFinal: (value) => {
          window.clearTimeout(submitTimer);
          submitTimer = window.setTimeout(() => {
            controller.stop();
            if (value.trim()) form.requestSubmit();
            else input.focus();
          }, 700);
        },
        onError: (message) => {
          dictate.classList.remove("is-listening");
          emit("toast", message);
        },
      });
      dictate.addEventListener("click", () => controller.toggle());
    }
  }
  return landing;
}

type RenderRow = (track: Track, index: number, queue: Track[], key: string) => HTMLElement;

function renderRecommendations(
  track: CourseResult,
  open: boolean,
  renderRow: RenderRow,
  fetchRecommendations?: () => Promise<{ recommendations: CourseMatch[] }>,
): HTMLElement {
  const details = document.createElement("details");
  details.className = "course-recommendations";
  const summary = document.createElement("summary");
  summary.textContent = text("Canciones similares", "Similar songs");
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  status.hidden = true;
  const recommendations = document.createElement("ul");
  details.append(summary, status, recommendations);

  function show(matches: CourseMatch[]): void {
    recommendations.replaceChildren(...matches.map((recommendation, index) => {
      const item = document.createElement("li");
      const row = renderRow(recommendation, index, matches, `course:similar:${track.id}`);
      const metadata = row.querySelector(".track-artist");
      if (metadata) {
        const score = document.createElement("span");
        score.className = "course-score-inline";
        score.textContent = fmtPercent(recommendation.score);
        score.title = scoreBreakdown(
          recommendation,
          text("Similitud con la canción principal", "Similarity to the main result"),
        );
        metadata.append(score);
      }
      item.append(row);
      return item;
    }));
    status.hidden = matches.length > 0;
    if (!matches.length) status.textContent = text("No hay canciones similares.", "No similar songs found.");
    else summary.textContent = `${matches.length} ${text("canciones similares", "similar songs")}`;
  }

  if (fetchRecommendations) {
    let loading = false;
    let loaded = false;
    const load = async () => {
      if (loaded || loading || !details.open) return;
      loading = true;
      status.hidden = false;
      status.textContent = text("Buscando canciones similares…", "Finding similar songs…");
      try {
        const response = await fetchRecommendations();
        if (details.isConnected) show(response.recommendations);
        loaded = true;
      } catch {
        status.textContent = text("No se pudieron cargar las canciones similares.", "Couldn't load similar songs.");
        const retry = document.createElement("button");
        retry.type = "button";
        retry.textContent = text("Reintentar", "Retry");
        retry.addEventListener("click", () => void load());
        status.append(" ", retry);
      } finally {
        loading = false;
      }
    };
    details.addEventListener("toggle", () => void load());
  } else {
    show(track.recommendations);
  }
  details.open = open;
  return details;
}

export function courseResults(
  payload: CourseSearchPayload,
  renderRow: RenderRow,
  activeMode: SearchMode = "auto",
  onModeSwitch?: (mode: SearchMode) => void,
): HTMLElement {
  const section = document.createElement("section");
  section.className = "course-results";
  const count = payload.results.length;
  const engineLabel =
    payload.engine === "tfidf"
      ? text("TF-IDF Coseno", "TF-IDF Cosine")
      : payload.engine === "embeddings"
        ? "Qwen3 LLM"
        : text("Léxico", "Lexical");

  section.innerHTML = `<header class="page-head"><div>
    <h1 id="course-results-title">“${escapeHtml(payload.query)}”</h1>
    <p><span>${count} ${count === 1 ? text("resultado", "result") : text("resultados", "results")}</span> <span class="engine-badge">${escapeHtml(engineLabel)}</span></p>
  </div><div class="page-actions" id="results-mode-slot"></div></header>`;

  if (onModeSwitch) {
    section.querySelector("#results-mode-slot")?.append(
      renderModeSwitch(activeMode, onModeSwitch),
    );
  }

  if (!count) {
    const empty = document.createElement("p");
    empty.className = "course-status";
    empty.textContent = payload.scanned
      ? text("No encontramos coincidencias en las letras. Prueba con otra frase.", "No lyric matches. Try another phrase.")
      : text("El catálogo está vacío. Agrega una canción o playlist para empezar.", "Your catalogue is empty. Add a song or playlist to get started.");
    section.append(empty);
    if (!payload.scanned) {
      const link = document.createElement("a");
      link.className = "btn btn-primary";
      link.href = "#/import";
      link.textContent = text("Agregar canción", "Add song");
      section.append(link);
    }
    return section;
  }
  const list = document.createElement("ol");
  list.className = "course-result-list";
  const excluded = payload.results.map((track) => track.id);
  const recommendationMode = payload.engine === "tfidf" ? "tfidf" : activeMode;
  payload.results.forEach((track, index) => {
    const row = document.createElement("li");
    row.className = "course-result";
    row.style.setProperty("--stagger", String(index));
    const article = document.createElement("article");
    article.append(renderRow(track, index, payload.results, "course:results"));
    const meta = document.createElement("div");
    meta.className = "course-match-meta";
    meta.innerHTML = `<div class="course-score-row">
      <span class="course-score" title="${escapeHtml(scoreBreakdown(track))}">${fmtPercent(track.score)} ${text("de similitud", "similarity")}</span>
      ${renderExplainBars(track)}
      </div>
      ${track.snippet ? `<blockquote class="course-lyric" lang="${track.language === "es" ? "es" : "en"}">“${highlight(track.snippet, payload.query)}”</blockquote>` : ""}`;
    article.append(meta);
    if (track.recommendations.length || payload.recommendations_deferred) {
      const request = payload.recommendations_deferred
        ? () => api.courseRecommendations(track.id, excluded, recommendationMode)
        : undefined;
      article.append(renderRecommendations(track, index === 0, renderRow, request));
    }
    row.append(article);
    list.append(row);
  });
  section.append(list);
  return section;
}
