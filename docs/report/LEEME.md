# Informe del proyecto — UPSpotify (Lirify)

Formato oficial **Springer LNCS** (`llncs.cls` v2.25 y `splncs04.bst`, descargados del *LaTeX2e Proceedings Template* oficial de Springer).

## Estructura

- [`informe.tex`](informe.tex) — Fuente LaTeX principal en español (`babel` + `newtxtext` + `newtxmath`, resumen de ~221 palabras, palabras clave, secciones exigidas por la rúbrica, 4 figuras vectoriales, 4 algoritmos, 3 tablas y bibliografía).
- [`informe.pdf`](informe.pdf) — PDF compilado listo para entrega.
- [`referencias.bib`](referencias.bib) — Referencias académicas en formato BibTeX (`splncs04`).
- `llncs.cls` y `splncs04.bst` — Plantilla oficial Springer LNCS v2.25.
- `figures/` — Diagramas fuente (`.drawio`) y exportados (`.pdf`, `.png`).
- `styles/` — Paquetes auxiliares (`algorithm.sty`, `algorithmic.sty`, `algorithmicx.sty`, `algpseudocode.sty`).

## Compilación local

```bash
cd docs/report
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
bibtex informe
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
```
