"""One-off: episodes closed before 2026-11-23 left their open work open — tasks
still initiated or in progress, a triage never signed — so a client who had
left still showed as "In triage" with open tasks. This ends that work as closing
an episode now does (episode_close.py): open tasks cancelled with the reason,
an unsigned triage ended unsigned. Signed records are not touched. Safe to
re-run: only open rows are changed.

    python manage.py end_open_work_of_closed_episodes --dry-run
    python manage.py end_open_work_of_closed_episodes
"""

from django.core.management.base import BaseCommand

from apps.care_pathway import episode_close
from apps.care_pathway.models import EpisodeOfCare, EpisodeOutcome
from apps.tenancy.context import platform_admin_context


class Command(BaseCommand):
    help = "End the open tasks and unsigned triages of episodes that have already closed."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List, change nothing.")

    def handle(self, *args, dry_run=False, **options):
        with platform_admin_context():
            closed = EpisodeOfCare.objects.exclude(status__in=EpisodeOfCare.OPEN_STATUSES)
            todo = []
            for episode in closed.order_by("period_start"):
                work = episode_close.open_work(episode)
                if work["open_tasks"] or work["unsigned_triages"]:
                    todo.append((episode, work))
            self.stdout.write(f"{len(todo)} closed episode(s) with open work.")
            for episode, work in todo:
                line = (
                    f"  {episode.pk} (client {episode.patient_id}): "
                    f"{work['open_tasks']} open task(s), "
                    f"{work['unsigned_triages']} unsigned triage(s)"
                )
                if dry_run:
                    self.stdout.write(f"would end: {line}")
                    continue
                outcome = EpisodeOutcome.objects.filter(episode=episode).first()
                reason = (
                    episode_close.reason_for(outcome)
                    if outcome
                    else f"Episode ended ({episode.get_status_display()})"
                )
                episode_close.end_open_work(episode, None, reason)
                self.stdout.write(f"ended: {line}")
