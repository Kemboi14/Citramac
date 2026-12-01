# Citramac Software Engineering & System Development Standard

**Document ID:** CIT-ENG-STD-001\
**Version:** 1.2\
**Status:** Draft for engineering and clinical review\
**Applies to:** All Citramac modules, applications, services, APIs, integrations, data stores, infrastructure, environments, and contributors\
**System:** Citramac Healthcare Information Management System (HMIS)\
**Owner:** Citramac Engineering / Technical Leadership\
**Approval:** Engineering / Technical Leadership and designated Clinical Governance representative\
**Review cycle:** At least annually, and whenever significant technology, security, regulatory, clinical, or architectural changes occur

------------------------------------------------------------------------

## 1. Purpose

This standard defines the minimum engineering practices required to
design, build, test, secure, release, and maintain software systems.

It establishes a consistent way of working across projects and teams so
that software is:

-   Secure by design and resilient against common attacks.
-   Reliable, maintainable, understandable, and testable.
-   Efficient in its use of computing and network resources.
-   Accessible and usable.
-   Properly documented and supportable.
-   Delivered through controlled, reviewable processes.
-   Compliant with applicable legal, contractual, privacy, and industry
    requirements.

This is the governing engineering baseline for Citramac. It applies consistently across the complete system and its lifecycle. Module-specific specifications may add stricter requirements but MUST NOT weaken this standard. Where a requirement is clinical, privacy-related, or security-sensitive, the relevant qualified owner must approve its interpretation and implementation.

## 2. Scope

This standard applies to:

-   Web, desktop, mobile, and embedded applications.
-   Frontend and backend code.
-   APIs, integrations, background workers, and scheduled jobs.
-   Databases, data pipelines, and storage systems.
-   Cloud infrastructure, servers, containers, and deployment
    configuration.
-   Authentication, authorization, and identity integrations.
-   Automated tests, build pipelines, and release processes.
-   Third-party libraries, services, and vendor integrations.
-   Development, testing, staging, and production environments.

All Citramac developers, QA personnel, project and technical leads, clinical reviewers, DevOps/operations personnel, contractors, and approved suppliers MUST follow this standard. It applies to new development, maintenance, bug fixes, refactoring, emergency changes, integrations, data migration, and production support.

## 3. Normative language

The words **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, and
**MAY** indicate requirement strength:

-   **MUST / MUST NOT:** Mandatory requirement.
-   **SHOULD / SHOULD NOT:** Expected practice. Any exception must have
    a documented reason and appropriate approval.
-   **MAY:** Optional practice.

A project may impose stricter requirements. It must not silently weaken
this standard.

## 4. Core engineering principles

Every project must apply these principles:

1.  **Security by design:** Consider threats and abuse cases before
    implementation, not only before release.
2.  **Privacy by design:** Collect, use, expose, and retain only the
    information needed for a defined purpose.
3.  **Simplicity:** Prefer the simplest design that safely meets the
    requirements.
4.  **Separation of concerns:** Keep presentation, business logic, data
    access, and infrastructure responsibilities distinct.
5.  **Least privilege:** Give users, services, and processes only the
    access they require.
6.  **Defense in depth:** Do not depend on one security control.
7.  **Fail safely:** Failures must not expose sensitive data, bypass
    authorization, or leave critical operations in an unsafe state.
8.  **Automate repeatable checks:** Use automated tests, code analysis,
    and deployment controls wherever practical.
9.  **Traceability:** Requirements, changes, reviews, tests, and
    releases must be traceable.
10. **Maintainability:** Code must be understandable by another
    competent developer, not only its original author.

## 5. Requirements and technical planning

Before implementation, the team MUST:

-   Understand the user or business problem and define acceptance
    criteria.
-   Identify affected modules, APIs, data models, integrations, and
    users.
-   Review existing implementation and established project conventions.
-   Identify security, privacy, availability, performance, and
    operational risks.
-   Identify data classification and applicable regulatory requirements.
-   Consider backward compatibility and migration impact.
-   Break work into reviewable changes.
-   Record significant design decisions and known trade-offs.

For significant features, the team SHOULD create a short technical
design covering architecture, data flow, API contracts, permissions,
failure handling, testing, deployment, and rollback.

Developers MUST NOT make broad or unrelated changes simply because they
are working in the same area.

## 6. Code quality and maintainability

### 6.1 General requirements

Code MUST:

-   Follow the project's agreed language and framework conventions.
-   Use clear, consistent names for variables, functions, classes,
    components, and files.
-   Be formatted consistently using the project's formatter.
-   Be linted and type-checked where supported.
-   Avoid duplicated business logic.
-   Avoid unnecessary complexity and deeply nested control flow.
-   Handle errors deliberately.
-   Remove dead code, temporary debugging statements, and unused imports
    before merging.
-   Avoid unexplained magic values; use named constants or
    configuration.
-   Keep functions and components focused on a clear responsibility.
-   Include comments for non-obvious decisions, not comments that merely
    repeat the code.

Developers SHOULD prefer small, cohesive functions and modules. There is
no universal line-count limit; complexity and clarity matter more than
arbitrary file-size targets.

### 6.2 Types and input handling

-   Use the language's type system wherever practical.
-   Avoid untyped values and broad escape hatches such as `any` unless
    justified.
-   Validate external input at system boundaries.
-   Do not assume frontend validation makes backend input safe.
-   Validate types, formats, lengths, ranges, enumerations, and
    relationships.
-   Normalize data consistently where appropriate.
-   Treat data received from users, browsers, files, integrations, and
    external services as untrusted.

### 6.3 Frontend standards

Frontend applications SHOULD:

-   Use reusable components with clear responsibilities.
-   Separate UI components from API access and business rules.
-   Centralize API clients and common error handling.
-   Provide loading, empty, success, and error states.
-   Prevent stale requests from overwriting newer screen state.
-   Avoid unnecessary re-renders and repeated network requests.
-   Use accessible labels, keyboard navigation, focus states, and
    semantic elements.
-   Avoid unsafe HTML injection and unsafe dynamic code execution.
-   Never embed private credentials, signing keys, or server secrets in
    client-side bundles.
-   Avoid storing sensitive data in browser storage unless a reviewed
    design explicitly requires it.

Frontend permission checks are for user experience only. They MUST NOT
be treated as authorization controls.

### 6.4 Backend standards

Backend services MUST:

-   Enforce authentication and authorization on every protected
    operation.
-   Validate all input independently of the frontend.
-   Apply business rules on the server.
-   Use parameterized queries or safe ORM methods.
-   Handle exceptions without returning internal stack traces or
    secrets.
-   Apply rate limits and abuse protections to sensitive or exposed
    endpoints as appropriate.
-   Use transactions for operations that require atomicity.
-   Enforce data ownership and tenant boundaries.
-   Return consistent, documented response formats.
-   Avoid trusting user IDs, tenant IDs, roles, prices, permissions, or
    status values supplied by clients without server-side verification.

Controllers and route handlers SHOULD remain focused on request
handling. Business rules should be placed in suitable service or domain
layers.

## 7. Security standard

Security requirements apply throughout design, development, testing,
deployment, and maintenance.

### 7.1 Authentication and sessions

-   Protected resources MUST require appropriate authentication.
-   Authentication mechanisms MUST use established, maintained protocols
    and libraries.
-   Passwords MUST be stored using an appropriate password-hashing
    algorithm with unique salts; plaintext and reversible password
    storage are prohibited.
-   Tokens and sessions MUST have defined expiry, renewal, revocation,
    and logout behaviour.
-   Sensitive authentication material MUST NOT be written to logs, URLs,
    source code, or client-visible error messages.
