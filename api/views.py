from django.http import JsonResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.serializers import FuelPlanRequestSerializer
from api.services.route_planner import (
    ExternalRoutingServiceError,
    InvalidLocationError,
    RoutePlanningError,
    RoutePlannerService,
)


def health_check(request):
    return JsonResponse({"status": "ok"})


class FuelPlanView(APIView):
    serializer_class = FuelPlanRequestSerializer
    route_planner_service_class = RoutePlannerService

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)

        planner = self.route_planner_service_class()
        try:
            result = planner.plan_route(**serializer.validated_data)
        except InvalidLocationError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ExternalRoutingServiceError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except RoutePlanningError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(result, status=status.HTTP_200_OK)
