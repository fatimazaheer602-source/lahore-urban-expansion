from django.urls import path

from . import views

app_name = "portal"

urlpatterns = [
    path("", views.home, name="home"),
    path("services/", views.services, name="services"),
    path("overview/", views.overview_view, name="overview"),
    path("models/", views.models_view, name="models"),
    path("figures/<str:name>", views.figure_view, name="figure"),
    path("map/", views.map_view, name="map"),
    path("results/", views.results_view, name="results"),
    path("explore/", views.explore_view, name="explore"),
    path("validation/", views.validation_view, name="validation"),
    path("label/", views.label_queue, name="label_queue"),
    path("label/<int:pk>/<int:year>/", views.label_point, name="label_point"),
    path("review/", views.review_list, name="review_list"),
    path("review/bulk-approve/", views.review_bulk_approve, name="review_bulk_approve"),
    path("review/<int:pk>/", views.review_point, name="review_point"),
    path("review/<int:pk>/chip.png", views.review_chip, name="review_chip"),
    path("audit/", views.audit_view, name="audit"),
]
