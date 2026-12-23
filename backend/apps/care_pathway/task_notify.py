"""
Section N tasks reach the person or team they were given to, in the topbar
bell (apps.notifications). A person is told directly; a team is each member
who holds that clinical role and can see the client's branch, so a branch they
cannot open never shows them the client's name. Whoever registered the tasks is
not told about their own action.

In-app only: no email or SMS, because the notice names the client
(apps.notifications.dispatch content rule).
"""

from apps.accounts.access import users_with_permission, visible_branch_ids
from apps.notifications.dispatch import notify
from apps.notifications.models import Notification
from apps.tenancy.context import platform_admin_context

from .triage_care_plan import task_link

CODENAME = "clinical.care.record"


def _branch_ids(obj):
    """The branches a triage encounter or task reaches, by the same paths that
    scope it in a request (apps.tenancy.branch_scope)."""
    paths = type(obj).branch_scope_path or ()
    if not paths:
        return set()
    with platform_admin_context():
        rows = type(obj).all_objects.filter(pk=obj.pk).values_list(*paths)
    return {str(value) for row in rows for value in row if value}


def _may_see(user, branch_ids, patient_id):
    """Whether the user's branches show this record, as the attention list would:
    a record that reaches a branch is seen there; one that reaches none is seen
    wherever its client is."""
    visible = visible_branch_ids(user)
    if visible is None:
        return True
    if branch_ids:
        return bool(branch_ids & visible)
    from apps.client_registry.models import Patient
    from apps.tenancy.branch_scope import patient_scope_q

    with platform_admin_context():
        return Patient.all_objects.filter(pk=patient_id).filter(patient_scope_q(visible)).exists()


def recipients(obj, *, assignee_id=None, team=""):
    """Who to tell: the named assignee, or each member of the team who can see
    the record's branch. `obj` is a triage encounter or a CareTask."""
    staff = users_with_permission([CODENAME], obj.organization_id)
    if assignee_id:
        return list(staff.filter(pk=assignee_id))
    if not team:
        return []
    from .task_teams import team_roles

    roles = team_roles(obj.organization_id, team)
    if not roles:
        return []
    branch_ids = _branch_ids(obj)
    return [
        user
        for user in staff.filter(roles__in=roles).distinct()
        if _may_see(user, branch_ids, obj.patient_id)
    ]


def tasks_assigned(te, tasks, by, *, assignee_id=None, team=""):
    """Tell the owner of newly registered triage tasks. Returns how many were told."""
    if not tasks:
        return 0
    people = [u for u in recipients(te, assignee_id=assignee_id, team=team) if u.pk != by.pk]
    if not people:
        return 0
    from .services import user_display

    # The actions stay out of the preview (they can reveal substance-use or
    # risk care); the task's own screen shows them.
    to = "you" if assignee_id else f"the {team} team"
    title = "Triage task assigned" if len(tasks) == 1 else f"{len(tasks)} triage tasks assigned"
    return notify(
        people,
        category=Notification.CATEGORY_CARE_TASK,
        title=title,
        body=f"Assigned to {to} by {user_display(by)}.",
        subject_label=te.patient.get_full_name(),
        module="Triage",
        dedupe_key=f"care-task:{tasks[0].pk}",
        organization_id=te.organization_id,
        link=task_link(tasks[0]),
    )


def intake_task_assigned(task, by):
    """Tell the named owner of an intake follow-up without exposing its detail."""
    return quiet_task_assigned(task, by, title="Intake task assigned", module="Intake")


def quiet_task_assigned(task, by, *, title, module):
    """Tell a task's named owner it is theirs: the client and module, never the
    action or any clinical detail (guide.md 2026-12-01)."""
    people = [user for user in recipients(task, assignee_id=task.assignee_id) if user.pk != by.pk]
    if not people:
        return 0
    from .services import user_display

    return notify(
        people,
        category=Notification.CATEGORY_CARE_TASK,
        title=title,
        body=f"Assigned to you by {user_display(by)}.",
        subject_label=task.patient.get_full_name(),
        module=module,
        dedupe_key=f"care-task:{task.pk}",
        organization_id=task.organization_id,
        link=task_link(task),
    )


def team_task_raised(task, by, *, module):
    """Tell the team that owns a task raised with no assignee (CareTask.owner,
    task_teams.TEAM_ROLE_KEYS): each member who may see the task's branch, as
    in the attention list. The client and module only, never the action
    (guide.md 2026-12-01). `by` may be None (a scheduled sweep)."""
    if task.assignee_id or not task.owner:
        return 0
    people = [user for user in recipients(task, team=task.owner) if by is None or user.pk != by.pk]
    if not people:
        return 0
    from .services import user_display

    body = f"Assigned to the {task.owner} team"
    body += f" by {user_display(by)}." if by is not None else "."
    return notify(
        people,
        category=Notification.CATEGORY_CARE_TASK,
        title="Team task assigned",
        body=body,
        subject_label=task.patient.get_full_name(),
        module=module,
        dedupe_key=f"care-task:{task.pk}",
        organization_id=task.organization_id,
        link=task_link(task),
    )
