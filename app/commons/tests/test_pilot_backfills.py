"""Exercise the three ownership/appearance backfills with existing rows."""

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase


class PilotBackfillTests(TestCase):
    def test_existing_leaf_follow_and_placement_keep_their_meaning(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        old = [node for node in latest if node[0] not in ('commons', 'writing', 'fundamentals')]
        old += [('commons', '0007_commonsitem_place'), ('writing', '0040_seed_is_shuttle_proto'),
                ('fundamentals', '0004_alter_milldraftsuggestion_source_system')]
        try:
            executor.migrate(old)
            apps = executor.loader.project_state(old).apps
            app_label, model = settings.AUTH_USER_MODEL.split('.')
            User = apps.get_model(app_label, model)
            author = User.objects.create(username='backfill-author')
            reader = User.objects.create(username='backfill-reader')
            leaf = apps.get_model('commons', 'Leaf').objects.create(author_id=author.pk)
            follow = apps.get_model('fundamentals', 'Follow').objects.create(
                follower_id=reader.pk, following_id=author.pk,
            )
            ct = apps.get_model('contenttypes', 'ContentType').objects.get(app_label=app_label, model=model.lower())
            placement = apps.get_model('writing', 'LeafPlacement').objects.create(
                leaf_id=leaf.pk, placed_by_id=author.pk, target_content_type_id=ct.pk, target_object_id=author.pk,
            )
            # Process deferred FK checks before altering populated tables.
            with connection.cursor() as cursor:
                cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
            MigrationExecutor(connection).migrate(latest)
            from commons.models import Leaf
            from fundamentals.models import Follow
            from writing.models import LeafPlacement
            self.assertEqual(Leaf.objects.get(pk=leaf.pk).sponsor_object_id, author.pk)
            self.assertEqual(Follow.objects.get(pk=follow.pk).followed_object_id, author.pk)
            migrated = LeafPlacement.objects.get(pk=placement.pk)
            self.assertEqual(migrated.appeared_at, migrated.created_at)
        finally:
            MigrationExecutor(connection).migrate(latest)
