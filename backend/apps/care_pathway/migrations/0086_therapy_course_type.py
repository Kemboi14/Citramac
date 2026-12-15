from django.db import migrations

from apps.tenancy.context import platform_admin_context

VALUESET = "therapy-modality"
OLD = ["CBT", "MI", "TF_CBT", "SUPPORTIVE", "GROUP", "OTHER"]


def forwards(apps, schema_editor):
    """A course of therapy is individual or family, set by where it is
    delivered: the chosen "therapy approach" goes, and the courses and session
    rows that carried one take their course type instead."""
    TherapyEpisode = apps.get_model("care_pathway", "TherapyEpisode")
    PsychotherapySession = apps.get_model("mhp_program", "PsychotherapySession")
    LocalValueSet = apps.get_model("care_pathway", "LocalValueSet")
    PsychotherapyNote = apps.get_model("care_pathway", "PsychotherapyNote")
    with platform_admin_context():
        TherapyEpisode.objects.filter(modality__in=OLD).update(modality="INDIVIDUAL")
        _split_family_sessions(TherapyEpisode, PsychotherapySession, PsychotherapyNote)
        _forwards(TherapyEpisode, PsychotherapySession, LocalValueSet)


def _split_family_sessions(TherapyEpisode, PsychotherapySession, PsychotherapyNote):
    """Sessions written in a course of the other kind (family sessions in an
    individual course, or the reverse) move to a course of their own kind (same
    client, care episode and agreements), so each course counts only its own."""
    for ep in list(TherapyEpisode.objects.filter(modality__in=("INDIVIDUAL", "FAMILY"))):
        other = "FAMILY" if ep.modality == "INDIVIDUAL" else "INDIVIDUAL"
        family = PsychotherapySession.objects.filter(
            extra__therapy_episode=str(ep.pk), session_type=other
        )
        if not family.exists():
            continue
        course = TherapyEpisode.objects.filter(
            patient_id=ep.patient_id, modality=other, ended_at=ep.ended_at
        ).order_by("created_at").first() or TherapyEpisode.objects.create(
            organization_id=ep.organization_id,
            episode_id=ep.episode_id,
            patient_id=ep.patient_id,
            branch_id=ep.branch_id,
            modality=other,
            confidentiality_agreed_at=ep.confidentiality_agreed_at,
            consent_to_record=ep.consent_to_record,
            under_supervision=ep.under_supervision,
            started_by_id=ep.started_by_id,
            ended_at=ep.ended_at,
        )
        for session in family:
            session.extra = {**(session.extra or {}), "therapy_episode": str(course.pk)}
            session.save(update_fields=["extra"])
        PsychotherapyNote.objects.filter(therapy_episode=ep, session__session_type=other).update(
            therapy_episode=course
        )


def _forwards(TherapyEpisode, PsychotherapySession, LocalValueSet):
    for code in ("INDIVIDUAL", "FAMILY"):
        ids = [
            str(pk)
            for pk in TherapyEpisode.objects.filter(modality=code).values_list("pk", flat=True)
        ]
        PsychotherapySession.objects.filter(extra__therapy_episode__in=ids).update(modality=code)
    LocalValueSet.objects.filter(id=VALUESET).delete()


class Migration(migrations.Migration):
    """Psychotherapy: no therapy-approach choice; the course type stands (2026-12-14)."""

    dependencies = [
        ("care_pathway", "0085_medication_dose_unit"),
        ("mhp_program", "0012_branch_isolation"),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
