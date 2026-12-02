# VPS auto-deploy

Two single-node k3s servers deploy themselves the same way, from the same
`master`:

| Server | Site | Overlay |
|---|---|---|
| demo | `demo.citramac.com` | `infra/k8s/overlays/vps` (default) |
| live | `app.citramac.com` | `infra/k8s/overlays/live` (`OVERLAY_DIR`) |

Each server polls GitHub on its own; neither knows about the other, and a
commit reaches both only after CI passes. The live server's
`/etc/citramac-autodeploy.env` sets `API_BASE_URL`, `HEALTH_URL` and
`OVERLAY_DIR=/opt/citramac/app/infra/k8s/overlays/live`.

On each server, every 3 minutes a systemd timer
runs `citramac-autodeploy`, which looks for the newest `master` commit whose
**CI** workflow passed and deploys it.

## How it works

The server asks GitHub for the latest green commit (`git ls-remote`, then
one unauthenticated API call when `master` has moved). The repository is
public, so no credential is involved. GitHub holds no key to the server, and nothing
outside can trigger a deploy. A commit that has not passed CI (lint, bandit,
dependency audit, migrations check, the full test suite, the FHIR R4 and
Kenya Core validators, the frontend build and tests) is never deployed.

For each new green commit:

1. Fast-forward `/opt/citramac/app` to it. It never goes backwards, and it refuses if
   the checkout has local changes. If `master` was force-pushed but only commit
   metadata changed (a message reworded, a trailer removed), it finds the
   rewritten commit with exactly the deployed code and continues from that. A
   rewrite that changed the deployed code is refused: deploy by hand.
2. Build only what changed (`backend/`, `frontend/`) as `:candidate` and import
   it into k3s.
3. Backend: a one-off pod runs `migrate --check` on the candidate. If the database
   is behind, `pg_dump` it to `/opt/citramac/backup-autodeploy-<time>-<sha>.sql`
   (mode 600; the newest 14 of these are kept, hand-made backups are never
   touched), then migrate with `MIGRATION_DATABASE_URL`. A failed backup or
   migration stops the deploy. The running pods are not touched.
4. The old `:latest` becomes `:previous` and the candidate becomes `:latest`. Then
   `kubectl apply -k` of the overlay (`OVERLAY_DIR`, default `infra/k8s/overlays/vps`) runs and the changed deployments
   (backend + celery worker + beat, and/or frontend) restart and roll out.
5. `/healthz` must answer. If the rollout or health check fails, the images go back to
   `:previous`. **Migrations already applied stay applied.** The log and
   `status` say so, with the backup path.

A commit that fails is not retried. The next green commit is tried.

One-off pods are labelled `app=citramac-celery-worker`. The DB network policy
admits that label, and no Service routes traffic to it. A pod labelled
`app=citramac-backend` would receive live requests from the backend Service.

## Terraform

The deployer also applies `infra/terraform/envs/vps` on servers whose
`/etc/citramac-autodeploy.env` sets `TF_DIR`, the directory holding that
server's `terraform.tfvars` and `terraform.tfstate` (live:
`TF_DIR=/opt/citramac/terraform-live`). It runs after a deploy that changed
those files, after `install.sh`, or with `citramac-autodeploy terraform`:

1. The repo's `*.tf` files are copied into `TF_DIR` (the ones they replace are
   kept in `TF_DIR/.tf-replaced/<time>/`), then `init` and `plan`.
2. A plan that would delete or replace anything except the `terraform_data`
   restart/reload steps is **refused** and logged; apply it by hand after
   reviewing it. Anything else is applied.
3. A failed or refused apply never undoes the app deploy. It is shown by
   `status` and kept in `/var/lib/citramac-autodeploy/terraform_history`, and is
   not retried until the next change or a manual run.

What Terraform then does on the server, without anyone running kubectl:
generates the Django admin's hidden path (`terraform -chdir=$TF_DIR output -raw
django_admin_url`), restarts the backend, Celery worker and beat when their
Secret changes, adds the edge security headers in ingress-nginx, and drops
`server_tokens off;` into the host nginx (`nginx -t` first; a failing test
puts the old file back). `terraform` or `tofu` must be installed on the server.

## Operating it

```
citramac-autodeploy status      # deployed commit, last result, paused?
citramac-autodeploy pause       # before a manual deploy or maintenance
citramac-autodeploy resume
citramac-autodeploy terraform   # apply infra/terraform/envs/vps now (needs TF_DIR)
journalctl -u citramac-autodeploy -n 100     # full log of recent runs
cat /var/lib/citramac-autodeploy/history     # one line per deploy attempt
```

Pause it before deploying by hand, so the two cannot interleave. `resume`
records the checkout as deployed when a manual deploy moved it ahead, and a
run never deploys a green commit older than the checkout (the images are built
from the checkout). `:previous` is replaced only when an image actually
changes, so it stays a real rollback target. To retry a
failed commit after fixing the cause on the server, remove
`/var/lib/citramac-autodeploy/failed`.

## Installing or updating

As root on the VPS, after reviewing the change:

```
bash /opt/citramac/app/infra/vps/autodeploy/install.sh
```

If a run already refused a commit before the update, remove
`/var/lib/citramac-autodeploy/failed` so it is tried again.

The script is copied to `/usr/local/sbin`, not run from the checkout. A push
can change the application, but it cannot change the root-run deployer until
someone installs it. Settings (`APP_DIR`, `OVERLAY_DIR`, `API_BASE_URL`, `HEALTH_URL`,
`KEEP_BACKUPS`, `TF_DIR`, `TERRAFORM_BIN`, …) can be overridden in `/etc/citramac-autodeploy.env`.
