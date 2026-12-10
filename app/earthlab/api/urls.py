# earthlab/api/urls.py
from django.urls import path
from . import views, participant_views, steward_views, packet_views, interview_views

# parent: api/earthlab/

urlpatterns = [
    # Participant (the learner's side)
    path('me/enrollments', participant_views.my_enrollments),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/learn', participant_views.cohort_learn),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/modules/<uuid:module_id>/progress',
         participant_views.set_module_progress),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/lessons/<slug:lesson_slug>',
         participant_views.cohort_lesson),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/lessons/<slug:lesson_slug>/progress',
         participant_views.set_lesson_progress),
    # Course Packet (instructor handouts and syllabus): steward opens it; learners read it
    path('<slug:group_slug>/courses/<slug:course_slug>/packet', packet_views.course_packet),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/packet', packet_views.cohort_packet),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/packet/documents/<uuid:piece_id>',
         packet_views.cohort_packet_document),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/packet/files/<uuid:file_id>/download',
         packet_views.cohort_packet_file_download),
    # Course interview (build plan D1): the steward finds or opens the Course's interview Dialogue
    path('<slug:group_slug>/courses/<slug:course_slug>/interview', interview_views.course_interview),
    path('<slug:group_slug>/courses/<slug:course_slug>/interview/outline', interview_views.course_interview_outline),
    path('<slug:group_slug>/courses/<slug:course_slug>/interview/phase', interview_views.course_interview_phase),
    path('<slug:group_slug>/courses/<slug:course_slug>/interview/changes', interview_views.course_interview_changes),
    # Steward: the course as a learner sees it (no enrolment, no progress)
    path('<slug:group_slug>/courses/<slug:course_slug>/preview/learn', participant_views.course_preview_learn),
    # Steward: who is in a cohort
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/enrollments',
         steward_views.cohort_enrollments),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/enrollments/<uuid:enrollment_id>',
         steward_views.drop_enrollment),


    # Courses
    path('<slug:group_slug>/courses', views.list_or_create_courses),
    path('<slug:group_slug>/courses/import', views.import_course),
    path('<slug:group_slug>/courses/<slug:course_slug>', views.course_detail),

    path('<slug:group_slug>/courses/<slug:course_slug>/scaffold', views.course_scaffold),
    path('<slug:group_slug>/courses/<slug:course_slug>/preview', views.course_preview),

    path('<slug:group_slug>/courses/<slug:course_slug>/modules', views.list_or_create_modules),
    path('<slug:group_slug>/courses/<slug:course_slug>/modules/<uuid:module_id>', views.module_detail),

    # Course Items (Outline)
    path('<slug:group_slug>/courses/<slug:course_slug>/items', views.add_course_item),
    path('<slug:group_slug>/courses/<slug:course_slug>/items/reorder', views.reorder_course_items),
    path('<slug:group_slug>/courses/<slug:course_slug>/items/<uuid:item_id>', views.remove_course_item),

    # Available content for picker
    path('<slug:group_slug>/available-content', views.list_available_content),

    # Course Runs
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts', views.list_or_create_cohorts),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>', views.cohort_detail),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/forum', views.cohort_forum_opt_in),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/enroll', views.enroll_in_cohort),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/progress', views.get_progress),
    path('<slug:group_slug>/courses/<slug:course_slug>/cohorts/<uuid:cohort_id>/mark-complete', views.mark_lesson_complete),

    # Lessons
    path('<slug:group_slug>/lessons', views.list_or_create_lessons),
    path('<slug:group_slug>/lessons/<slug:lesson_slug>', views.lesson_detail),
]
