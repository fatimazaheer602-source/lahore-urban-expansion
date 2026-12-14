from rest_framework.exceptions import ValidationError
from rest_framework.pagination import BasePagination
from rest_framework.response import Response

DEFAULT_LIMIT = 1000
MAX_LIMIT = 5000


class LimitPagination(BasePagination):
    """?limit=N (default 1000, at most 5000). GeoJSON answers carry numberMatched and numberReturned."""

    def paginate_queryset(self, queryset, request, view=None):
        try:
            limit = int(request.query_params.get("limit", DEFAULT_LIMIT))
        except ValueError:
            raise ValidationError({"limit": "Must be a whole number."})
        self.limit = max(1, min(limit, MAX_LIMIT))
        self.count = queryset.count()
        return list(queryset[: self.limit])

    def get_paginated_response(self, data):
        if isinstance(data, dict) and data.get("type") == "FeatureCollection":
            features = data["features"]
            return Response({"type": "FeatureCollection", "numberMatched": self.count, "numberReturned": len(features), "features": features})
        return Response(data)
