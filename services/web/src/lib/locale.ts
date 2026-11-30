export type Language = "es" | "en";

export const LANGUAGE_COOKIE = "upspotify-language";

export function resolveLanguage(url: URL, saved?: string): Language {
  const requested = url.searchParams.get("lang");
  if (requested === "en" || requested === "es") return requested;
  return saved === "en" ? "en" : "es";
}

export function translator(language: Language) {
  return (es: string, en: string) => (language === "en" ? en : es);
}

export function getLanguage(): Language {
  if (typeof document !== "undefined" && document.documentElement.lang === "en") {
    return "en";
  }
  return "es";
}

export function setLanguage(next: Language): Language {
  const lang: Language = next === "en" ? "en" : "es";
  if (typeof document !== "undefined") {
    document.documentElement.lang = lang;
    document.cookie = `${LANGUAGE_COOKIE}=${lang}; path=/; max-age=31536000; SameSite=Lax`;
    try {
      const current = new URL(location.href);
      if (current.searchParams.has("lang")) {
        current.searchParams.delete("lang");
        history.replaceState(null, "", current.href);
      }
    } catch {}
  }
  return lang;
}

export function text(es: string, en: string): string {
  return getLanguage() === "en" ? en : es;
}

export function inLanguage(url: string, locale: Language): string {
  const target = new URL(url, location.origin);
  target.searchParams.set("lang", locale);
  return target.href;
}
