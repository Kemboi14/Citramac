"""
Which staff a team-owned task belongs to.

A CareTask with no assignee is owned by a team, written as text in
`CareTask.owner`: either a role's name (older triage Section N tasks) or a
team name the code uses, such as psychiatric_review.OWNER ("Psychiatry") or
the legal-status owners below.
Matching that text against role names alone broke when an Org Admin renamed a
role, and never matched "Psychiatry" at all (the role is "Psychiatrist"), so
unassigned psychiatric reviews reached no one's team list.

A role answers to its own name, its standard name and any legacy role merged
into it (apps.accounts.access.role_names); a team name below answers to the
standard roles listed with it, recognised by key, never by name.
"""

from django.db.models import Q

from apps.accounts.access import role_names, roles_named
from apps.tenancy.context import platform_admin_context

# Team names written as CareTask.owner by code that raises a task with no assignee.
PSYCHIATRY = "Psychiatry"
# A legal-status task whose client has no consultant or named doctor
# (legal_status.responsible_psychiatrist): the psychiatrists take it.
RESPONSIBLE_CLINICIAN = "Responsible clinician"
# Discharge planning before a voluntary client leaves on notice: the discharge
# summary (documents.medical) and the discharge medication list
# (clinical.medication.prescribe) are both prescriber work, held by Psychiatrist
# and Doctor (catalogue.PRESCRIBERS) and by Clinical Officer, which starts with
# Doctor's permissions (accounts 0022).
CARE_TEAM = "Care team"

# Team names used as CareTask.owner → the standard role keys that make up the team.
TEAM_ROLE_KEYS = {
    PSYCHIATRY.lower(): ("psychiatrist",),
    RESPONSIBLE_CLINICIAN.lower(): ("psychiatrist",),
    CARE_TEAM.lower(): ("psychiatrist", "doctor", "clinical_officer"),
}


def teams_of(roles):
    """Lower-cased team names these roles belong to (role names included)."""
    roles = list(roles)
    keys = {role.system_key for role in roles if role.system_key}
    names = role_names(roles)
    names.update(team for team, members in TEAM_ROLE_KEYS.items() if keys & set(members))
    return names


def user_teams(user):
    """The teams of every active role the user holds (any branch: the task list
    itself is already narrowed to the branches the request may see)."""
    with platform_admin_context():
        return teams_of(user.roles.filter(is_active=True))


def owner_q(teams):
    """A CareTask filter for tasks owned by any of these teams (case-insensitive)."""
    query = Q(pk__in=[])
    for team in teams:
        query |= Q(owner__iexact=team)
    return query


def team_roles(organization_id, team):
    """The organisation's active roles that make up a team."""
    from apps.accounts.models import Role

    roles = roles_named(organization_id, [team])
    keys = TEAM_ROLE_KEYS.get((team or "").strip().lower(), ())
    if keys:
        with platform_admin_context():
            roles += list(
                Role.objects.filter(
                    organization_id=organization_id, is_active=True, system_key__in=keys
                )
            )
    return roles