-   Multi-factor authentication SHOULD be enabled for privileged
    accounts and sensitive systems.
-   Authentication failures SHOULD be handled without revealing whether
    an account exists.

### 7.2 Authorization and access control

-   Authorization MUST be enforced by the server for every protected
    action and object.
-   Apply least privilege and deny access by default.
-   Check permissions at the level of the requested resource and action,
    not only at the page or menu level.
-   Verify ownership, tenant, organization, project, and other
    applicable boundaries.
-   Do not rely on hidden buttons, disabled controls, route guards, or
    frontend flags for security.
-   Privilege changes MUST take effect within a defined and acceptable
    period.
-   Administrative and service accounts MUST be controlled and reviewed.

### 7.3 API security

APIs MUST:

-   Use HTTPS/TLS in production.
-   Authenticate and authorize protected requests.
-   Validate request bodies, query parameters, headers, and path
    parameters.
-   Apply appropriate request size limits and rate limits.
-   Avoid exposing unnecessary fields or internal implementation
    details.
-   Enforce object-level and function-level authorization.
-   Protect against injection, mass assignment, replay, and insecure
    direct object reference risks.
-   Use safe CORS policies; do not allow arbitrary origins with
    credentials.
-   Define timeouts and safe handling for downstream service failures.
-   Document authentication, permissions, validation, and error
    responses.

### 7.4 Common application threats

Development teams MUST consider relevant risks including:

-   Injection (SQL, command, template, and other interpreter injection).
-   Cross-site scripting (XSS).
-   Cross-site request forgery (CSRF), where applicable.
-   Broken access control and insecure direct object references.
-   Server-side request forgery (SSRF).
-   Insecure deserialization and unsafe file processing.
-   Path traversal and unrestricted file upload.
-   Security misconfiguration.
-   Vulnerable or outdated dependencies.
-   Credential theft and secret exposure.
-   Denial of service and resource exhaustion.
-   Business-logic abuse and race conditions.

Use secure framework features and established libraries rather than
writing custom cryptography or authentication mechanisms.

### 7.5 Secrets management

-   Secrets MUST NOT be committed to source control.
-   Use an approved secrets manager or protected environment
    configuration.
-   Provide separate credentials for development, testing, staging, and
    production.
-   Rotate exposed or suspected-compromised secrets promptly.
-   Restrict access to production secrets.
-   Scan repositories and build artifacts for accidental secret
    exposure.
-   Never use real production credentials in automated tests.

### 7.6 Logging and monitoring

-   Log security-relevant events, failures, and administrative actions.
-   Do not log passwords, access tokens, private keys, or unnecessary
    sensitive personal data.
-   Protect logs against unauthorized access and tampering.
-   Use correlation/request IDs where useful.
-   Ensure errors returned to users do not reveal secrets, stack traces,
    database details, or internal paths.
-   Monitor unusual authentication, authorization, traffic, and
    administrative activity.

## 8. Privacy and data protection

Each system MUST:

-   Identify the types of personal and sensitive data it processes.
-   Define the purpose and lawful basis for processing where required.
-   Collect only data necessary for the stated purpose.
-   Restrict access based on legitimate work requirements.
-   Define retention, archival, and secure deletion rules.
-   Protect data in transit and at rest according to its sensitivity.
-   Avoid using production personal data in development or testing
    unless explicitly approved and appropriately protected.
-   Use anonymized or synthetic test data wherever practical.
-   Consider privacy impact assessments for high-risk processing.
-   Have documented processes for data incidents and authorized data
    requests.

Applicable privacy laws and contractual requirements take precedence
where they impose stricter controls.

## 9. Database and data integrity

Database changes MUST:

-   Be made through version-controlled migrations or an equivalent
    controlled process.
-   Be reviewed for data loss, locking, performance, and compatibility
    risks.
-   Use appropriate constraints, indexes, relationships, and transaction
    boundaries.
-   Preserve referential and business integrity.
-   Avoid destructive production changes without an approved recovery
    plan.
-   Protect sensitive data through appropriate access controls and
    encryption.
-   Use parameterized queries or safe ORM operations.
-   Consider concurrent updates and race conditions.
-   Include backup and restore considerations for material changes.

Production migrations SHOULD be backward-compatible where practical,
especially where application versions may overlap during deployment.

## 10. Performance and scalability

Developers MUST consider performance as part of implementation.

Systems SHOULD:

-   Avoid unnecessary API calls, database queries, and repeated
    computation.
-   Use pagination for potentially large result sets.
-   Fetch only the data required for a task.
-   Add indexes based on measured query patterns.
-   Use caching only with correct invalidation, authorization, and
    data-isolation rules.
-   Set timeouts for network and external-service calls.
-   Use background jobs for work that should not block user requests.
-   Avoid unbounded memory, file, and connection consumption.
-   Measure performance before and after material optimization.
-   Test expected and peak workloads for critical services.

Performance optimizations MUST NOT weaken authorization, privacy,
correctness, or auditability.

## 11. Error handling and resilience

-   Errors MUST be handled at appropriate boundaries.
-   User-facing messages SHOULD be understandable and actionable without
    exposing internal details.
-   Failed operations MUST NOT be reported as successful.
-   Partial failures MUST be represented accurately.
-   Critical multi-step operations SHOULD use transactions, idempotency,
    retries, or compensating actions as appropriate.
-   Retries MUST be bounded and designed to avoid duplicate side
    effects.
-   External dependencies MUST have sensible timeouts and failure
    handling.
-   Systems SHOULD provide health checks and operational monitoring.
-   Recovery and rollback procedures MUST be considered for critical
    releases.

## 12. Testing standard

Testing must be proportionate to risk and must cover normal behaviour,
invalid behaviour, failure paths, and security boundaries.

### 12.1 Required test categories

  -----------------------------------------------------------------------
  Test type                           Purpose
  ----------------------------------- -----------------------------------
  Unit tests                          Verify individual functions,
                                      components, and business rules

  Integration tests                   Verify interactions between
                                      modules, services, and databases

  API tests                           Verify contracts, validation,
                                      authentication, and authorization

  End-to-end tests                    Verify complete user workflows

  Regression tests                    Confirm existing behaviour remains
                                      correct

  Security tests                      Identify access-control flaws and
                                      common vulnerabilities

  Performance tests                   Assess latency, throughput, and
                                      resource use

  Accessibility tests                 Check usability for people using
                                      assistive technologies
  -----------------------------------------------------------------------

Not every change requires every test category. The developer and
reviewer MUST select tests based on impact and risk, and document
important exclusions.

### 12.2 Test data

-   Prefer synthetic or anonymized data.
-   Do not commit real credentials or unnecessary personal data.
-   Tests MUST be repeatable and isolated.
-   Tests MUST NOT unexpectedly target production services or production
    data.
-   Mocks MUST NOT be treated as proof that backend security works.
-   Critical authorization rules MUST be tested against the real
    API/service boundary.

### 12.3 Test quality

Tests SHOULD be deterministic, readable, maintainable, and focused on
observable behaviour. Tests MUST NOT be weakened or removed merely to
make a pipeline pass. A failing test must be investigated and resolved
or formally documented.

## 13. Code review and pull requests

All production-bound changes MUST be reviewed by at least one authorized
reviewer who did not solely rely on the author's explanation.

Pull requests MUST include:

-   A clear summary and linked issue or requirement.
-   Scope of frontend, backend, API, database, and infrastructure
    changes.
-   Relevant testing performed and results.
-   Security and privacy impact.
-   Migration and deployment impact.
-   Screenshots or recordings for material UI changes, where useful.
-   Known limitations and follow-up work.

Reviewers MUST consider:

