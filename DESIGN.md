# Diseño de UPSpotify

La interfaz prioriza la búsqueda por letra, la lectura de resultados y el acceso a los controles del reproductor.

## Paleta

| Uso | Tema oscuro | Tema claro |
| --- | --- | --- |
| Superficies | `#0b1220`, `#111b2e`, `#18253d` | `#f7f4ec`, `#fffdf7`, `#ede8dc` |
| Texto principal y secundario | `#f4f7fb`, `#b7c4d9` | `#0e223d`, `#2f4563` |
| Acento principal | `#f5b841` | `#004b8d` |
| Acento secundario | `#5b9cf6` | `#b87900` |

El acento principal identifica la acción de reproducción y los controles activos. El color secundario distingue los enlaces y los indicadores de búsqueda en el tema oscuro.

## Tipografía

- **Outfit** para títulos.
- **DM Sans** para la interfaz y las letras.
- **IBM Plex Mono** para duraciones, porcentajes y códigos de idioma.

## Interacción

Usa los mismos componentes para encabezados, estados vacíos, errores y cargas. Las animaciones acompañan cambios de estado, como la expansión de recomendaciones o la grabación de una consulta. Respeta `prefers-reduced-motion`. Reserva el desenfoque de fondo para el modo teatro y el minirreproductor.
