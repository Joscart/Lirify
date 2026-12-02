import { emit } from "./bus";
import { text } from "./locale";
import { lyrics } from "./lyrics";
import { player } from "./player";

const byId = <T extends HTMLElement = HTMLElement>(id: string) =>
  document.getElementById(id) as T | null;
const focusable = [
  "a[href]", "button:not(:disabled)", "input:not(:disabled)",
  "select:not(:disabled)", "textarea:not(:disabled)", "[tabindex]:not([tabindex='-1'])",
].join(",");

interface TheaterEffects {
  beforeOpen(): void;
  setCover(img: HTMLImageElement, fallback: null, primary: string, secondary: string): void;
}

export function createTheater({ beforeOpen, setCover }: TheaterEffects) {
  let opener: HTMLElement | null = null;
  const inertBackground = new Set<HTMLElement>();

  function isOpen(): boolean {
    return document.body.dataset.theater === "open";
  }

  function setOpen(open: boolean, openedBy?: HTMLElement): void {
    const overlay = byId("theater");
    if (!overlay || open === isOpen()) return;
    if (open) {
      opener = openedBy ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null);
      beforeOpen();
      document.body.dataset.theater = "open";
      overlay.inert = false;
      overlay.setAttribute("aria-hidden", "false");
      for (const child of document.body.children) {
        if (!(child instanceof HTMLElement) || child === overlay || child.inert || child.id === "toasts") continue;
        child.inert = true;
        inertBackground.add(child);
      }
      (byId("theater-close") ?? overlay).focus({ preventScroll: true });
      render();
      lyrics.tick(true);
      lyrics.follow();
      return;
    }

    document.body.dataset.theater = "closed";
    for (const child of inertBackground) child.inert = false;
    inertBackground.clear();
    const restore = opener?.isConnected && opener !== document.body && opener.getClientRects().length
      ? opener
      : byId("btn-theater") ?? byId("view");
    restore?.focus({ preventScroll: true });
    overlay.inert = true;
    overlay.setAttribute("aria-hidden", "true");
    opener = null;
  }

  function open(forceVideo = false, openedBy?: HTMLElement): void {
    if (!player.state.current) {
      emit("toast", text("Reproduce una canción para abrir el video.", "Play a track first to open the theater."));
      return;
    }
    setOpen(true, openedBy);
    if (forceVideo) player.setMode("video");
    else requestAnimationFrame(() => lyrics.tick(true));
  }

  function close(): void {
    if (player.state.mode === "video") player.closeVideo();
    else setOpen(false);
  }

  function render(): void {
    const state = player.state;
    const track = state.current;
    const theater = byId("theater");
    const isVideo = state.mode === "video";
    theater?.classList.toggle("is-video", isVideo);
    byId("theater-video")?.classList.toggle("is-video", isVideo);
    const cover = byId<HTMLImageElement>("theater-cover");
    if (cover && track) {
      setCover(cover, null, track.thumb, track.art);
      cover.alt = track.title;
      theater?.style.setProperty("--cover-url", `url("${track.thumb}")`);
    }
    const empty = byId("theater-empty");
    if (empty) empty.hidden = true;
    const modeLabel = byId("theater-mode-label");
    if (modeLabel) modeLabel.textContent = isVideo ? text("Modo audio", "Audio mode") : text("Ver video", "Watch video");
    const toggle = byId("theater-lyrics-toggle");
    toggle?.setAttribute("aria-pressed", String(!theater?.classList.contains("is-lyrics-hidden")));
  }


  function bind(): void {
    byId("theater-close")?.addEventListener("click", close);
    byId("theater-mode")?.addEventListener("click", () => {
      player.setMode(player.state.mode === "video" ? "audio" : "video");
      render();
    });
    byId("theater-lyrics-toggle")?.addEventListener("click", () => {
      const overlay = byId("theater");
      if (!overlay) return;
      const hidden = overlay.classList.toggle("is-lyrics-hidden");
      byId("theater-lyrics-toggle")?.setAttribute("aria-pressed", String(!hidden));
    });
    byId("theater")?.addEventListener("keydown", (event) => {
      if (event.defaultPrevented || !isOpen()) return;
      const overlay = event.currentTarget as HTMLElement;
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      } else if (event.key === "Tab") {
        const controls = Array.from(overlay.querySelectorAll<HTMLElement>(focusable)).filter(
          (control) => control.getClientRects().length && getComputedStyle(control).visibility === "visible",
        );
        const edge = event.shiftKey ? controls[0] : controls.at(-1);
        if (!edge || document.activeElement === edge || document.activeElement === overlay) {
          event.preventDefault();
          ((event.shiftKey ? controls.at(-1) : controls[0]) ?? overlay).focus();
        }
      }
    });
  }

  return { bind, close, isOpen, open, render, setOpen };
}
