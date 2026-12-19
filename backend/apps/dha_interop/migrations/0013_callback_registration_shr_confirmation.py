import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("dha_interop", "0012_sha_callback_attempts"),
        ("tenancy", "0030_branch_moh_facility_metadata"),
    ]

    operations = [
        migrations.AddField(
            model_name="fhirresourcecache",
            name="confirmed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="ShaCallbackRegistration",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("organization_id", models.UUIDField(db_index=True)),
                (
                    "entity_type",
                    models.CharField(
                        choices=[
                            ("claim", "Claim"),
                            ("preauth", "Pre-authorisation"),
                            ("authorization", "Authorisation"),
                        ],
                        max_length=16,
                    ),
                ),
                ("endpoint_id", models.CharField(blank=True, max_length=64)),
                ("operation_id", models.CharField(blank=True, max_length=64)),
                ("base_url_sha256", models.CharField(blank=True, max_length=64)),
                ("environment", models.CharField(blank=True, max_length=12)),
                ("registered_at", models.DateTimeField(blank=True, null=True)),
                ("checked_at", models.DateTimeField(blank=True, null=True)),
                ("healthy", models.BooleanField(blank=True, null=True)),
                ("problems", models.JSONField(blank=True, default=list)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="tenancy.branch",
                    ),
                ),
            ],
            options={
                "ordering": ["branch_id", "entity_type"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("branch", "entity_type"), name="unique_sha_callback_registration"
                    )
                ],
            },
        ),
    ]
