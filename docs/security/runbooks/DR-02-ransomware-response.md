# DR-02 — Ransomware Incident Response

## Roles
- Incident commander: PENDING MANAGEMENT ASSIGNMENT
- Security lead: PENDING MANAGEMENT ASSIGNMENT
- Database/media recovery lead: PENDING MANAGEMENT ASSIGNMENT
- Legal/privacy lead: PENDING MANAGEMENT ASSIGNMENT
- Communications lead: PENDING MANAGEMENT ASSIGNMENT

## Immediate actions
1. Isolate affected hosts and disable unapproved lateral movement.
2. Preserve volatile and forensic evidence; do not wipe disks before legal/security approval.
3. Disable public DNS/ingress traffic if active data exfiltration or malicious modification is suspected.
4. Revoke exposed credentials, API keys and refresh sessions through approved procedures.
5. Do not rely on infected backups; verify restic repository and PostgreSQL/WAL archive integrity from isolated credentials.

## Recovery
1. Provision clean infrastructure in the secondary location.
2. Restore only from immutable Object Lock copies verified as pre-incident and SHA-256 valid.
3. Restore database and media separately into an isolated environment.
4. Verify audit-chain integrity and application smoke tests.
5. Bring traffic back only after incident commander, security and management approval.

## Communications
Use out-of-band communication. Record decisions and timestamps. Legal counsel determines breach notification obligations; no statutory deadlines or citations are inferred here.

## Rollback
If clean restore cannot be proven, maintain isolation and do not reconnect production. Escalate to provider, backup custodian and incident-response authority.
