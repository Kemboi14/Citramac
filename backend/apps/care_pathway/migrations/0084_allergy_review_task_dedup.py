from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("care_pathway", "0083_allergy_review_action"),
        ("client_registry", "0035_allergy_branch_and_dedup"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="caretask",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    action_code="allergy_review",
                    status__in=["INITIATED", "PENDING"],
                ),
                fields=("organization", "focus_type", "focus_id"),
                name="uniq_open_allergy_review_task",
            ),
        ),
    ]
