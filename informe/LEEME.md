# Informe del proyecto — UPSpotify

Formato oficial **Springer LNCS** (`llncs.cls` v2.25 y `splncs04.bst`, descargados directamente del *LaTeX2e Proceedings Template* oficial de Springer).

## Contenido

- [`informe.tex`](informe.tex) — Fuente LaTeX principal en español (`newtxtext` + `newtxmath`, resumen de ~220 palabras, palabras clave, secciones exigidas por la rúbrica, 4 figuras vectoriales TikZ/PGFPlots, 4 algoritmos, 3 tablas y 16 referencias académicas).
- [`informe.pdf`](informe.pdf) — PDF compilado listo para entrega.
- [`referencias.bib`](referencias.bib) — Referencias académicas en formato BibTeX (`splncs04`).
- `llncs.cls` y `splncs04.bst` — Plantilla oficial Springer LNCS v2.25.
- `figures/` — Código fuente TikZ/PGFPlots (`.tex`) y figuras vectoriales compiladas (`.pdf`).
- `styles/` — Paquetes auxiliares (`algorithm.sty`, `algorithmic.sty`, `algorithmicx.sty`, `algpseudocode.sty`).

## Compilación local

```bash
cd informe
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
bibtex informe
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
```