-   Correctness and acceptance criteria.
-   Security and authorization.
-   Data integrity and privacy.
-   Clinical or business safety where applicable.
-   Error handling and edge cases.
-   Test coverage and quality.
-   Performance and maintainability.
-   Documentation and operational impact.

Approvals MUST NOT be bypassed through direct pushes to protected
production branches.

## 14. Git and source control

Teams MUST:

-   Use version control for source code, configuration templates,
    migrations, tests, and relevant documentation.
-   Keep secrets, local databases, build outputs, caches, and
    unnecessary generated files out of repositories.
-   Use meaningful commit messages.
-   Keep changes focused and reviewable.
-   Use branches and pull requests according to the project's workflow.
-   Protect important branches.
-   Require CI checks before merging.
-   Avoid force-pushing shared branches unless the team has an agreed
    recovery process.
-   Resolve merge conflicts carefully and rerun relevant tests.
-   Tag or otherwise identify production releases.

A `.gitignore` file is required and MUST be reviewed for the project's
technology stack.

## 15. CI/CD and release management

Automated pipelines SHOULD run appropriate checks on every pull request
and release candidate.

Recommended checks include:

-   Formatting and linting.
-   Type checking and compilation.
-   Unit and integration tests.
-   Dependency and vulnerability scanning.
-   Secret scanning.
-   Static application security testing (SAST).
-   Infrastructure-as-code scanning, where applicable.
-   Build and artifact verification.

Production deployment MUST be controlled, authorized, traceable, and
monitored.

Before a material release:

-   Confirm required reviews and automated checks.
-   Review database migrations.
-   Confirm environment configuration and secrets.
-   Prepare a rollback or recovery plan.
-   Verify backups and recovery requirements where relevant.
-   Deploy through the approved pipeline.
-   Perform post-deployment smoke tests.
-   Monitor logs, errors, and system health.

Development and staging environments MUST be separated from production.
Production data and credentials MUST NOT be copied into lower
environments without explicit approval and safeguards.

## 16. Dependency and third-party management

-   Use maintained dependencies from trusted sources.
-   Pin or lock dependency versions using the ecosystem's standard
    lockfile.
-   Review dependency licenses and compatibility.
-   Monitor known vulnerabilities.
-   Remove unused dependencies.
-   Update vulnerable packages in a risk-based and timely manner.
-   Review third-party integrations for data sharing, permissions,
    availability, and security.
-   Do not introduce an untrusted package or service without appropriate
    review.

## 17. Documentation

Documentation MUST be updated when changes affect system behaviour,
setup, operations, APIs, data structures, permissions, or architecture.

Projects SHOULD maintain:

-   README and local development instructions.
-   Architecture overview and key decisions.
-   Environment variable reference without actual secret values.
-   API documentation.
-   Database migration guidance.
-   Testing instructions.
-   Deployment and rollback instructions.
-   Operational runbooks.
-   Security and incident-response procedures.
-   Known limitations and technical debt.

Documentation must be accurate and kept close to the code it describes.

## 18. Accessibility and user experience

User-facing systems SHOULD:

-   Use semantic HTML or platform-native accessibility features.
-   Support keyboard navigation.
-   Provide visible focus indicators.
-   Associate labels with form controls.
-   Provide meaningful error messages.
-   Avoid communicating status through colour alone.
-   Support appropriate contrast and text scaling.
-   Use consistent interaction patterns.
-   Prevent accidental destructive actions through confirmation or
    recovery mechanisms.

Projects SHOULD use WCAG 2.2 AA as a target where applicable, subject to
the needs and constraints of the product.

## 19. Domain-specific safety requirements

Some systems require additional controls beyond this general standard.

### 19.1 Healthcare and clinical systems

Healthcare systems MUST apply additional clinical safety and health-data
protections, including:

-   Patient-level and facility-level authorization.
-   Strong tenant isolation where multi-tenancy is used.
-   Clinician identity and role verification.
-   Auditable access to and modification of clinical records.
-   Safe handling of prescriptions, allergies, medication
    administration, and clinical decisions.
-   Clear distinction between draft, pending, approved, administered,
    cancelled, and discontinued states.
-   Prevention or detection of duplicate and conflicting clinical
    actions.
-   Clinically reviewed validation rules.
-   Safe correction and amendment of clinical records without silently
    erasing history.
-   Appropriate downtime, backup, restoration, and incident procedures.
-   Privacy-conscious use of test data.

Clinical decision support MUST be validated by qualified clinical
stakeholders. Software developers MUST NOT independently invent or
change clinical thresholds, prescribing rules, or treatment protocols.

Relevant references may include ISO 27799, applicable health-sector
requirements, HL7 FHIR where interoperability is needed, and applicable
national health and data-protection laws. Using a standard or protocol
does not by itself establish compliance.

### 19.2 Financial and payment systems

Systems processing money SHOULD additionally enforce:

-   Server-side price and amount calculation.
-   Transaction integrity and reconciliation.
-   Idempotency for payment operations.
-   Strict authorization for refunds and adjustments.
-   Auditable financial events.
-   Appropriate payment-provider integration and compliance
    requirements.

### 19.3 Other regulated or high-impact systems

Projects handling children's data, identity data, critical
infrastructure, employment decisions, or other high-impact information
MUST identify applicable sector-specific requirements and obtain
appropriate specialist review.

## 20. Issue and defect management

Every issue MUST include enough information to reproduce, assess,
prioritize, and verify the problem.

A defect report SHOULD include:

-   Summary and affected feature.
-   Environment and software version.
-   Reproduction steps.
-   Expected result.
-   Actual result.
-   Evidence with sensitive information removed.
-   Impact and affected users or data.
-   Severity and priority.
-   Workaround, if any.
-   Proposed verification steps.

### 20.1 Severity guidance

  -----------------------------------------------------------------------
  Severity                Definition              Release handling
  ----------------------- ----------------------- -----------------------
  Critical                Active compromise,      Stop affected release
                          major data exposure,    or operation; immediate
                          severe safety risk, or  response
                          system-wide outage      

  High                    Serious security, data  Normally blocks release
                          integrity, safety, or   until fixed or formally
                          core workflow failure   risk-approved

  Medium                  Material defect with    Prioritize and resolve
                          limited scope or        according to risk
                          available workaround    

  Low                     Minor usability,        Schedule through normal
                          cosmetic, or low-impact backlog
                          issue                   
  -----------------------------------------------------------------------

Severity describes impact. Priority describes how urgently the team
should act. They SHOULD be recorded separately.

## 21. Change management and technical debt

-   Material architectural changes MUST be reviewed before
    implementation.
-   Technical debt SHOULD be recorded with its impact and proposed
    remediation.
-   Temporary workarounds MUST have an owner and review date.
-   Breaking API or data changes MUST be communicated to affected
    consumers.
-   Feature flags MAY be used for controlled rollout, but MUST NOT
    replace authorization.
-   Changes to security-sensitive or safety-critical logic require
    appropriate specialist review.

## 22. Monitoring, incident response, and maintenance

Production systems MUST have an identified operational owner.

Teams SHOULD monitor:

-   Availability and service health.
-   Error rates and latency.
-   Resource usage.
-   Failed jobs and integrations.
-   Authentication and authorization anomalies.
-   Security alerts and dependency advisories.
-   Backup completion and restoration readiness.

Security and privacy incidents MUST be reported through the
organization's incident process. Teams MUST preserve relevant evidence,
contain the incident, assess impact, remediate the cause, and meet
applicable notification obligations.

## 23. Definition of Done

A feature or change is complete only when all applicable conditions are
satisfied:

