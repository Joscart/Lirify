# Informe de la etapa de indexación de Lirify

Materiales de la entrega: diagramas, pseudocódigo y memoria en formato LNCS.

## Contenido

| Fichero | Qué es |
| --- | --- |
| `informe.tex` | Fuente LaTeX del informe (LNCS, español). |
| `informe.pdf` | PDF compilado, 14 páginas. |
| `referencias.bib` | Bibliografía (BibTeX, estilo `splncs04`). |
| `figures/fig00-contexto-despliegue.drawio` | Límite del sistema: portátil productor, nube consumidora, `revision`. |
| `figures/fig01-arquitectura-indexacion.drawio` | Arquitectura de la indexación de extremo a extremo. |
| `figures/fig02-flujograma-pipeline.drawio` | Flujograma de `cargar_playlist_por_lotes` y `_procesar`. |
| `figures/fig03-core-py.drawio` | Bloques internos de `core.py`. |
| `figures/fig04-consulta-busqueda.drawio` | Recuperación de una consulta: revisión, *embeddings*, Qdrant, Atlas y puntaje. |
| `figures/*.pdf`, `figures/*.png` | Exportaciones vectoriales y raster de los cinco diagramas. |
| `code/core_indexing.py` | Extracto **literal** de `services/local-indexer/core.py` con los rangos de línea anotados. |
| `llncs.cls`, `splncs04.bst` | Clase y estilo LNCS descargados de CTAN (no están instalados en el sistema). |
| `algorithm.sty`, `algpseudocode.sty`, `algorithmicx.sty`, `algorithmic.sty` | Paquetes de pseudocódigo tomados de CTAN por la misma razón. |

## Cómo recompilar

```bash
cd docs/report
export TEXINPUTS=.:$TEXINPUTS
export BSTINPUTS=.:$BSTINPUTS
pdflatex informe.tex
bibtex   informe
pdflatex informe.tex
pdflatex informe.tex
```

## Cómo regenerar los diagramas

Cada `.drawio` es XML de draw.io y se puede abrir y editar con la aplicación de
escritorio. Para exportar de nuevo:

```bash
for n in fig00-contexto-despliegue fig01-arquitectura-indexacion \
         fig02-flujograma-pipeline fig03-core-py fig04-consulta-busqueda; do
  ~/.local/bin/drawio.AppImage -x -f pdf -o figures/$n.pdf figures/$n.drawio --no-sandbox
  ~/.local/bin/drawio.AppImage -x -f png -s 2 -o figures/$n.png figures/$n.drawio --no-sandbox
done
```

Los cinco diagramas se generaron con el servidor MCP de draw.io y se
exportaron con la aplicación nativa; el XML conserva la geometría y los estilos,
de modo que cualquier cambio posterior se hace sobre el `.drawio`, no sobre el
PDF.

## Cifras del informe

Todas las cifras provienen de los registros de `lirify-local-indexer`, del panel
`/db/overview` y de `nvidia-smi`, medidos el 29 y el 30 de noviembre de 2026:

- 1 259 canciones codificadas en frío en 213,4 s (5,90 canciones/s), pico de
  1,67 GiB de VRAM.
- Lista *cianuro*: 4 625 pistas, 4 084 canciones nuevas (88,3 %).
- 27 lotes publicados en 6,03 h: 4 943 canciones, 0,23 canciones/s de media.
- Estado final: 6 205 canciones y 6 205 puntos, revisión 38, 46 596 términos,
  caché con 371 aciertos y 3 952 fallos.
