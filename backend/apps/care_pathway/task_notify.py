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

from .triage_care_plan import task_link

CODENAME = "clinical.care.record"


def recipients(te, *, assignee_id=None, team=""):
    staff = users_with_permission([CODENAME], te.organization_id)
    if assignee_id:
        return list(staff.filter(pk=assignee_id))
    if not team:
        return []
    branch_id = str(te.episode.branch_id) if te.episode_id and te.episode.branch_id else None
    out = []
    from .task_teams import team_roles

    for user in staff.filter(roles__in=team_roles(te.organization_id, team)).distinct():
        visible = visible_branch_ids(user)
        if visible is None or branch_id is None or branch_id in visible:
            out.append(user)
    return out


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
