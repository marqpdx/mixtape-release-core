"""Move member-sponsored KeeperFindings from the UserProfile anchor to the User anchor.

A member sponsors as `User` (CustomUser), not `UserProfile` (CTO, 2026-11-27;
ADR-0065 chain rule). Production held exactly one such row on 2026-11-27.
Reversible: the reverse moves the same rows back to the profile anchor.
Rows whose profile or user cannot be resolved are left unchanged.
"""
from django.db import migrations


def _anchor_ids(apps):
    ContentType = apps.get_model("contenttypes", "ContentType")
    profile_ct = ContentType.objects.filter(app_label="profiles", model="userprofile").first()
    user_ct = ContentType.objects.filter(app_label="users", model="customuser").first()
    return profile_ct, user_ct


def to_user_anchor(apps, schema_editor):
    profile_ct, user_ct = _anchor_ids(apps)
    if not profile_ct or not user_ct:
        return  # content types not created yet (fresh database): no rows can exist
    KeeperFinding = apps.get_model("clio", "KeeperFinding")
    UserProfile = apps.get_model("profiles", "UserProfile")
    for finding in KeeperFinding.objects.filter(sponsor_content_type_id=profile_ct.id):
        profile = UserProfile.objects.filter(pk=finding.sponsor_object_id).first()
        if profile is None:
            continue
        finding.sponsor_content_type_id = user_ct.id
        finding.sponsor_object_id = profile.user_id
        finding.save(update_fields=["sponsor_content_type", "sponsor_object_id"])


def to_profile_anchor(apps, schema_editor):
    profile_ct, user_ct = _anchor_ids(apps)
    if not profile_ct or not user_ct:
        return
    KeeperFinding = apps.get_model("clio", "KeeperFinding")
    UserProfile = apps.get_model("profiles", "UserProfile")
    for finding in KeeperFinding.objects.filter(sponsor_content_type_id=user_ct.id):
        profile = UserProfile.objects.filter(user_id=finding.sponsor_object_id).first()
        if profile is None:
            continue
        finding.sponsor_content_type_id = profile_ct.id
        finding.sponsor_object_id = profile.pk
        finding.save(update_fields=["sponsor_content_type", "sponsor_object_id"])


class Migration(migrations.Migration):

    dependencies = [
        ("clio", "0006_keeperfinding_sponsor_content_type_and_more"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("profiles", "0011_nested_profile_fields"),
        ("users", "0005_customuser_email_verified"),
    ]

    operations = [
        migrations.RunPython(to_user_anchor, to_profile_anchor),
    ]