-   [ ] Requirements and acceptance criteria are met.
-   [ ] Existing architecture and conventions have been respected.
-   [ ] Code is readable, formatted, and linted.
-   [ ] Types and validation are appropriate.
-   [ ] Authentication and authorization have been verified where
    relevant.
-   [ ] Privacy and data-protection impacts have been considered.
-   [ ] Error, loading, empty, and failure states are handled where
    relevant.
-   [ ] Appropriate automated tests pass.
-   [ ] Security checks have been completed based on risk.
-   [ ] Database changes and migrations have been reviewed.
-   [ ] Documentation has been updated.
-   [ ] Pull request review is approved.
-   [ ] CI checks pass.
-   [ ] Deployment and rollback implications have been considered.
-   [ ] Monitoring or support requirements are addressed.

A feature is not complete merely because it works on the developer's
machine.

## 24. Exceptions and compliance

Exceptions to mandatory requirements MUST:

1.  Identify the exact requirement being excepted.
2.  Explain the technical or business reason.
3.  Assess security, privacy, safety, and operational risks.
4.  Define compensating controls.
5.  Identify an accountable approver.
6.  Include an expiry or review date.
7.  Be recorded in the project's risk or decision register.

Critical security, privacy, or safety risks MUST NOT be accepted
informally by an individual developer.

Engineering leadership is responsible for maintaining this standard,
supporting teams in applying it, and reviewing exceptions. Project leads
are responsible for ensuring that project-specific requirements are
documented and enforced.

## 25. Recommended reference frameworks

Use current, authoritative editions and adapt them to the system's risk
and context:

-   OWASP Application Security Verification Standard (ASVS).
-   OWASP Top 10 and OWASP API Security Top 10.
-   NIST Cybersecurity Framework.
-   NIST Secure Software Development Framework (SSDF).
-   ISO/IEC 27001 and ISO/IEC 27002.
-   ISO/IEC 27701 where privacy information management is relevant.
-   WCAG 2.2 for web accessibility.
-   ISO 27799 for health informatics security where applicable.
-   HL7 FHIR for healthcare interoperability where applicable.

This document is an internal engineering baseline, not a certification
or legal compliance declaration. Teams must verify the current
requirements that apply to their jurisdiction, sector, contracts, and
system.


## 26. Citramac system-wide architecture and consistency requirements

### 26.1 System-wide consistency

- All modules MUST follow the approved Citramac architecture, design system, terminology, permission model, API conventions, error handling, audit approach, and data ownership rules.
- Developers MUST inspect existing modules and shared services before introducing a new pattern, dependency, component, endpoint, or data structure.
- Common functionality such as authentication, authorization, tenant resolution, audit events, validation, notifications, file handling, and API error handling SHOULD be implemented through approved shared services rather than duplicated independently in each module.
- A module MUST NOT create a parallel authentication, authorization, audit, patient identity, or tenant-resolution mechanism without an approved architecture decision.
- Cross-module changes MUST identify affected workflows and consumers and include regression testing.
- Shared components MUST remain configurable through documented interfaces; they MUST NOT contain hidden assumptions about one tenant, facility, role, or clinical service.

### 26.2 Architecture and dependency boundaries

- Presentation components MUST NOT directly implement critical clinical policy or bypass backend services.
- Business rules MUST have a clearly defined authoritative location. Rules affecting permissions, prescribing, billing, patient identity, or clinical state MUST be enforced on the server.
- Modules MUST communicate through documented service or API contracts, not by directly modifying another module's internal state or tables without an approved design.
- Circular dependencies and uncontrolled cross-module imports SHOULD be avoided.
- Architectural changes MUST include a documented rationale, impact assessment, migration strategy, and approval from the technical owner.
- New dependencies, frameworks, infrastructure services, or architectural patterns MUST be justified by a concrete requirement and reviewed for security, maintenance, licensing, compatibility, and operational cost.

### 26.3 Configuration and feature flags

- Environment-specific settings MUST be externalized from source code.
- Defaults MUST be safe. Debug mode, verbose diagnostics, test accounts, permissive CORS, and development-only endpoints MUST NOT be enabled in production.
- Feature flags MUST have an owner, purpose, default state, and removal/review plan.
- Feature flags MUST NOT be used as a substitute for authorization or tenant isolation.
- Tenant-specific configuration MUST be validated and isolated; one tenant's configuration MUST NOT unintentionally affect another tenant.

## 27. Citramac identity, tenancy, and access-control requirements

### 27.1 Tenant and facility isolation

Citramac is a multi-tenant healthcare system. Tenant isolation is a critical security boundary.

- Every tenant-owned record MUST have an unambiguous tenant ownership relationship, directly or through a rigorously enforced parent relationship.
- The authenticated server-side context MUST determine the tenant and permitted facilities. The server MUST NOT trust a tenant ID, facility ID, branch ID, or organization ID merely because it was supplied by the browser.
- Every read, create, update, delete, export, search, report, background job, file access, and integration operation MUST enforce the applicable tenant and facility scope.
- Tenant and facility filters MUST be applied in the service/data-access layer and, where supported by the architecture, reinforced by database constraints or row-level security.
- Cross-tenant access MUST be denied by default and tested using separate tenant identities and records.
- Background workers, scheduled jobs, exports, caches, search indexes, object storage paths, and analytics pipelines MUST preserve tenant context and isolation.
- Cache keys and asynchronous task payloads MUST include the correct security scope; sensitive responses MUST NOT be shared across users or tenants.
- Platform administrators' cross-tenant access MUST be explicitly privileged, justified, audited, and limited to approved operational purposes.

### 27.2 Patient-level and facility-level authorization

- Authentication proves identity; it does not by itself grant access to a patient record.
- The backend MUST verify the user's active role, tenant, facility/branch membership, assigned responsibilities, and requested action for each protected resource.
- Authorization MUST be checked for individual objects and actions, not only for navigation menus or routes.
- Patient identifiers and record IDs MUST be treated as untrusted references. Changing an ID MUST NOT enable access to another patient's data (IDOR/BOLA protection).
- Access to sensitive records MUST follow approved care relationships, operational duties, emergency-access rules, and organizational policy.
- Emergency or break-glass access, if implemented, MUST require a reason, create a high-priority audit event, and be subject to retrospective review.
- Role and permission changes, account suspension, tenant membership removal, and session revocation MUST take effect within a defined operational period.
- Service accounts MUST have distinct identities, minimum permissions, rotation procedures, and ownership.

### 27.3 Authentication lifecycle

- Login, OTP, MFA, password reset, invitation, account recovery, session renewal, logout, and account deactivation MUST be treated as security-sensitive workflows.
- OTPs MUST be short-lived, single-use, rate-limited, purpose-bound, and protected against enumeration and replay.
- Authentication responses MUST avoid revealing whether an unrecognized patient, tenant, or user account exists unless explicitly required by an approved workflow and privacy assessment.
- Privileged and remote access SHOULD require MFA in accordance with the approved identity policy.
- Tokens MUST be stored and transmitted using a reviewed secure design; they MUST NOT be placed in URLs, logs, analytics events, or error reports.
- The system MUST define session idle timeout, absolute lifetime, revocation, and re-authentication requirements for sensitive actions.

## 28. Clinical data, workflow, and patient-safety requirements

### 28.1 Clinical source of truth and workflow states

- Each clinical record type MUST have a documented source of truth, owner, lifecycle, and allowed state transitions.
- Clinical workflows MUST distinguish draft, submitted, pending review, approved, rejected, completed, cancelled, amended, and other applicable states. The exact states MUST be defined for each workflow; similar labels MUST NOT be treated as interchangeable.
- State transitions MUST be validated on the server against the current state, user authority, clinical workflow, and relevant preconditions.
- The system MUST prevent invalid transitions, unauthorized backdating, silent overwriting, and duplicate completion of safety-critical actions.
- Clinical records MUST preserve provenance, author, timestamps, responsible facility, and amendment history as applicable.
- Corrections MUST use a traceable amendment or correction process. Historical clinical facts MUST NOT be silently erased or rewritten.
- Clinical interfaces MUST clearly communicate the status and freshness of information and MUST NOT imply that a draft or pending record is finalized.

