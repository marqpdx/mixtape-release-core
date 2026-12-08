from __future__ import annotations

import logging
from uuid import UUID

from stackroom_client import get_or_create_group_library
from threadworks.models import Discussion

from .base import BaseStackroomAdapter

logger = logging.getLogger(__name__)


class ThreadworksDiscussionAdapter(BaseStackroomAdapter):
    adapter_name = "threadworks_discussion"

    def supports(self, obj) -> bool:
        return isinstance(obj, Discussion)

    @staticmethod
    def _is_group_sponsored(discussion: Discussion) -> bool:
        ct = discussion.forum.sponsor_content_type
        return bool(ct and ct.app_label == "groups" and ct.model == "group")

    @staticmethod
    def _audience_is_whole_group(discussion: Discussion) -> bool:
        # The Group's library is readable by every Group member, so a Forum may feed it only when
        # its own audience is the whole Group. Read through the Forum, never copied onto the
        # Discussion: a Forum limited to specific members, or a contained Circle, stays out.
        forum = discussion.forum
        return forum.audience_type == "all_members" and not forum.is_contained_circle

    def should_reingest(self, sync_state, discussion: Discussion, *, force: bool = False) -> bool:
        # Only a Group's Forums feed the Group's library. A Forum with another sponsor (a Cohort's
        # private Forum, a Course) is skipped on purpose: its privacy rule is not written, and
        # resolving it to a Group library would put private posts where every Group member can
        # read them (zz/spike-group-knowledge-corpus.md). Even force does not override this.
        if not self._is_group_sponsored(discussion):
            logger.debug("Stackroom ingest skipped — Forum is not Group-sponsored: discussion %s", discussion.pk)
            return False
        if not self._audience_is_whole_group(discussion):
            logger.debug("Stackroom ingest skipped — Forum audience is narrower than the Group: discussion %s",
                         discussion.pk)
            return False
        return super().should_reingest(sync_state, discussion, force=force)

    def build_text(self, discussion: Discussion) -> str:
        parts: list[str] = [discussion.title]

        if discussion.description:
            parts.append(discussion.description)

        parts.append("---")

        for post in discussion.posts.filter(is_deleted=False).order_by("created_at"):
            username = post.author.username if post.author else "unknown"
            date_str = post.created_at.date().isoformat()
            parts.append(f"{username} ({date_str}):\n{post.content}")

        return "\n\n".join(parts)

    def get_library_id(self, discussion: Discussion) -> UUID:
        forum = discussion.forum
        sponsor_model = forum.sponsor_content_type.model_class()
        group = sponsor_model.objects.get(pk=forum.sponsor_object_id)
        return get_or_create_group_library(group)

    def get_source_path(self, discussion: Discussion) -> str:
        return f"threadworks/{discussion.forum_id}/{discussion.pk}.txt"
