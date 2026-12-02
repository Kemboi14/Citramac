# vps environment — a single existing Contabo VPS (161.97.166.42), not AWS.
# There's no cloud account to provision VPC/EKS/RDS against here (see the
# aws-backed dev/staging/production envs for that shape), so this env uses
# the Kubernetes/Helm providers against the k3s cluster already installed
# directly on the box, and manages only the cluster-level pieces the
# existing infra/k8s/overlays/vps Kustomize tree doesn't own: the
# namespace, the ingress controller, and the app Secret (replacing the
# External-Secrets-Operator + AWS-Secrets-Manager flow the other
# environments use, since neither exists here).
#
# State is local (gitignored *.tfstate, same posture as the already-local
# /opt/citramac/.env it partially mirrors) — a remote backend needs a
# bucket/account this deployment doesn't have, same caveat the AWS envs'
# own S3 backends already carry ("must exist before this backend can be
# used").

terraform {
  required_version = ">= 1.5"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.31"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.14"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "kubernetes" {
  config_path = var.kubeconfig_path
}

provider "helm" {
  kubernetes {
    config_path = var.kubeconfig_path
  }
}

resource "kubernetes_namespace" "citramac" {
  metadata {
    name = "citramac"
    labels = {
      project = "citramac"
    }
  }
}

# Default ClusterIP service — deliberately not NodePort/LoadBalancer. A
# ClusterIP is reachable directly from the node's own host network via
# kube-proxy's iptables rules (the same mechanism that lets pods reach it),
# so the host's nginx can proxy straight to it with no port bound on the
# public interface and no firewall rule needed — the k8s-native equivalent
# of the Compose deployment's `127.0.0.1:8010`/`8011` bindings.
resource "helm_release" "ingress_nginx" {
  name             = "ingress-nginx"
  repository       = "https://kubernetes.github.io/ingress-nginx"
  chart            = "ingress-nginx"
  version          = "~> 4.11"
  namespace        = "ingress-nginx"
  create_namespace = true

  set {
    name  = "controller.service.type"
    value = "ClusterIP"
  }

  # k3s's default Traefik/ServiceLB is disabled at install time specifically
  # so this controller doesn't fight it for admission — nothing here needs
  # the IngressClass to also be the cluster default.
  set {
    name  = "controller.ingressClassResource.default"
    value = "false"
  }

  # Without this, ingress-nginx always derives X-Forwarded-Proto from its
  # own connection scheme ($scheme) and discards whatever the host nginx in
  # front of it already set — since host nginx talks to this ClusterIP over
  # plain HTTP (TLS terminates at host nginx, never reaching this cluster),
  # that made ingress-nginx report "http" to every backend regardless of
  # the real client scheme, which in turn made Django's SECURE_SSL_REDIRECT
  # 301-loop every single request. This tells ingress-nginx to trust and
  # pass through the X-Forwarded-* headers the upstream proxy already set
  # (the documented pattern for a chained-reverse-proxy topology like this
  # one) instead of overwriting them.
  set {
    name  = "controller.config.use-forwarded-headers"
    value = "true"
  }

  # Edge hardening for every response that leaves the cluster (YAML values,
  # not `set`, because Helm --set splits on the commas these values contain):
  #   server-tokens: no nginx version in headers or error pages
  #   hide-headers: drop upstream headers that only fingerprint the stack
  #     (gunicorn's Server, any X-Powered-By)
  #   add-headers: the ConfigMap below, set on every response — ingress-nginx
  #     uses more_set_headers, so one consistent value replaces whatever the
  #     upstream sent rather than duplicating it
  #   allow-snippet-annotations: no raw nginx config from Ingress annotations
  #     (anyone who can write an Ingress could otherwise read other secrets)
  #   annotations-risk-level: only Medium-or-lower risk annotations accepted
  values = [yamlencode({
    controller = {
      config = {
        "server-tokens"             = "false"
        "hide-headers"              = "Server,X-Powered-By"
        "add-headers"               = "ingress-nginx/citramac-security-headers"
        "allow-snippet-annotations" = "false"
        "annotations-risk-level"    = "Medium"
        "limit-req-status-code"     = "429"
        "limit-conn-status-code"    = "429"
      }
    }
  })]
}

# Response headers added by ingress-nginx (add-headers above) to the app,
# the API and the admin alike. Page-specific policy (Content-Security-Policy,
# X-Frame-Options) stays with each upstream: frontend/security-headers.conf
# for the web app, backend/config/middleware.py for the API and admin.
# TLS ends at the host nginx in front of this cluster; HSTS is still set here
# so it reaches the browser on every HTTPS response whatever the upstream.
resource "kubernetes_config_map" "ingress_security_headers" {
  metadata {
    name      = "citramac-security-headers"
    namespace = "ingress-nginx"
  }

  data = {
    "Strict-Transport-Security"         = "max-age=${var.hsts_max_age_seconds}; includeSubDomains"
    "X-Content-Type-Options"            = "nosniff"
    "Referrer-Policy"                   = "strict-origin-when-cross-origin"
    "X-Permitted-Cross-Domain-Policies" = "none"
    "Cross-Origin-Opener-Policy"        = "same-origin"
  }

  depends_on = [helm_release.ingress_nginx]
}

data "kubernetes_service" "ingress_nginx_controller" {
  metadata {
    # Helm chart's default service name for the release name "ingress-nginx".
    name      = "ingress-nginx-controller"
    namespace = "ingress-nginx"
  }
  depends_on = [helm_release.ingress_nginx]
}

# Replaces infra/k8s/base/external-secret.yaml's ExternalSecret for this
# environment only — no External Secrets Operator / AWS Secrets Manager
# here. Same Secret name the Deployments already reference via
# `secretRef: {name: citramac-backend-secrets}`, so no manifest changes
# needed on the Kustomize side beyond simply not including
# external-secret.yaml (see infra/k8s/overlays/vps/kustomization.yaml).
resource "kubernetes_secret" "backend" {
  metadata {
    name      = "citramac-backend-secrets"
    namespace = kubernetes_namespace.citramac.metadata[0].name
  }

  type = "Opaque"

  data = {
    DJANGO_SECRET_KEY            = var.django_secret_key
    FIELD_ENCRYPTION_KEY         = var.field_encryption_key
    DJANGO_ALLOWED_HOSTS         = var.django_allowed_hosts
    CORS_ALLOWED_ORIGINS         = var.cors_allowed_origins
    FRONTEND_URL                 = var.frontend_url
    DATABASE_URL                 = var.database_url
    MIGRATION_DATABASE_URL       = var.migration_database_url
    REDIS_URL                    = var.redis_url
    POSTGRES_DB                  = var.postgres_db
    POSTGRES_USER                = var.postgres_user
    POSTGRES_PASSWORD            = var.postgres_password
    EMAIL_HOST                   = var.email_host
    EMAIL_PORT                   = var.email_port
    EMAIL_HOST_USER              = var.email_host_user
    EMAIL_HOST_PASSWORD          = var.email_host_password
    EMAIL_USE_TLS                = var.email_use_tls
    EMAIL_USE_SSL                = var.email_use_ssl
    DEFAULT_FROM_EMAIL           = var.default_from_email
    HIE_API_BASE_URL             = var.hie_api_base_url
    HIE_API_CLIENT_ID            = var.hie_api_client_id
    HIE_API_CLIENT_SECRET        = var.hie_api_client_secret
    SHA_ACTIVE_COVERAGE_STATUSES = var.sha_active_coverage_statuses
    DJANGO_ADMIN_URL             = local.django_admin_url
    DJANGO_ADMIN_ALLOWED_IPS     = var.django_admin_allowed_ips
  }
}

# ── Django admin path ───────────────────────────────────────────────────────
# Generated once and kept in state; read it with
#   terraform output -raw django_admin_url
resource "random_password" "admin_path" {
  length  = 24
  special = false
}

locals {
  django_admin_url = (
    !var.django_admin_enabled ? "" :
    var.django_admin_url != "" ? var.django_admin_url :
    "api/${random_password.admin_path.result}/"
  )
}

# ── Restart the backend when its Secret changes ─────────────────────────────
# Pods read the Secret only at start. The fingerprint is a hash, so no secret
# value is shown in the plan.
resource "terraform_data" "backend_secret_rollout" {
  triggers_replace = sha256(jsonencode(kubernetes_secret.backend.data))

  provisioner "local-exec" {
    interpreter = ["/bin/bash", "-c"]
    environment = {
      KUBECONFIG  = var.kubeconfig_path
      NAMESPACE   = kubernetes_namespace.citramac.metadata[0].name
      DEPLOYMENTS = join(" ", var.backend_deployments)
    }
    command = <<-EOT
      set -euo pipefail
      for d in $DEPLOYMENTS; do
        if kubectl -n "$NAMESPACE" get "deployment/$d" >/dev/null 2>&1; then
          kubectl -n "$NAMESPACE" rollout restart "deployment/$d"
        fi
      done
      for d in $DEPLOYMENTS; do
        if kubectl -n "$NAMESPACE" get "deployment/$d" >/dev/null 2>&1; then
          kubectl -n "$NAMESPACE" rollout status "deployment/$d" --timeout=5m
        fi
      done
    EOT
  }
}

# ── Host nginx hardening ────────────────────────────────────────────────────
# Written, tested with `nginx -t`, then reloaded. If the test fails (say the
# host's nginx.conf already sets server_tokens), the previous file is put
# back and the apply fails, so nginx is never left with a config it rejects.
# A change replaces the file in place (backed up first); there is no
# destroy-time removal, which would delete it before the new one is tested.
# To drop it: manage_host_nginx = false, then delete the file and reload nginx.
locals {
  host_nginx_snippet = <<-EOT
    # Managed by Terraform (infra/terraform/envs/vps). Do not edit here.
    # No nginx version in the Server header or on error pages.
    server_tokens off;
  EOT
}

resource "terraform_data" "host_nginx_hardening" {
  count            = var.manage_host_nginx ? 1 : 0
  triggers_replace = [var.host_nginx_snippet_path, local.host_nginx_snippet]

  provisioner "local-exec" {
    interpreter = ["/bin/bash", "-c"]
    environment = {
      SNIPPET = var.host_nginx_snippet_path
      CONTENT = local.host_nginx_snippet
    }
    command = <<-EOT
      set -euo pipefail
      backup=""
      if [[ -e $SNIPPET ]]; then backup=$(mktemp); cp -p "$SNIPPET" "$backup"; fi
      printf '%s' "$CONTENT" > "$SNIPPET.tmp" && chmod 0644 "$SNIPPET.tmp" && mv "$SNIPPET.tmp" "$SNIPPET"
      if ! nginx -t 2>&1; then
        if [[ -n $backup ]]; then mv "$backup" "$SNIPPET"; else rm -f "$SNIPPET"; fi
        echo "nginx -t failed with $SNIPPET; restored the previous state" >&2
        exit 1
      fi
      [[ -n $backup ]] && rm -f "$backup"
      systemctl reload nginx
    EOT
  }
}
