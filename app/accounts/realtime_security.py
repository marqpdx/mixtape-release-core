"""Scoped service-token state check used by Livewire action/delivery guards."""
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response
from livewire.auth import ServiceJWTAuthentication
from livewire.permissions import HasChatWriteScope


@api_view(["GET"])
@authentication_classes([ServiceJWTAuthentication])
@permission_classes([HasChatWriteScope])
def livewire_session(request):
    response = Response({"active": True})
    response["Cache-Control"] = "no-store"
    return response


@api_view(["POST"])
@authentication_classes([ServiceJWTAuthentication])
@permission_classes([HasChatWriteScope])
def livewire_room(request):
    """Authorize realtime room membership without returning room contents."""
    room = request.data.get("room", "")
    allowed = False
    if isinstance(room, str) and len(room) <= 256:
        if room.startswith("conv:"):
            from chat.models import ConversationParticipant
            allowed = ConversationParticipant.objects.filter(
                conversation__slug=room[5:], user=request.user,
            ).exists()
        elif room.startswith("threadworks:"):
            from threadworks.models import Forum, Discussion
            from groups.models import Group
            parts = room.split(":", 2)
            if len(parts) == 3:
                kind, slug = parts[1:]
                if kind == "forum":
                    forums = list(Forum.objects.filter(slug=slug, is_archived=False)[:2])
                elif kind == "discussion":
                    discussions = list(Discussion.objects.filter(slug=slug, is_deleted=False).select_related("forum")[:2])
                    forums = [discussions[0].forum] if len(discussions) == 1 else []
                else:
                    forums = []
                # Existing realtime room names have no sponsor key: ambiguity fails closed.
                if len(forums) == 1:
                    forum = forums[0]
                    sponsor = forum.sponsor
                    if forum.visibility in ("public", "members"):
                        allowed = True
                    elif isinstance(sponsor, Group):
                        allowed = sponsor.is_member(request.user)
                    else:
                        allowed = bool(sponsor and sponsor.pk == request.user.pk)
                    if forum.audience_type == "subset":
                        allowed = allowed and forum.audience_members.filter(pk=request.user.pk).exists()
        elif room == f"user:{request.user.username}":
            allowed = True
    response = Response({"allowed": allowed}, status=200 if allowed else 403)
    response["Cache-Control"] = "no-store"
    return response
