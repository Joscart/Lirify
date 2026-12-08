# Historial de cambios de UPSpotify

## Próxima versión

### Documentación

- La documentación adopta el nombre UPSpotify en lugar de Lirify y queda disponible en español.

### Cambios

- El reproductor carga las recomendaciones al abrir cada resultado. La API REST sigue incluyéndolas de forma predeterminada.
- El indexador acepta hasta 32 tareas activas y conserva las 100 tareas terminadas más recientes.
- La reconstrucción de vectores verifica una colección temporal antes de cambiar el alias activo de Qdrant y conserva la colección anterior para poder restaurarla.
- El panel de Cloud Run requiere acceso IAM. Los puertos administrativos locales se enlazan a la interfaz de bucle local.

### Correcciones

- El modo teatro mueve el foco al diálogo al abrirse, lo mantiene dentro al navegar con Tab y lo devuelve al control de apertura al cerrar.
- Una publicación fallida puede reintentarse enviando la misma lista. La API publica juntos el catálogo, su índice TF-IDF y la revisión.
- Las importaciones validan los destinos y las redirecciones. Las cargas de audio tienen un límite de 5 MiB durante la recepción.
- La integración continua instala las dependencias fijadas y comprueba los tipos de Astro, las dependencias y la comunicación entre Astro y gRPC.

### Retirado

- Se retiraron la sesión global de reproducción, la recarga manual mediante `POST /admin/reload` y la vista de matriz del reproductor. La API detecta las revisiones publicadas. El streaming desde el servidor devuelve `UNIMPLEMENTED` en la réplica de consulta.

## 2.1.0 — 2026-11-30

### Añadido

- Búsqueda y recomendaciones con TF-IDF junto con el modo semántico de Qwen3.
- Importación de pistas de YouTube, YouTube Music, Spotify, SoundCloud, Apple Music y Deezer. Las pistas sin letra pública pueden indexarse por título y artista. La importación incluye deduplicación, límites de solicitudes y verificación opcional con Turnstile.
- Transcripción de clips de audio con Whisper desde la búsqueda.
- Reproductor persistente al cambiar de vista, controles en el modo teatro y ajustes de sincronización por pista.
- Evaluación reproducible de la búsqueda con métricas de recuperación e intervalos de confianza.
- Temas claro y oscuro, selector del modo de búsqueda y cambio de idioma sin interrumpir la reproducción.
- Dependencias de Python y de la web gestionadas con `uv` y `pnpm`. Se ampliaron las comprobaciones de integración continua.
- Cabeceras de seguridad, validación de rutas del proxy, configuración de CORS y registros de solicitud con identificador.

### Correcciones

- Correcciones en la recuperación léxica, la búsqueda por ID y la selección de fragmentos en resultados semánticos o multilingües.
- Menos consultas repetidas a MongoDB al recomendar pistas. Las consultas vectoriales y las recomendaciones se pueden calcular en paralelo.
- Orden estable del vocabulario y los documentos en el indexador local.
- Traducción de controles del reproductor y del dictado, y eliminación de controles repetidos al navegar en móvil.

### Retirado o consolidado

- Se retiraron prototipos, archivos de prueba voluminosos y rutas antiguas de streaming y proxy.
- La configuración de contenedores se consolidó en un archivo Compose con perfiles.
- Se reunieron las guías técnicas de puntuación, vectores y esquema de datos. Se actualizó el informe académico con la arquitectura, los métodos de búsqueda y la evaluación.
