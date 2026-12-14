from django.contrib import admin
from django.urls import include, path

from geodata.ogc import ogc_gateway

admin.site.site_header = "Lahore LULC administration"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("api/v1/", include("geodata.urls")),
    path("ogc/<str:service>", ogc_gateway, name="ogc"),
    path("", include("portal.urls")),
]

handler403 = "portal.views.forbidden"
