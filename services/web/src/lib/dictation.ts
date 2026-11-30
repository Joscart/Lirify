/**
 * Browser dictation for the search inputs (Web Speech API).
 *
 * Speech recognition runs entirely in the browser: the microphone audio is sent
 * by the browser to its speech service, never to this application's backend.
 * The completed transcript feeds the normal search flow, so a remembered lyric
 * can be spoken instead of typed (project bonus: fragment-by-voice search).
 */

import { text } from "./locale";

interface RecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start(): void;
  stop(): void;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onresult: ((event: any) => void) | null;
}

type RecognitionCtor = new () => RecognitionLike;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const scope = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return scope.SpeechRecognition || scope.webkitSpeechRecognition || null;
}

export function dictationSupported(): boolean {
  return recognitionCtor() !== null;
}

export function dictationLanguage(): string {
  return typeof document !== "undefined" && document.documentElement.lang === "en"
    ? "en-US"
    : "es-EC";
}

export interface DictationOptions {
  lang?: string;
  /** Full transcript so far (committed + current interim). */
  onText?: (value: string) => void;
  /** Committed text whenever a chunk is finalized. */
  onFinal?: (value: string) => void;
  onState?: (listening: boolean) => void;
  onError?: (message: string) => void;
}

export interface DictationController {
  start(): void;
  stop(): void;
  toggle(): void;
  readonly listening: boolean;
}

export function createDictation(options: DictationOptions): DictationController {
  const Ctor = recognitionCtor();
  let recognition: RecognitionLike | null = null;
  let committed = "";
  let listening = false;

  function build(): RecognitionLike | null {
    if (!Ctor) return null;
    if (recognition) return recognition;
    const instance = new Ctor();
    instance.lang = options.lang || dictationLanguage();
    instance.continuous = true;
    instance.interimResults = true;
    instance.onstart = () => {
      listening = true;
      options.onState?.(true);
    };
    instance.onend = () => {
      listening = false;
      options.onState?.(false);
    };
    instance.onerror = (event) => {
      const code = event?.error || "";
      const message =
        code === "not-allowed" || code === "service-not-allowed"
          ? text("Permiso de micrófono denegado.", "Microphone permission denied.")
          : code === "no-speech"
            ? text("No se detectó voz. Inténtalo de nuevo.", "No speech detected. Try again.")
            : code === "audio-capture"
              ? text("No se encontró un micrófono.", "No microphone found.")
              : text("La dictación falló. Inténtalo de nuevo.", "Dictation failed. Try again.");
      options.onError?.(message);
    };
    instance.onresult = (event: any) => {
      let interim = "";
      let finalChunk = "";
      for (let index = event.resultIndex ?? 0; index < event.results.length; index += 1) {
        const result = event.results[index];
        const value = result?.[0]?.transcript || "";
        if (result?.isFinal) finalChunk += value;
        else interim += value;
      }
      if (finalChunk.trim()) {
        committed = `${committed} ${finalChunk.trim()}`.trim();
      }
      options.onText?.(`${committed} ${interim}`.trim());
      if (finalChunk.trim()) options.onFinal?.(committed);
    };
    recognition = instance;
    return recognition;
  }

  return {
    start() {
      const instance = build();
      if (!instance || listening) return;
      instance.lang = options.lang || dictationLanguage();
      committed = "";
      try {
        instance.start();
      } catch {
        /* already started */
      }
    },
    stop() {
      try {
        recognition?.stop();
      } catch {
        /* already stopped */
      }
    },
    toggle() {
      if (listening) this.stop();
      else this.start();
    },
    get listening() {
      return listening;
    },
  };
}
