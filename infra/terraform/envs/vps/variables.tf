variable "kubeconfig_path" {
  type    = string
  default = "/etc/rancher/k3s/k3s.yaml"
}

variable "django_secret_key" {
  type      = string
  sensitive = true
}

variable "field_encryption_key" {
  type      = string
  sensitive = true
}

variable "django_allowed_hosts" {
  type    = string
  default = "demo.citramac.com"
}

variable "cors_allowed_origins" {
  type    = string
  default = "https://demo.citramac.com"
}

variable "frontend_url" {
  type    = string
  default = "https://demo.citramac.com"
}

# The backend's runtime connection — must be the restricted citramac_app
# role (NOSUPERUSER NOBYPASSRLS). Postgres never applies Row-Level Security
# to a superuser, so pointing this at the bootstrap `citramac` role silently
# disables tenant isolation.
variable "database_url" {
  type      = string
  sensitive = true
}

# The bootstrap `citramac` (table owner) connection, used only to run
# `manage.py migrate` — DDL needs ownership, which citramac_app lacks.
# Without it in the Secret, migrations against existing tables fail.
variable "migration_database_url" {
  type      = string
  sensitive = true
}

variable "redis_url" {
  type    = string
  default = "redis://redis:6379/0"
}

variable "postgres_db" {
  type    = string
  default = "citramac"
}

variable "postgres_user" {
  type    = string
  default = "citramac"
}

variable "postgres_password" {
  type      = string
  sensitive = true
}

# ── Email (OTP dispatch, activation invites) ──────────────────────────────
# Empty EMAIL_HOST default preserves the honest console-backend fallback in
# config/settings/production.py — set these in terraform.tfvars once real
# SMTP credentials exist, then `terraform apply` + roll the backend and
# celery-worker Deployments (OTP emails send from a Celery task).
variable "email_host" {
  type    = string
  default = ""
}

variable "email_port" {
  type    = string
  default = "587"
}

variable "email_host_user" {
  type      = string
  default   = ""
  sensitive = true
}

variable "email_host_password" {
  type      = string
  default   = ""
  sensitive = true
}

variable "email_use_tls" {
  type    = string
  default = "True"
}

variable "email_use_ssl" {
  type    = string
  default = "False"
}

variable "default_from_email" {
  type    = string
  default = "no-reply@citramac.local"
}

# DHA HIE service account — a fallback only: Super Admin normally saves these
# under DHA / SHA Integration (stored encrypted in the database).
variable "hie_api_base_url" {
  type    = string
  default = ""
}

variable "hie_api_client_id" {
  type    = string
  default = ""
}

variable "hie_api_client_secret" {
  type      = string
  default   = ""
  sensitive = true
}

# Eligibility coverage.status values that mean active cover — set only from a
# confirmed UAT response (DHA publishes no vocabulary).
variable "sha_active_coverage_statuses" {
  type    = string
  default = ""
}

# The Django admin's path. Terraform generates an unguessable one
# ("api/<random>/", see random_password.admin_path and the django_admin_url
# output) unless one is given here; it must start with api/ because the
# ingress sends only /api to the backend. django_admin_enabled = false
# turns the admin off altogether.
variable "django_admin_url" {
  type      = string
  default   = ""
  sensitive = true
}

variable "django_admin_enabled" {
  type    = bool
  default = true
}

# Comma-separated client IPs/CIDRs allowed to reach the admin; everyone else
# gets a 404. Empty = any IP (the hidden path and sign-in limits still apply).
variable "django_admin_allowed_ips" {
  type    = string
  default = ""
}

# Strict-Transport-Security max-age added at the ingress (one year).
variable "hsts_max_age_seconds" {
  type    = number
  default = 31536000
}

# The nginx on the host in front of the cluster (TLS ends there). Terraform
# drops a hardening snippet into its http-level conf.d and reloads it, only
# after `nginx -t` passes; a failing test restores the previous state.
variable "manage_host_nginx" {
  type    = bool
  default = true
}

variable "host_nginx_snippet_path" {
  type    = string
  default = "/etc/nginx/conf.d/00-citramac-hardening.conf"
}

# Deployments restarted when the backend Secret changes, so new settings
# (admin path, SMTP, keys) take effect without anyone running kubectl.
variable "backend_deployments" {
  type    = list(string)
  default = ["citramac-backend", "citramac-celery-worker", "citramac-celery-beat"]
}
