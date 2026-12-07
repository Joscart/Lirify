# Informe de UPSpotify

El informe presenta el diseño, la implementación y la evaluación del proyecto. El [PDF](informe.pdf) puede consultarse directamente. La [fuente LaTeX](informe.tex) usa la plantilla Springer LNCS y las [referencias BibTeX](referencias.bib).

## Compilación local

Desde la raíz del repositorio, ejecuta estos comandos con una distribución de LaTeX que incluya `pdflatex` y `bibtex`.

```bash
cd informe
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
bibtex informe
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
TEXINPUTS=.:./styles: pdflatex -interaction=nonstopmode informe.tex
```
