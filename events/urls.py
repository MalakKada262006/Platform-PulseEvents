from django.urls import path

from . import views

urlpatterns = [
    path("", views.index_view, name="index"),
    path("manage/", views.admin_dashboard_view, name="admin_dashboard"),
    path("db/", views.db_viewer_view, name="db_viewer"),
    path("login/", views.login_view, name="login"),
    path("signup/", views.signup_view, name="signup"),
    path("logout/", views.logout_view, name="logout"),
    path("api/recommendations/", views.api_recommendations, name="api_recommendations"),
    path("api/events/discover/", views.api_discover, name="api_discover"),
    path("api/events/saved/", views.api_saved_events, name="api_saved"),
    path("api/feedback/", views.api_feedback, name="api_feedback"),
    path("api/admin/overview/", views.api_admin_overview, name="api_admin_overview"),
    path("api/admin/events/", views.api_admin_create_event, name="api_admin_create_event"),
    path("api/admin/events/<int:event_id>/update/", views.api_admin_update_event, name="api_admin_update_event"),
    path("api/admin/events/<int:event_id>/delete/", views.api_admin_delete_event, name="api_admin_delete_event"),
    path("api/admin/upload-image/", views.api_admin_upload_image, name="api_admin_upload_image"),
    path("api/admin/users/", views.api_admin_create_user, name="api_admin_create_user"),
    path("api/admin/users/<int:user_id>/update/", views.api_admin_update_user, name="api_admin_update_user"),
    path("api/admin/users/<int:user_id>/delete/", views.api_admin_delete_user, name="api_admin_delete_user"),
    path("api/admin/interactions/<int:interaction_id>/delete/", views.api_admin_delete_interaction, name="api_admin_delete_interaction"),
    path("api/admin/themes/", views.api_admin_create_theme, name="api_admin_create_theme"),
    path("api/admin/themes/<int:theme_id>/update/", views.api_admin_update_theme, name="api_admin_update_theme"),
    path("api/admin/themes/<int:theme_id>/delete/", views.api_admin_delete_theme, name="api_admin_delete_theme"),
    path("api/admin/db/tables/", views.api_admin_db_tables, name="api_admin_db_tables"),
    path("api/admin/db/table/<str:table_name>/", views.api_admin_db_table_rows, name="api_admin_db_table_rows"),
]
