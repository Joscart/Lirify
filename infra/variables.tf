variable "project_id" {
  description = "GCP project id that hosts the Lirify services."
  type        = string
}

variable "region" {
  description = "Cloud Run region. us-central1 and us-east1 are Tier 1 (Always Free) regions."
  type        = string
  default     = "us-central1"

  validation {
    condition     = contains(["us-central1", "us-east1", "us-west1"], var.region)
    error_message = "Use a Tier 1 free-tier region: us-central1, us-east1 or us-west1."
  }
}

variable "artifact_repository" {
  description = "Artifact Registry repository id created by infra/bootstrap."
  type        = string
  default     = "lirify"
}

variable "environment" {
  description = "Environment label applied to every resource."
  type        = string
  default     = "prod"
}

# --- images (built and pushed by GitHub Actions, pinned by digest) ----------

variable "python_image" {
  description = "Artifact Registry image for python-backend, ideally pinned by @sha256 digest."
  type        = string
}

variable "web_image" {
  description = "Artifact Registry image for astro-webui, ideally pinned by @sha256 digest."
  type        = string
}

variable "go_image" {
  description = "Artifact Registry image for go-webui, ideally pinned by @sha256 digest."
  type        = string
}

# --- domains ---------------------------------------------------------------

variable "web_domain" {
  description = "Public host for the Astro player."
  type        = string
  default     = "upspotify-grupo935.joscart.win"
}

variable "index_domain" {
  description = "Public host for the Go playlist indexer dashboard."
  type        = string
  default     = "index.joscart.win"
}

variable "enable_domain_mappings" {
  description = "Create Cloud Run domain mappings. Requires the domains to be verified in Search Console first."
  type        = bool
  default     = true
}

# --- free-tier tuning ------------------------------------------------------

variable "python_memory" {
  description = <<-EOT
    Memory for python-backend. The read-only server keeps the committed songs
    only (no matrices), so ~4.6k songs fit in 1Gi with plenty of headroom while
    staying inside the Cloud Run free GiB-second allowance for scale-to-zero.
  EOT
  type        = string
  default     = "1Gi"
}

variable "python_cpu" {
  description = "vCPU for python-backend. Keep at 1 to stay inside the Always Free tier."
  type        = string
  default     = "1"
}

variable "python_max_instances" {
  description = "Hard ceiling for python-backend instances. 1 keeps cost at zero."
  type        = number
  default     = 1
}

variable "web_memory" {
  type    = string
  default = "512Mi"
}

variable "go_memory" {
  type    = string
  default = "256Mi"
}

variable "web_max_instances" {
  type    = number
  default = 1
}

variable "go_max_instances" {
  type    = number
  default = 1
}

variable "python_public" {
  description = <<-EOT
    Allow unauthenticated invocations of python-backend.
    Required for gRPC from the two web UIs, which do not mint Google ID tokens.
    The serving replica exposes the public lyric index. Set to false if you
    front the service with an authenticated load balancer or add ID-token auth.
  EOT
  type        = bool
  default     = true
}

variable "dashboard_invoker_members" {
  description = "IAM principals allowed to invoke the private dashboard, for example group:operators@example.org."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for member in var.dashboard_invoker_members : !contains(["allUsers", "allAuthenticatedUsers"], member)])
    error_message = "Dashboard access must be granted to specific IAM principals."
  }
}

variable "dashboard_ci_member" {
  description = "Service account principal for the authenticated dashboard smoke test."
  type        = string
  default     = ""

  validation {
    condition     = var.dashboard_ci_member == "" || startswith(var.dashboard_ci_member, "serviceAccount:")
    error_message = "Set the CI principal to serviceAccount:EMAIL."
  }
}

# --- application configuration ---------------------------------------------

variable "mongodb_uri" {
  description = "MongoDB Atlas connection string (mongodb+srv://...). Stored in Secret Manager."
  type        = string
  sensitive   = true
}

variable "mongodb_db" {
  description = "Atlas database name."
  type        = string
  default     = "lirify"
}

variable "qdrant_url" {
  description = "Qdrant Cloud cluster URL, e.g. https://xxxx.eu-central.aws.cloud.qdrant.io:6333"
  type        = string
  sensitive   = true
}

variable "qdrant_api_key" {
  description = "Qdrant Cloud API key."
  type        = string
  sensitive   = true
}

variable "bot_ingest_api_key" {
  description = "Bearer token for the local/lab bot ingestion surface."
  type        = string
  sensitive   = true
}

# --- query embeddings (same Qwen3 model that indexed the lyrics) ------------

variable "cf_account_id" {
  description = "Cloudflare account id for Workers AI query embeddings. Empty keeps lexical search."
  type        = string
  default     = ""

  validation {
    condition     = var.cf_account_id == "" || var.cf_api_token != ""
    error_message = "Set CF_API_TOKEN when CF_ACCOUNT_ID is configured."
  }
}

variable "cf_api_token" {
  description = "Cloudflare API token with Workers AI: Read, used to embed search queries with Qwen3-Embedding-0.6B."
  type        = string
  sensitive   = true
  default     = ""
}

variable "cf_embed_model" {
  description = "Workers AI embedding model; must match the indexed vectors (Qwen3-Embedding-0.6B, 1024 dims)."
  type        = string
  default     = "@cf/qwen/qwen3-embedding-0.6b"
}

variable "bot_rate_limit" {
  description = "Bot submissions allowed per window, per API key. 0 or -1 disables the limit (local compose)."
  type        = number
  default     = 30
}

variable "public_rate_limit_per_minute" {
  description = "Requests per minute per client IP across the public REST surface. 0 or -1 disables it (local compose)."
  type        = number
  default     = 0
}

variable "bot_rate_window_seconds" {
  type    = number
  default = 3600
}

variable "bot_check_retry_min_seconds" {
  description = "Lower bound of the randomised retry window suggested to agents after a YouTube bot check."
  type        = number
  default     = 900
}

variable "bot_check_retry_max_seconds" {
  description = "Upper bound of the randomised retry window suggested to agents after a YouTube bot check."
  type        = number
  default     = 7200
}

variable "app_version" {
  description = "Commit SHA reported by /health (set by CI)."
  type        = string
  default     = "dev"
}

variable "index_check_seconds" {
  description = "Per-request window for comparing the shared index revision (Cloud Run freezes background tasks between requests)."
  type        = number
  default     = 10
}

variable "index_refresh_seconds" {
  description = "How often a running instance compares the shared index revision and reloads. 0 disables."
  type        = number
  default     = 60
}

variable "max_indexed_songs" {
  description = <<-EOT
    Capacity guard for the in-process catalogue load. -1 removes the cap so
    search sees every committed song; the read-only server keeps no TF-IDF
    matrices (the cloud no longer builds them), and 1Gi fits tens of thousands
    of songs. The live service is set to -1.
  EOT
  type        = number
  default     = -1
}

variable "max_job_attempts" {
  type    = number
  default = 8
}

variable "retry_interval_seconds" {
  type    = number
  default = 300
}

variable "qdrant_vector_size" {
  description = "Qdrant vector size. 1024 = Qwen3-Embedding-0.6B (local llama.cpp); 256 = legacy hash embeddings."
  type        = number
  default     = 1024
}

variable "qdrant_collection" {
  description = "Qdrant collection. A new embedding dimension needs a new collection name."
  type        = string
  default     = "lirify_lyrics_qwen3"
}

variable "labels" {
  description = "Extra labels merged onto every resource."
  type        = map(string)
  default     = {}
}
