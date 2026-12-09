# DHA — Disaster Recovery Plan

## Objectives
- RTO: 24 hours — PENDING MANAGEMENT APPROVAL
- RPO: 24 hours — PENDING MANAGEMENT APPROVAL

## Assets
- PostgreSQL custom-format backups.
- Restic encrypted off-site repository in an independently located S3-compatible provider.
- `/opt/citramac/mediafiles` media directory.
- Kubernetes/Compose/Docker configuration and approved secret-manager recovery.
- Audit trail and WAL/PITR archive.

## Procedures
- DR-01: production server rebuild and restoration.
- DR-02: ransomware incident response.
- DR-03: selective database and attachment restoration.

## Verification
A fresh-server restoration must prove database, media, configuration, secrets, application health, attachment authorization and tenant isolation before DNS cutover.

## Deployment status
No standby server or live DR environment is claimed until provider provisioning and verification evidence exist.
