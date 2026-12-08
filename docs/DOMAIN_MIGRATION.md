# Cambiar el dominio de UPSpotify

El dominio público se define en [las variables de Terraform](../infra/variables.tf). La configuración actual usa `upspotify-grupo935.joscart.win` para la web y `index.joscart.win` para el panel. El panel de Cloud Run sigue sujeto a IAM.

## Cloud Run

1. Verifica la propiedad del dominio en el proyecto de Google Cloud. Si Google solicita un registro TXT, publícalo en la zona DNS y confirma la verificación antes de crear el mapeo.
2. Actualiza `web_domain` o `index_domain` en [`infra/variables.tf`](../infra/variables.tf). El flujo usa esos valores para los mapeos. Para el perfil local con Caddy, actualiza también la configuración que se describe más abajo.
3. Revisa el plan de Terraform antes de aplicar el cambio. Si el plan reemplaza el mapeo actual, programa la transición y conserva los registros y el nombre anterior hasta comprobar el nuevo acceso.
4. Habilita `ENABLE_DOMAIN_MAPPINGS` en el ámbito que usa el [flujo de despliegue](../.github/workflows/deploy.yml). Una vez aplicado el mapeo, consulta los registros DNS en el resumen de la ejecución o con `terraform output web_domain_dns_records` y `terraform output index_domain_dns_records` desde `infra` con el estado remoto inicializado.
5. Crea los registros exactamente como aparecen en las salidas. Si gestionas el DNS en Cloudflare, usa **Solo DNS** durante la validación del certificado gestionado.
6. Verifica que el mapeo y el certificado estén listos. Prueba la web, la búsqueda y la autenticación del panel antes de retirar el acceso por el dominio previo.

Para revisar el mapeo de la web en el despliegue existente:

```bash
gcloud run domain-mappings describe \
  --domain upspotify-grupo935.joscart.win \
  --region us-central1
```

El tráfico interno usa los destinos de los servicios configurados en `PYTHON_BACKEND_URL` y `GRPC_TARGET`. Si tu instalación configura `CORS_ORIGINS`, actualiza también los orígenes permitidos para los clientes que acceden a la API desde el nuevo dominio.

## Docker y Caddy

Si publicas desde un servidor propio, configura `LIRIFY_DOMAIN` y `LIRIFY_EMAIL` en `.env`. Son los nombres que consulta [Caddy](../deploy/Caddyfile). Apunta el DNS al servidor y comprueba los puertos públicos 80 y 443. Inicia el proxy con el perfil correspondiente:

```bash
docker compose --profile public up -d proxy
```

Verifica HTTPS y prueba la búsqueda desde el navegador. Si falla la transición, restaura la configuración previa de Terraform o Caddy, según el entorno, y los registros DNS correspondientes. Conserva los datos y el estado de Terraform durante la reversión.
