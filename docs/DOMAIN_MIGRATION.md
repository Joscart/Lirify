# Guía paso a paso para cambiar de dominio en UPSpotify (Lirify)

Esta guía describe el procedimiento completo para migrar el dominio público del reproductor web (por ejemplo, de `lirify.joscart.win` a `upspotify-grupo935.joscart.win`) sin romper los certificados TLS, el proxy inverso ni las políticas CORS.

---

## Antes de empezar: elección del subdominio

- **Usa un subdominio de primer nivel** bajo tu dominio raíz (por ejemplo, `upspotify-grupo935.joscart.win`).
- **Evita sub-subdominios** como `upspotify.grupo935.joscart.win`:
  - El plan gratuito **Universal SSL** de Cloudflare solo cubre `joscart.win` y `*.joscart.win` (primer nivel). Un sub-subdominio falla en TLS si la nube naranja está activa.
  - Google Cloud Run también exige verificación independiente del sub-subdominio para aprovisionar el certificado gestionado.

---

## Paso 1: Configurar el DNS en Cloudflare

1. Ingresa al panel de **Cloudflare** y selecciona la zona `joscart.win`.
2. Ve a **DNS → Records → Add record**.
3. Crea el registro según tu arquitectura de despliegue:

| Escenario | Tipo | Name | Target / IPv4 | Proxy status |
| --- | --- | --- | --- | --- |
| **Google Cloud Run** | `CNAME` | `upspotify-grupo935` | `ghs.googlehosted.com.` | DNS only (nube gris) hasta emitir el certificado; luego puedes activar Proxy (`Full (strict)`) |
| **VPS propio con Caddy (`--profile public`)** | `A` | `upspotify-grupo935` | `<IP_PUBLICA_DEL_SERVIDOR>` | DNS only (nube gris) para que Let's Encrypt valide HTTP-01/TLS-ALPN-01 directamente |

4. Guarda el registro.

---

## Paso 2: Actualizar los archivos del repositorio

Verifica que todos los puntos donde aparece el dominio web apunten al nuevo host:

| Archivo | Qué actualizar |
| --- | --- |
| `.env.example` y `.env` | `WEB_DOMAIN`, `LIRIFY_DOMAIN` y `LIRIFY_EMAIL` (`admin@upspotify-grupo935.joscart.win`) |
| `infra/variables.tf` | Valor `default` de `variable "web_domain"` |
| `deploy/Caddyfile` | Bloque del sitio `{$LIRIFY_DOMAIN:upspotify-grupo935.joscart.win}` |
| `services/api/app/main.py` | Valor por defecto de `CORS_ORIGINS` (`https://upspotify-grupo935.joscart.win,...`) |
| `services/web/src/layouts/Layout.astro` | Etiquetas `<link rel="canonical">` y `<meta property="og:url">` |
| `services/go-ui/grpcclient.go` | Valor por defecto de `PUBLIC_PLAYER_URL` |
| `services/go-ui/templates/index.html` | Enlace `<link rel="canonical">` y variable `PLAYER_URL` |
| `scripts/check_domains.sh` | Valor por defecto de `WEB_DOMAIN` |
| `docs/DEPLOYMENT.md` y `docs/report/informe.tex` | Referencias documentales al dominio web |

> [!TIP]
> Puedes comprobar que no quedó ninguna referencia antigua ejecutando desde la raíz del repo:
> ```bash
> git grep -n "lirify\.joscart\.win"
> ```

---

## Paso 3: Actualizar variables en GitHub Actions

Si despliegas mediante el workflow automático de GitHub Actions:

1. Ve al repositorio en GitHub → **Settings → Secrets and variables → Actions → Variables**.
2. Actualiza la variable **`WEB_DOMAIN`** a `upspotify-grupo935.joscart.win`.
3. Si definiste **`CORS_ORIGINS`** como secreto o variable en Cloud Run / GitHub, incluye `https://upspotify-grupo935.joscart.win`.

---

## Paso 4: Aplicar el mapeo en Cloud Run (Terraform o `gcloud`)

### Opción A — Con Terraform (recomendada)

Desde `infra/`:

```bash
terraform init
terraform plan -var="web_domain=upspotify-grupo935.joscart.win"
terraform apply -var="web_domain=upspotify-grupo935.joscart.win"
```

### Opción B — Con `gcloud` CLI

Si actualizaste el dominio manualmente fuera de Terraform:

```bash
gcloud run domain-mappings create \
  --service astro-webui \
  --domain upspotify-grupo935.joscart.win \
  --region us-central1
```

Consulta el estado del certificado hasta que aparezca `CertificateProvisioned: True`:

```bash
gcloud run domain-mappings describe \
  --domain upspotify-grupo935.joscart.win \
  --region us-central1
```

---

## Paso 5: Alternativa en VPS propio con Docker + Caddy

Si levantas el stack completo en un servidor Linux propio:

1. Asegúrate de tener `LIRIFY_DOMAIN=upspotify-grupo935.joscart.win` en `.env`.
2. Reconstruye y levanta los servicios junto al perfil público de Caddy:

```bash
docker compose --profile public up -d --build
```

Caddy leerá `deploy/Caddyfile` y obtendrá el certificado TLS automáticamente con Let's Encrypt.

---

## Paso 6: Verificación final

Ejecuta estas comprobaciones antes de dar por cerrada la migración:

1. **Resolución DNS:**
   ```bash
   nslookup upspotify-grupo935.joscart.win
   ```
2. **Respuesta HTTPS y cabeceras de seguridad:**
   ```bash
   curl -sI https://upspotify-grupo935.joscart.win | head -n 10
   ```
3. **Script de verificación del proyecto:**
   ```bash
   ./scripts/check_domains.sh upspotify-grupo935.joscart.win index.joscart.win
   ```
4. **Prueba funcional:** abre `https://upspotify-grupo935.joscart.win`, realiza una búsqueda en modo TF-IDF y en modo LLM, y verifica en las herramientas de desarrollo del navegador que no existan errores de CORS ni contenido mixto.

---

## Rollback rápido

Si el certificado aún está propagándose o hay un error en DNS:

1. Revierte la variable `WEB_DOMAIN` en GitHub Actions / `.env` al dominio anterior.
2. Mantén temporalmente el registro DNS antiguo activo en Cloudflare mientras termina la emisión del certificado del nuevo host.
