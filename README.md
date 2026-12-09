# UPSpotify

UPSpotify es una aplicación web para encontrar canciones a partir de fragmentos de letra. Permite escuchar los resultados en YouTube con letras sincronizadas y descubrir canciones relacionadas.

[Probar la demo](https://upspotify-grupo935.joscart.win) · [Leer el informe del proyecto (PDF)](informe/informe.pdf)

## Capturas de pantalla

### Modo claro

| Búsqueda principal | Resultados y recomendaciones |
| :---: | :---: |
| ![Búsqueda principal en modo claro](docs/screenshots/home-light.png) | ![Resultados y recomendaciones en modo claro](docs/screenshots/search-light.png) |
| **Descubrir** | **Biblioteca y letra sincronizada** |
| ![Vista Descubrir en modo claro](docs/screenshots/discover-light.png) | ![Biblioteca y letra sincronizada en modo claro](docs/screenshots/library-light.png) |

### Modo oscuro

| Búsqueda principal | Resultados y recomendaciones |
| :---: | :---: |
| ![Búsqueda principal en modo oscuro](docs/screenshots/home-dark.png) | ![Resultados y recomendaciones en modo oscuro](docs/screenshots/search-dark.png) |
| **Descubrir** | **Biblioteca y letra sincronizada** |
| ![Vista Descubrir en modo oscuro](docs/screenshots/discover-dark.png) | ![Biblioteca y letra sincronizada en modo oscuro](docs/screenshots/library-dark.png) |

## Inicio rápido

Con Docker y Docker Compose instalados, ejecuta estos comandos en Bash desde la raíz del repositorio. El primero crea `.env` con la configuración de ejemplo si el archivo aún no existe.

```bash
test -f .env || cp .env.example .env
docker compose --profile local-db up -d --build
```

Abre [UPSpotify en el navegador](http://127.0.0.1:4321).

## Cómo funciona la búsqueda

TF-IDF ordena los resultados según las palabras que coinciden con la letra. La búsqueda semántica con Qwen3 encuentra fragmentos de significado similar aunque usen otras palabras.

## Documentación

- [Arquitectura](docs/ARCHITECTURE.md) — Servicios, búsqueda y publicación del catálogo.
- [Guía de despliegue](docs/DEPLOYMENT.md) — Instalación local, indexación y operación en producción.
- [Evaluación de la búsqueda](docs/DEPLOYMENT.md#evaluación-de-la-búsqueda) — Procedimientos para TF-IDF y Qwen3.
- [Referencia de la API](http://127.0.0.1:8000/docs) — Disponible con el entorno local en ejecución.

## Autores

Proyecto académico de la carrera de Ingeniería en Ciencias de la Computación de la Universidad Politécnica Salesiana, Ecuador.

- [Andrés Sebastián Castro Montenegro](https://github.com/andyscar0309-sketch)
- [David Alejandro Cruz Palacios](https://github.com/aledash3)
- [Elvis Paúl García Acevedo](https://github.com/P1RULA1S)
- [José Esteban Guallasamín Cevallos](https://github.com/Joscart)
- [Naim Andre Michelena Andrade](https://github.com/Andrexzx)