### 28.2 Clinical rules and decision support

- Clinical thresholds, screening rules, risk scores, medication protocols, contraindications, and treatment pathways MUST be specified and approved by qualified clinical stakeholders before implementation.
- Each rule MUST have an identified owner, source/reference, version, effective date, test cases, and review date where applicable.
- Developers MUST NOT invent, infer, or independently alter clinical thresholds or treatment rules while refactoring code.
- Changes to clinical rules MUST include clinical review, regression tests for expected and boundary cases, and a documented change history.
- Automated alerts MUST be clinically meaningful, explain their basis where appropriate, and avoid misleading or unsupported certainty.
- The system MUST provide a safe process for handling unavailable decision-support services without silently bypassing mandatory safety checks.

### 28.3 Medication and prescribing safety

Medication workflows MUST receive enhanced review because errors can cause direct patient harm.

- Medication catalogue identity, ingredient, strength, formulation, dose, unit, route, frequency, duration, indication, and quantity MUST be validated according to approved clinical and catalogue rules.
- Allergy status, documented reactions, contraindications, interactions, and relevant patient factors MUST be handled according to clinically approved requirements.
- Allergy overrides MUST require appropriate authorization, a reason, and an auditable record; the system MUST preserve the original allergy information.
- Prescribing, ordering, cosigning, dispensing, administration, withholding, discontinuation, and reconciliation MUST be distinct actions with explicit permissions and traceable actors.
- The server MUST enforce prescriber and cosigner authority, separation-of-duties rules where required, order status, patient association, tenant scope, and duplicate-action protection.
- PRN orders MUST enforce clinically approved indication, dose, route, minimum interval, and maximum dose rules where applicable. The system MUST make the relevant limit and administration history available to authorized users.
- Administration records MUST capture the required medication, dose, route, time, administering user, and outcome/documentation fields defined by clinical policy.
- Medication decisions MUST be atomic where necessary and protected against concurrent or repeated requests.
- A frontend button being hidden or disabled MUST NOT be treated as evidence that a medication action is authorized.

### 28.4 Clinical documentation and patient identity

- Patient matching and identity resolution MUST use approved identifiers and workflows; developers MUST NOT assume that names alone uniquely identify a patient.
- Merging, unmerging, correcting, or de-duplicating patient identities MUST be restricted, traceable, and recoverable under an approved process.
- Clinical notes, assessments, observations, diagnoses, referrals, and documents MUST retain authorship, timestamps, context, and amendment history as applicable.
- The interface MUST clearly distinguish patient identity and encounter context, especially when switching between patients or facilities.
- Patient context MUST be cleared or revalidated during patient switches. Asynchronous responses for a previous patient MUST NOT overwrite or appear in the new patient's workspace.
- Sensitive information MUST not appear in browser console output, client-side telemetry, URLs, or generic error messages.

## 29. FHIR and healthcare interoperability requirements

### 29.1 FHIR baseline

- Citramac's current interoperability baseline is HL7 FHIR R4 (4.0.1), unless an approved architecture decision changes it.
- FHIR resources, profiles, extensions, terminology bindings, search parameters, and operation definitions MUST be documented and version-controlled.
- The system MUST distinguish internal domain models from external FHIR representations through a defined integration/translation layer where appropriate.
- FHIR implementation MUST use validated resource structures and documented profiles; developers MUST NOT assume that syntactically valid JSON is clinically or semantically valid FHIR.
- FHIR resource references, identifiers, patient links, and tenant context MUST be validated to prevent cross-patient and cross-tenant disclosure.
- Interoperability failures MUST be observable and safely retriable without creating duplicate clinical records or transactions.

### 29.2 Future compatibility

- Internal models SHOULD avoid unnecessary coupling to one FHIR release.
- Future FHIR version support SHOULD be implemented through explicit adapters, mappings, or versioned interfaces rather than forcing a rewrite of core clinical workflows.
- Version upgrades MUST include compatibility analysis, profile and terminology review, migration planning, conformance tests, and partner coordination.
- The system MUST NOT silently change resource semantics or profile versions in a way that breaks existing integrations.

### 29.3 Terminology and data exchange

- Clinical codes and terminology systems MUST be used consistently and with documented versions where applicable.
- Code-system, value-set, and terminology changes MUST be reviewed for clinical and interoperability impact.
- Inbound data MUST be validated, provenance recorded, and mapped through approved rules before becoming part of the clinical record.
- Outbound data MUST be filtered according to authorization, consent/legal basis, purpose, and minimum-necessary disclosure requirements.

## 30. API, integration, and event-processing standards for Citramac

- Every API MUST have a documented contract, versioning strategy, authentication model, authorization rules, validation rules, and error format.
- Breaking API changes MUST use an approved versioning/deprecation process and MUST NOT unexpectedly break existing clients or integrations.
- APIs MUST implement object-level and function-level authorization, tenant scoping, input validation, rate limiting, safe pagination, and request-size limits as appropriate.
- Sensitive actions MUST use server-side state checks and appropriate idempotency controls.
- Webhooks and inbound integration calls MUST verify authenticity using approved mechanisms, validate payloads, prevent replay where relevant, and avoid trusting source IP alone as authentication.
- External calls MUST use timeouts, bounded retries, and safe failure handling. Retries MUST NOT create duplicate patients, prescriptions, claims, payments, messages, or clinical events.
- Background jobs MUST carry a validated tenant/security context and MUST re-check authorization or execution authority where needed.
- Integration credentials MUST be scoped, protected, rotated, and attributable to an owning service or integration.
- API responses MUST return only the fields required for the authorized purpose.

## 31. Audit trail, privacy, and records governance

### 31.1 Audit events

- Citramac MUST maintain auditable events for access to and modification of sensitive clinical and administrative records, as required by the approved audit policy.
- Audit records SHOULD capture actor identity, action, affected resource, tenant/facility context, timestamp, outcome, source/correlation identifier, and reason where appropriate.
- Audit trails MUST be protected from unauthorized alteration and deletion. Application users MUST NOT be able to edit or erase audit history through ordinary application functions.
- Audit events MUST be generated server-side for security- and safety-critical actions; frontend-only logs are insufficient.
- Failed access attempts, privileged access, break-glass events, exports, identity changes, permission changes, and medication decisions MUST be auditable according to policy.
- Audit logs MUST avoid storing passwords, tokens, unnecessary clinical note content, or other excessive sensitive data.
- Retention, access, export, and disposal of audit data MUST follow approved legal, contractual, and organizational requirements.

### 31.2 Privacy and disclosure

- Access, use, export, print, download, messaging, and sharing of patient data MUST be purpose-limited and authorized.
- Reports and exports MUST apply the same tenant, facility, and user permissions as the source records.
- Test, demo, training, screenshot, and support evidence MUST use synthetic or appropriately de-identified information unless explicit approval and safeguards permit otherwise.
- Data retention and deletion MUST account for clinical record retention obligations, legal holds, audit requirements, and approved records policies.
- Privacy-impacting features MUST be reviewed before implementation, not after release.

## 32. File, document, and attachment security

