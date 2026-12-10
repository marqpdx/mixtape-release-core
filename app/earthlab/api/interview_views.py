# earthlab/api/interview_views.py
#
# The Course interview's one endpoint (build plan unit D1). The turns run on Atrium's existing
# Dialogue endpoints; this only finds or opens the Course's interview Dialogue.
#   Steward:  GET  .../courses/{course}/interview/outline   the folder as a tree (Readiness pane)
#   Steward:  POST .../courses/{course}/interview/phase      {"phase": "interview" | "prep"}
#   Steward:  GET  .../courses/{course}/interview/changes    what the agent changed in its own copy (D2)
#   Steward:  GET  .../courses/{course}/interview   peek (dialogue_id is null until it is opened)
#             POST .../courses/{course}/interview   open it, creating on first use
# puddlejump zz/build-plan-course-interview-in-mixtape-2026-12-09.md.

from rest_framework import status as drf_status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from earthlab import interview_service
from earthlab.api.packet_views import _steward_course


def _summary(course, dialogue):
    from atrium.api.serializers import DialogueListSerializer

    return {
        "enabled": interview_service.interview_enabled(course),
        "dialogue_id": str(dialogue.id) if dialogue else None,
        # "interview" or "prep"; null until the interview has been opened.
        "phase": interview_service.get_phase(course),
        # The whole Dialogue, as Atrium's own create endpoint returns it, so the page can use Atrium's
        # exchange hook with it directly.
        "dialogue": DialogueListSerializer(dialogue).data if dialogue else None,
    }


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def course_interview(request, group_slug, course_slug):
    course = _steward_course(request, group_slug, course_slug)
    if request.method == "POST":
        try:
            dialogue = interview_service.ensure_dialogue(course, request.user)
        except interview_service.InterviewError as exc:
            return Response({"detail": str(exc)}, status=drf_status.HTTP_409_CONFLICT)
        return Response(_summary(course, dialogue), status=drf_status.HTTP_200_OK)
    return Response(_summary(course, interview_service.get_dialogue(course)))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def course_interview_outline(request, group_slug, course_slug):
    """The interview folder as a tree (Course, modules, lessons, what is not placed, what is set aside),
    for the Readiness pane. Read-only."""
    course = _steward_course(request, group_slug, course_slug)
    if not interview_service.interview_enabled(course):
        return Response({"enabled": False})
    try:
        tree = interview_service.outline(course)
    except interview_service.InterviewError as exc:
        return Response({"detail": str(exc)}, status=drf_status.HTTP_409_CONFLICT)
    return Response({"enabled": True, **tree})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def course_interview_phase(request, group_slug, course_slug):
    """Set the interview's phase (the author's button, either way). Returns the same summary as the peek."""
    course = _steward_course(request, group_slug, course_slug)
    if not interview_service.interview_enabled(course):
        return Response({"detail": "The interview is not turned on for this course."}, status=drf_status.HTTP_409_CONFLICT)
    try:
        interview_service.set_phase(course, request.data.get("phase"))
    except interview_service.InterviewError as exc:
        return Response({"detail": str(exc)}, status=drf_status.HTTP_409_CONFLICT)
    return Response(_summary(course, interview_service.get_dialogue(course)))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def course_interview_changes(request, group_slug, course_slug):
    """What the interview agent has changed in its own copy of the folder (build plan D2): staged in all, and
    per reply, each with its diff. Read-only; the author's real folder is not involved."""
    course = _steward_course(request, group_slug, course_slug)
    if not interview_service.interview_enabled(course):
        return Response({"staging": False, "staged": [], "turns": []})
    return Response(interview_service.changes(course))
