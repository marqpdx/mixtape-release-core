# threadworks/stackroom_signals.py
#
# Post saves on Discussion and Post both enqueue Discussion re-ingest.
# Per stackroom-threadworks-ingest-design.md §6.

from django.db.models.signals import post_save
from django.dispatch import receiver

from threadworks.models import Discussion, Post


@receiver(post_save, sender=Discussion)
def discussion_post_save(sender, instance, **kwargs):
    from inkwell.stackroom_enqueue import enqueue_stackroom_deactivate, enqueue_stackroom_ingest
    if instance.is_deleted:
        enqueue_stackroom_deactivate(instance, reason="discussion_deleted")
    else:
        enqueue_stackroom_ingest(instance, reason="discussion_save")


# FeedPosts are deliberately not ingested yet: no adapter exists, and each save used to enqueue a task that
# failed three times. Whether they belong in a corpus, and under what Forum rule, is open
# (zz/spike-group-knowledge-corpus.md, audit table). Add the receiver back together with an adapter.


@receiver(post_save, sender=Post)
def post_post_save(sender, instance, **kwargs):
    from inkwell.stackroom_enqueue import enqueue_stackroom_ingest
    if instance.discussion:  # a Post on a FeedPost is not ingested (see the note above)
        enqueue_stackroom_ingest(instance.discussion, reason="post_save")