- File uploads MUST validate allowed file types, actual content/signatures where practical, size, filename, and storage destination.
- Uploaded files MUST be treated as untrusted and scanned or safely processed according to the approved security design.
- Files MUST be stored outside publicly executable web paths or in an appropriately protected object store.
- Downloads and previews MUST enforce authorization, tenant, facility, and patient-level access on every request.
- Publicly guessable file URLs MUST NOT grant access to confidential patient documents.
- File names and metadata MUST be normalized to prevent path traversal and injection.
- Document previews, OCR, conversion, and external processing services MUST be reviewed for data leakage, retention, and access control.
- File deletion and replacement MUST preserve required clinical provenance and retention history.

## 33. AI-assisted development and automated code generation

AI coding assistants and code-generation tools MAY be used only under the following controls:

- Developers MUST review, understand, test, and take responsibility for all generated code before committing it.
- AI-generated code MUST follow this standard and the existing Citramac architecture.
- No patient-identifiable data, production credentials, access tokens, private keys, or confidential records may be entered into unapproved AI tools.
- Generated dependencies, code snippets, migrations, tests, and security-sensitive logic MUST be independently checked for correctness, licensing, vulnerabilities, and hidden behaviour.
- AI output MUST NOT be treated as clinical authority. Clinical rules and treatment content require qualified clinical approval.
- AI tools MUST NOT autonomously merge or deploy changes to production.
- Tests generated by AI MUST be reviewed to ensure they assert meaningful behaviour and do not merely reproduce implementation assumptions.

## 34. Citramac issue, defect, and change workflow

Every issue MUST be traceable from requirement through implementation, review, testing, and release.

### 34.1 Issue requirements

A development issue SHOULD include:

- Unique issue identifier and affected module/workflow.
- Problem statement and business/clinical context.
- Expected behaviour and acceptance criteria.
- Current behaviour and reproducible steps for defects.
- Affected roles, tenants, facilities, patient-data classes, APIs, and integrations.
- Security, privacy, clinical safety, data integrity, and performance impact.
- Severity, priority, owner, dependencies, and target release.
- Required tests and evidence for verification.

### 34.2 Developer workflow for every issue

Before changing code, the developer MUST:

1. Read the complete issue and confirm acceptance criteria.
2. Inspect the existing implementation, related tests, API contracts, data model, and shared components.
3. Identify impacted modules, roles, tenants, facilities, workflows, and integrations.
4. Assess security threats, privacy impact, clinical risk, and migration/backward-compatibility concerns.
5. Propose the smallest safe implementation and identify files or services expected to change.
6. Ask for clarification before making assumptions about ambiguous clinical, security, or business rules.

During implementation, the developer MUST:

1. Follow established architecture and naming conventions.
2. Keep changes focused; avoid unrelated refactoring.
3. Validate input and enforce critical rules on the server.
4. Add or update tests for success, failure, boundary, authorization, and regression cases as appropriate.
5. Update documentation, API contracts, and migrations where affected.
6. Review the final diff for accidental changes, secrets, debug code, generated files, and unrelated formatting.

Before closing the issue, the developer and reviewer MUST verify acceptance criteria, test evidence, security and clinical impact, and deployment requirements. QA MUST record actual results; tests that were not run MUST NOT be reported as passed.

### 34.3 Defect severity and release handling

- Critical: confirmed or suspected active compromise, cross-tenant exposure, severe patient-safety risk, irreversible clinical data corruption, or system-wide outage. Contain immediately and block affected release/operation.
- High: serious authorization weakness, patient-data exposure, unsafe clinical state transition, medication safety defect, or failure of a core clinical workflow. Block release until corrected or formally handled under an approved risk process.
- Medium: material defect with limited scope or a safe workaround. Prioritize based on clinical, security, and operational impact.
- Low: minor cosmetic or low-impact usability issue. Schedule through the normal backlog.

Severity and priority MUST be recorded separately. A security or clinical risk MUST NOT be downgraded solely to meet a delivery date.

## 35. Citramac release gates and operational readiness

A change MUST NOT be released to production unless all applicable gates are satisfied:

- Requirements and acceptance criteria are approved.
- Code review is complete and required approvals are recorded.
- Automated CI checks pass.
- Relevant unit, integration, API, regression, and end-to-end tests pass.
- Authorization and tenant-isolation tests pass for affected protected operations.
- Clinical validation is recorded for changes to clinical workflows or rules.
- Database migrations are reviewed, tested, and have a recovery strategy.
- Security findings are triaged; unresolved critical findings block release.
- Configuration and secrets are verified for the target environment.
- Backup, monitoring, rollback, and incident-response implications are addressed.
- Staging verification and post-deployment smoke tests are completed.
- Release notes and support/operations information are updated.

Emergency changes MUST still preserve auditability, authorization, evidence, and a post-change review. Emergency status MUST NOT become a routine bypass for review or testing.

## 36. Citramac Definition of Done

A Citramac issue or feature is complete only when all applicable conditions are met:

- [ ] The issue, scope, and acceptance criteria are clear and satisfied.
- [ ] Existing architecture and shared conventions are respected.
- [ ] Code is clean, typed where supported, formatted, linted, and free of temporary debugging code.
- [ ] Backend validation and authorization are enforced for protected operations.
- [ ] Tenant, facility, and patient boundaries are verified where applicable.
- [ ] Privacy and data-minimization impacts are considered.
- [ ] Clinical rules have qualified approval where required.
- [ ] Loading, empty, success, failure, and stale-data states are handled where applicable.
- [ ] Unit, integration, API, security, and regression tests appropriate to risk pass.
- [ ] Audit events are verified for sensitive actions.
- [ ] Database migrations and backward compatibility are reviewed.
- [ ] API/FHIR contracts and documentation are updated where affected.
- [ ] Pull request review and required specialist approvals are complete.
- [ ] CI quality and security gates pass.
- [ ] Deployment, monitoring, rollback, and support implications are addressed.
- [ ] QA evidence accurately records what was tested and what remains outstanding.

A feature is not complete merely because it works on a developer's machine or appears correct in the browser.


## 37. Citramac data architecture and data lifecycle

### 37.1 Data ownership and classification

- Each data domain MUST have an identified owner responsible for its definitions, quality rules, access policy, retention, and lifecycle.
- Data MUST be classified using an approved Citramac classification scheme (for example: public, internal, confidential, and restricted/health information). The classification scheme and handling rules MUST be documented before production use.
- Patient-identifiable and clinical data MUST be treated as restricted health information unless an approved classification decision establishes otherwise.
- Data dictionaries MUST define important fields, units, allowed values, nullability, provenance, and relationships. Ambiguous or duplicated concepts SHOULD be resolved through shared domain definitions.
- Developers MUST NOT introduce a second source of truth for patient identity, medication catalogue data, tenant membership, or other shared domains without an approved architecture decision.

### 37.2 Data lifecycle and quality

- Collection, validation, use, sharing, archival, retention, export, correction, and deletion MUST follow approved data-governance rules.
- Data quality controls SHOULD address completeness, validity, consistency, uniqueness, timeliness, and provenance.
- Imports and bulk updates MUST be validated before committing changes. Large or high-risk imports MUST support preview, reconciliation, error reporting, and controlled rollback or compensation.
- Data corrections MUST preserve required provenance and history. A correction MUST NOT silently conceal the original value where clinical or legal traceability is required.
- Data retention periods MUST be defined by the accountable records/privacy owner with reference to applicable law and policy; developers MUST NOT invent retention periods.
- Deletion and anonymization processes MUST account for backups, replicas, search indexes, caches, exports, attachments, and downstream processors.

### 37.3 Database access and isolation

