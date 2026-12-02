# UPSpotify — Design Direction (`DESIGN.md`)

- **Product:** UPSpotify (powered by the Lirify lyrics-first ML index).
- **Audience:** Listeners, students and faculty exploring music by remembered lyrics, mood and cross-lingual semantic similarity.
- **Dials:** `ENERGY 2 / RHYTHM 2 / MOTION 2`

## Palette — *Salesian Night & Vinyl Gold*

### Dark Mode (default)
- **Surfaces:** Deep Salesian midnight navy (`#0b1220` → `#111b2e` → `#18253d`).
- **Text:** `#f4f7fb` (primary), `#b7c4d9` (secondary), `#8596b3` (muted).
- **Primary Accent:** Salesian Gold (`#f5b841`, hover `#ffd06b`, contrast `#1b1407`). Reserved for primary play CTAs, match scores, active focus and waveform progress.
- **Secondary Accent:** Cobalt Blue (`#5b9cf6`) for semantic ML indicators and secondary links.

### Light Mode (*Warm Paper & UPS Cobalt*)
- **Surfaces:** Warm ivory paper (`#f7f4ec` → `#fffdf7` → `#ede8dc`).
- **Text:** Deep ink navy (`#0e223d` primary, `#2f4563` secondary).
- **Primary Accent:** UPS Cobalt (`#004b8d`, hover `#00396d`, contrast `#ffffff`).
- **Secondary Accent:** Warm Gold (`#b87900`).

## Typography
- **Display:** `Outfit` — crisp geometric headlines with studio presence.
- **UI & Lyrics:** `DM Sans` — high legibility across Spanish, English and multilingual lyrics.
- **Mono:** `IBM Plex Mono` — strictly for durations, percentages (`84.6 %`), language codes (`ES`/`EN`) and ML engine telemetry.

## Layout & Motion Rules
- One focal point per screen; consistent `PageHeader`, `EmptyState`, `ErrorState` and `Skeleton` across every route.
- Motion has UX purpose: staggered result entrance (`35ms`), smooth recommendation expansion, animated ML similarity breakdown bars, reactive mic ring **only while recording**, and subtle cover zoom (`scale(1.03)`). All motion honors `prefers-reduced-motion: reduce`.
- Maximum 2 `backdrop-filter` surfaces (Theater overlay and floating MiniPlayer) to keep mobile scrolling crisp.
