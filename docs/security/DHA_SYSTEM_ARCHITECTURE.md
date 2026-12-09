# DHA — System Architecture Document

## Application topology
- Django/DRF API behind reverse proxy/Ingress.
- React SPA frontend.
- PostgreSQL as the RLS-backed data store.
- Redis as cache/broker; no patient-data durability assumed.
- Celery workers and beat for asynchronous and scheduled security tasks.

## Security boundaries
- Organization/branch context is structural and enforced by RLS.
- Attachments are served only through authorized API endpoints.
- Audit trail is append-only and chain-verified.
- Secrets are sourced from environment/external-secret integration, never images.

## Availability states
- Single-server Compose deployment: repository-supported, no 99.9% claim.
- Warm standby: infrastructure preparation exists, provisioning pending.
- Managed PostgreSQL/multi-location: Terraform/management options pending.

## Pending architecture decisions
- Standby provider and location.
- Central logging platform.
- Database runtime/migration role provisioning.
- Replacement ingress controller verification.