- Database access MUST use dedicated application identities with least privilege; application runtime identities MUST NOT use database superuser or owner privileges.
- Where PostgreSQL row-level security (RLS) is used, policies MUST be tested for normal users, privileged users, background jobs, connection pooling, and migration roles. RLS MUST NOT be assumed effective merely because a policy exists.
- Tenant scope MUST be established from trusted server-side identity/context and applied consistently to every query path, including raw SQL, ORM queries, reports, exports, admin tools, and asynchronous jobs.
- Raw SQL MUST be parameterized. Dynamic identifiers, sort fields, and SQL fragments MUST be selected from allowlists rather than interpolated from untrusted input.
- Database migrations MUST be repeatable in controlled environments, reviewed for locking and data-volume impact, and accompanied by a recovery strategy for destructive or irreversible operations.
- Production database access MUST be restricted, attributable, monitored, and performed through approved operational procedures.

## 38. Encryption, key management, and infrastructure security

- Production traffic carrying credentials, patient information, or other restricted data MUST use properly configured TLS. Invalid certificates MUST NOT be ignored by clients.
- Sensitive data at rest MUST be protected using encryption mechanisms appropriate to the hosting environment, storage type, threat model, and applicable requirements.
- Encryption keys, signing keys, database credentials, and service secrets MUST be stored separately from encrypted data and source code, with restricted access, rotation, and revocation procedures.
- Key access and rotation MUST be attributable and auditable. Key loss, compromise, or rotation failure MUST have a documented response procedure.
- Production services MUST run with least-privilege operating-system, container, cloud, and network permissions.
- Administrative interfaces, database ports, message brokers, caches, and internal service ports MUST NOT be exposed publicly unless explicitly required, reviewed, and protected.
- Container images MUST use trusted sources, pinned or controlled versions, minimal runtime contents, non-root execution where practical, and vulnerability scanning.
- Production debug modes, development consoles, sample credentials, test endpoints, and permissive cross-origin settings MUST be disabled.
- Infrastructure and deployment configuration MUST be version-controlled without embedding secrets. Changes MUST be reviewed and traceable.

## 39. Backup, disaster recovery, and clinical downtime

- Citramac MUST have documented backup and recovery objectives approved by system ownership and relevant operational/clinical stakeholders.
- Recovery Point Objective (RPO) and Recovery Time Objective (RTO) MUST be defined for each critical service or data domain; values MUST be based on operational and clinical requirements rather than assumed by developers.
- Backups MUST be encrypted, access-controlled, monitored, and protected against unauthorized alteration or deletion.
- Backup success MUST be monitored. A successful backup job MUST NOT be treated as proof of recoverability until restoration tests have been performed.
- Restoration tests MUST be performed periodically and after material changes to backup architecture. Results, duration, integrity checks, and corrective actions MUST be recorded.
- Disaster recovery procedures MUST cover application services, databases, object/file storage, encryption keys, identity services, integrations, and required infrastructure dependencies.
- Clinical downtime procedures MUST define how authorized staff continue essential work, how downtime records are protected, and how information is reconciled into Citramac after restoration.
- Recovery and reconciliation MUST prevent duplicate patients, encounters, orders, administrations, claims, and other consequential events.
- Disaster recovery exercises MUST include technical and operational roles; clinical workflow impact SHOULD be included for critical services.

## 40. Observability, audit separation, and incident handling

- Application logs, security logs, audit records, and clinical records MUST have distinct purposes and access controls. Ordinary application logs MUST NOT be used as a substitute for the clinical audit trail.
- Logs and telemetry MUST be privacy-conscious, access-controlled, time-synchronized, and retained according to approved policy.
- Services SHOULD emit structured operational telemetry for availability, latency, error rates, queue depth, job failures, database health, and integration status without exposing patient content.
- Alerts MUST have an owner, severity, response expectation, and runbook for material production risks.
- Incident procedures MUST cover detection, triage, containment, evidence preservation, impact assessment, recovery, communication, regulatory assessment, and post-incident corrective actions.
- Suspected patient-data exposure, cross-tenant access, unauthorized clinical modification, credential compromise, or medication safety incidents MUST be escalated immediately through the approved incident route.
- Incident reports and test evidence MUST avoid unnecessary patient-identifiable information. Evidence access MUST be restricted and traceable.
- Post-incident reviews SHOULD identify root causes and system improvements without relying solely on individual blame.

## 41. Search, caching, queues, and asynchronous processing

- Search indexes, caches, queues, temporary storage, and analytics systems MUST preserve the same tenant, facility, patient, and role-based boundaries as the authoritative source.
- Search results MUST be authorization-filtered at query time or through a demonstrably safe indexing design; stale index permissions MUST NOT grant access after a user's permissions are revoked.
- Cache keys MUST include all relevant security and data-version dimensions. Sensitive patient data MUST NOT be cached in shared contexts without an approved isolation and expiry design.
- Queue messages MUST contain only the minimum data required. Where possible, messages SHOULD carry stable identifiers and retrieve current authorized data at execution time rather than embedding large clinical payloads.
- Workers MUST validate message origin, schema, tenant context, and permitted action. Retries MUST be bounded and safe against duplicate side effects.
- Failed, delayed, dead-lettered, and replayed jobs MUST be observable and recoverable through controlled procedures.
- Permission revocation, patient reassignment, tenant suspension, and record status changes MUST be considered when delayed jobs execute.

## 42. Accessibility, clinical usability, and human factors

- Clinical workflows MUST be designed to reduce ambiguity, prevent avoidable errors, and make patient and encounter context visible.
- High-risk actions such as prescribing, cosigning, medication administration, deleting, merging, or finalizing records MUST provide clear context and confirmation appropriate to the risk.
- The interface MUST distinguish warnings, errors, informational messages, and completed actions without relying on colour alone.
- Users MUST be able to identify whether information is saved, pending, failed, stale, or finalized. Autosave MUST communicate its status and handle network interruptions safely.
- Forms MUST preserve entered information safely when validation fails or a recoverable network error occurs, without exposing it to another patient or user session.
- Keyboard accessibility, semantic structure, readable contrast, focus management, and assistive-technology support SHOULD target WCAG 2.2 AA where applicable.
- User-interface wording, clinical terminology, units, date/time formats, and localization MUST be consistent and reviewed for the intended clinical users and operating context.
- Usability testing for high-risk clinical workflows SHOULD include representative end users and document identified hazards and mitigations.

## 43. Time, dates, units, and localization

- System timestamps MUST be stored and exchanged using an unambiguous standard, normally UTC, and rendered using the user's or facility's configured timezone where appropriate.
- The system MUST distinguish event time, record creation time, update time, and effective clinical time where these differ.
- Date-only clinical values MUST NOT be shifted by timezone conversion.
- Date/time parsing MUST be explicit; ambiguous locale-dependent strings MUST NOT be accepted for critical clinical events without validation.
- Units of measure MUST be explicit and consistently represented. Conversions MUST use approved, tested logic and preserve the source value and unit where clinically or legally necessary.
- Numeric precision, rounding, decimal separators, and display formatting MUST be appropriate to the data domain. Display rounding MUST NOT silently alter stored clinical values.
- Terminology, language, and localization changes MUST NOT alter the meaning of clinical codes, medication instructions, or legal records.

## 44. Concurrency, autosave, and transaction safety

- Concurrent edits to clinical records MUST be detected and handled using an approved strategy such as version checks, optimistic locking, or controlled record locking.
- The system MUST NOT silently overwrite another user's more recent clinical changes.
- Autosave MUST indicate whether data is saved, pending, failed, or conflicted. It MUST NOT report success before the server confirms persistence.
- Critical actions MUST be protected against duplicate submissions, replay, race conditions, and out-of-order responses.
- State transitions MUST be atomic where required and revalidated against current persisted state at commit time.
- Retry behaviour MUST distinguish safe reads from non-idempotent writes. A client timeout MUST NOT be interpreted as proof that a write failed; the client SHOULD reconcile the server state before allowing a potentially duplicate action.
- Conflict resolution MUST preserve clinical provenance and require user intervention where automatic merging could change clinical meaning.

