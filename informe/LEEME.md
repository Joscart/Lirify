# Informe de UPSpotify

El informe presenta el diseño, la implementación y la evaluación del proyecto. El [PDF](informe.pdf) puede consultarse directamente. La [fuente LaTeX](informe.tex) usa la plantilla Springer LNCS y las [referencias BibTeX](referencias.bib).

Formato oficial **Springer LNCS** (`llncs.cls` v2.25 y `splncs04.bst`, descargados directamente del *LaTeX2e Proceedings Template* oficial de Springer).

## Contenido

- [`informe.tex`](informe.tex) — Fuente LaTeX principal en español (`newtxtext` + `newtxmath`, resumen de ~230 palabras, palabras clave, secciones exigidas por la rúbrica, 5 figuras vectoriales TikZ/PGFPlots, 4 algoritmos, 4 tablas y 20 referencias académicas).
- [`informe.pdf`](informe.pdf) — PDF compilado listo para entrega.
- [`referencias.bib`](referencias.bib) — Referencias académicas en formato BibTeX (`splncs04`).
- `llncs.cls` y `splncs04.bst` — Plantilla oficial Springer LNCS v2.25.
- `figures/` — Código fuente TikZ/PGFPlots (`.tex`) y figuras vectoriales compiladas (`.pdf`).
- `styles/` — Paquetes auxiliares (`algorithm.sty`, `algorithmic.sty`, `algorithmicx.sty`, `algpseudocode.sty`).

## Figuras

| Fichero | Qué representa |
| --- | --- |
| `figures/fig01-arquitectura-upspotify.tex` | Estación local (único escritor), Atlas/Qdrant/`revision` y capa pública de solo lectura. |
| `figures/fig02-pipeline-indexacion.tex` | Ingesta, cascada de proveedores, lote de 200, NLP, caché/GPU y publicación incremental. |
| `figures/fig03-motor-busqueda-dual.tex` | Selección de una rama (TF–IDF o Qwen3), puntuación ponderada y recomendaciones disjuntas. |
| `figures/fig04-experimentos-resultados.tex` | Tasa de publicación por lotes y rango de Qwen3 por estrategia de instrucción. |
| `figures/fig05-corpus-nube.tex` | Nube de términos del conjunto de verificación y métricas TF–IDF por categoría. |

## Compilación local

Desde la raíz del repositorio, ejecuta estos comandos con una distribución de LaTeX que incluya `pdflatex` y `bibtex`.

```bash
cd informe
export TEXINPUTS=".:./styles:"
export BSTINPUTS=".:"
pdflatex -interaction=nonstopmode informe.tex
bibtex informe
pdflatex -interaction=nonstopmode informe.tex
pdflatex -interaction=nonstopmode informe.tex
```

## Regenerar las figuras

Cada figura se compila por separado con `pdflatex` desde `informe/figures/`:

```bash
cd informe/figures
for f in fig01-arquitectura-upspotify fig02-pipeline-indexacion \
         fig03-motor-busqueda-dual fig04-experimentos-resultados \
         fig05-corpus-nube; do
  pdflatex -interaction=nonstopmode "$f.tex"
done
```

## Cifras del informe

- Benchmark TF–IDF reproducible (`scripts/eval_retrieval.py`): 40 pistas en 5 idiomas y 35 consultas anotadas; `MRR@10 = 0,8857`, `NDCG@10 = 0,8747`; latencias submilisegundo.
- Qwen3 sobre el catálogo vivo: `MRR` de `0,29` a `0,79` y rango medio de `11,71` a `3,29` tras la fusión de instrucciones (Q1–Q7).
- Indexación GPU (RTX 2050, 4 GiB VRAM): `5,90 canciones/s` en frío con `1,67 GiB` de VRAM pico; `4 943` canciones publicadas en 27 lotes.

Las métricas de ranking son deterministas; las latencias absolutas dependen del equipo y de la carga.
