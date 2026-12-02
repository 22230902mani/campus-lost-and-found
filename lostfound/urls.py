"""URL routing for lostfound app (both web UI and DRF API)."""
from django.urls import path

from . import api_views, views

urlpatterns = [
    # Web UI pages
    path('', views.home_view, name='home'),
    path('board/', views.board_view, name='board'),
    path('report/', views.report_view, name='report'),
    path('items/', views.board_view, name='items_list'),
    path('items/<int:item_id>/', views.item_detail_view, name='item_detail'),
    path('items/<int:item_id>/resolve/', views.resolve_item_view, name='resolve_item'),
    path('claims/', views.claims_view, name='claims'),
    path('claims/<int:claim_id>/verify/', views.claim_verify_view, name='claim_verify'),
    path('handovers/', views.handovers_view, name='handovers'),
    path('dashboard/', views.admin_dashboard_view, name='admin_dashboard'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('overview/', views.overview_dashboard_view, name='user_dashboard'),

    # REST API endpoints (M1-M8)
    path('api/board/', api_views.api_board, name='api_board'),
    path('api/items/', api_views.api_items, name='api_items'),
    path('api/items/<int:item_id>/', api_views.api_item_detail, name='api_item_detail'),
    path('api/items/<int:item_id>/matches/', api_views.api_item_matches, name='api_item_matches'),
    path('api/claims/', api_views.api_claims, name='api_claims'),
    path('api/claims/<int:claim_id>/verify/', api_views.api_claim_verify, name='api_claim_verify'),
    path('api/handovers/', api_views.api_handovers, name='api_handovers'),
    path('api/disposals/', api_views.api_disposals, name='api_disposals'),
]