## 45. Data migration, import, export, and interoperability operations

- Every migration MUST state its purpose, affected records, expected duration, compatibility assumptions, validation plan, and recovery approach.
- Data migrations MUST be tested against representative synthetic or de-identified data volumes and edge cases.
- High-risk migrations MUST include pre-migration backups or equivalent recovery controls, row counts/reconciliation, integrity checks, and post-migration verification.
- Bulk imports MUST validate tenant ownership, patient matching, identifiers, coding systems, date/time values, and duplicate handling before committing.
- Exports MUST be permission-checked, purpose-limited, auditable where required, and protected while generated, stored, transmitted, and downloaded.
- Migration scripts MUST be idempotent where practical and MUST NOT silently discard records that fail validation.
- Reconciliation reports MUST identify accepted, rejected, transformed, and unresolved records without unnecessarily exposing patient details.

## 46. Security vulnerability management and remediation

- Citramac MUST maintain a process for receiving, triaging, assigning, tracking, and verifying security vulnerabilities in application code, dependencies, infrastructure, and integrations.
- Findings MUST be assessed using exploitability, exposure, data sensitivity, clinical impact, and operational context; a scanner score alone MUST NOT determine priority.
- Critical findings MUST be contained and remediated before release or continued exposure, unless an authorized incident/risk process explicitly directs otherwise.
- High findings MUST have an accountable owner, remediation target, and documented risk decision before release.
- False positives and accepted risks MUST include evidence and reviewer approval; they MUST NOT simply be closed to clear a dashboard.
- Fixes MUST include regression tests or other verification demonstrating that the weakness is addressed.
- External penetration tests and security assessments SHOULD be performed at risk-appropriate intervals and after material architecture or exposure changes.
- Vulnerability disclosure and security contact procedures SHOULD be documented for maintainers and approved external parties.

## 47. Developer and AI-agent execution rules

- Before using an AI coding agent or automation to modify Citramac, the developer MUST provide the relevant issue, this standard, and the applicable module guidance.
- Agents MUST inspect the existing implementation before proposing or making changes and MUST state assumptions, affected files, and potential risks.
- Agents MUST NOT make broad rewrites, remove tests, weaken validation, bypass authorization, change clinical rules, alter production data, or deploy to production without explicit approved instructions and review.
- Agents MUST NOT be given production credentials, unrestricted database access, or unnecessary patient data.
- Generated changes MUST be reviewed by a responsible developer; security-sensitive, data-migration, and clinical changes require the relevant specialist review.
- An agent's claim that tests passed MUST be supported by actual command output or CI evidence. Tests not run MUST be reported as not run.
- Developers MUST inspect the complete diff, including generated files, lockfiles, migrations, configuration, and deleted files, before committing.
- Automated agents MUST operate with least privilege and within approved repository and environment boundaries.

## 48. Standard governance, adoption, and review

- Engineering leadership MUST maintain the authoritative version of this standard in the Citramac repository.
- The standard MUST be reviewed by engineering and designated clinical, security, privacy, and operations representatives when changes affect their responsibilities.
- Each requirement SHOULD be mapped to implementation evidence, such as code controls, tests, CI checks, operational procedures, or approved policies.
- Module owners MUST identify applicable requirements and any additional module-specific controls.
- New contributors MUST be directed to this standard during onboarding.
- Compliance reviews SHOULD sample issues, pull requests, test evidence, access-control tests, release records, and operational controls.
- Non-compliance MUST be recorded with an owner, risk assessment, corrective action, and target date.
- Exceptions MUST follow Section 24; a project deadline or convenience alone is not sufficient justification to waive a security, privacy, or clinical safety control.
- This standard MUST be version-controlled. Changes MUST include a summary, rationale, reviewers, approval date, and effective date.

### 48.1 Standard change history

| Version | Status | Summary |
|---|---|---|
| 1.0 | Superseded | Initial general software engineering baseline. |
| 1.1 | Superseded | Adapted the baseline for Citramac and added healthcare, multi-tenant, FHIR, medication, audit, and issue workflow requirements. |
| 1.2 | Draft for review | Expanded data governance, infrastructure security, disaster recovery, observability, asynchronous processing, clinical usability, concurrency, vulnerability management, AI-agent controls, and governance. |

### 48.2 Approval record

| Approval role | Name | Decision | Date |
|---|---|---|---|
| Engineering / Technical Lead | To be assigned | Pending | Pending |
| Clinical Governance Representative | To be assigned | Pending | Pending |
| Security / Privacy Representative | To be assigned | Pending | Pending |
| Operations / DevOps Owner | To be assigned | Pending | Pending |

This document remains a draft until the designated owners review and approve it. Approval of this internal standard does not by itself establish legal, regulatory, or certification compliance.

------------------------------------------------------------------------

## Appendix A --- Citramac repository and project setup checklist

-   [ ] Repository created with protected main/release branches.
-   [ ] README and development setup documented.
-   [ ] `.gitignore` configured.
-   [ ] No secrets committed; secret scanning enabled.
-   [ ] Formatting and linting configured.
-   [ ] Type checking or static analysis configured where supported.
-   [ ] Unit and integration test commands documented.
-   [ ] CI pipeline runs on pull requests.
-   [ ] Dependency scanning enabled.
-   [ ] Environment separation established.
-   [ ] Secrets managed outside source control.
-   [ ] Logging and monitoring approach documented.
-   [ ] Backup and recovery requirements documented.
-   [ ] Pull request template configured.
-   [ ] Issue templates configured.
-   [ ] Security and privacy risks reviewed.

## Appendix B --- Citramac pull request template

``` markdown
## Summary
What changed and why?

## Related issue
Issue / ticket:

## Scope
- [ ] Frontend
- [ ] Backend
- [ ] API / integration
- [ ] Database / migration
- [ ] Infrastructure / configuration
- [ ] Documentation

## Security and privacy
- [ ] Authentication and authorization reviewed
- [ ] Input validation reviewed
- [ ] Data access and tenant boundaries reviewed
- [ ] No secrets or sensitive data exposed
- [ ] Relevant security tests completed

## Quality and testing
- [ ] Formatting and linting pass
- [ ] Type checks pass, where applicable
- [ ] Unit tests pass
- [ ] Integration/API tests pass, where applicable
- [ ] Regression tests pass
- [ ] Manual verification completed

## Data and deployment
- [ ] Migration reviewed
- [ ] Backward compatibility considered
- [ ] Rollback/recovery considered
- [ ] Documentation updated

## Risks and follow-up
Known limitations, risks, or follow-up tasks:

## Review
Developer:
Reviewer:
Additional specialist approval, if required:
```

## Appendix C --- Citramac standard ownership

  -----------------------------------------------------------------------
  Role                                Responsibility
  ----------------------------------- -----------------------------------
  Engineering leadership              Owns this standard and approves
                                      exceptions

  Project / technical lead            Applies the standard within the
                                      project

  Developer                           Implements and tests changes in
                                      accordance with the standard

  Reviewer                            Independently reviews correctness,
                                      quality, and risk

  QA / test engineer                  Verifies requirements, workflows,
                                      and regression behaviour

  Security specialist                 Reviews security-sensitive design
                                      and findings

  Domain specialist                   Reviews regulated or
                                      safety-critical business rules

  Operations / DevOps                 Maintains controlled deployment,
                                      monitoring, and recovery
  -----------------------------------------------------------------------

**End of Citramac standard**
