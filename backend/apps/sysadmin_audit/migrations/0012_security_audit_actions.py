from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sysadmin_audit", "0011_practitioner_profile")]

    operations = [
        migrations.AlterField(
            model_name="auditlogentry",
            name="action",
            field=models.CharField(
                choices=[
                    ("CREATE", "Create"),
                    ("UPDATE", "Update"),
                    ("DELETE", "Delete"),
                    ("VIEW", "View"),
                    ("ERASURE", "Right-to-Erasure Executed"),
                    ("LOGIN", "Login"),
                    ("LOGIN_FAILED", "Login Failed"),
                    ("LOGOUT", "Logout"),
                    ("DISCOVERY_FAILED", "Tenant Discovery Failed"),
                    ("ARCHIVE", "Record Archived"),
                    ("RESTORE", "Record Restored from Archive"),
                    ("LEGAL_HOLD", "Legal Hold Changed"),
                    ("SUPPORT_ACCESS", "Platform Support Access (tenant-approved)"),
                    ("EXPORT", "Patient Record Exported (data subject request)"),
                    ("HIE_DISCLOSURE", "Disclosed to the national Shared Health Record"),
                    ("IDENTITY_MERGE", "Temporary record merged into an identified client"),
                    ("IDENTITY_UNMERGE", "Identity merge reversed"),
                    ("REPORT_SENT", "Aggregate report sent by email"),
                    ("CREDENTIAL_SUBMIT", "Professional profile submitted"),
                    ("CREDENTIAL_VERIFY", "Professional profile verified"),
                    ("CREDENTIAL_RETURN", "Professional profile returned for changes"),
                    ("ACCOUNT_LOCKED", "Account Locked"),
                    ("MFA_FAILED", "MFA Failed"),
                    ("ACCESS_DENIED", "Access Denied"),
                ],
                max_length=20,
            ),
        )
    ]
