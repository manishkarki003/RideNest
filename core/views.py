from django.db.models import Avg, Count, Exists, OuterRef
from django.shortcuts import render

from reviews.models import Review
from vehicles.models import VehicleImage
from vehicles.views import public_vehicle_queryset


def home(request):
    review_totals = Review.objects.aggregate(average=Avg("rating"), total=Count("id"))
    context = {
        "average_rating": round(review_totals["average"], 1) if review_totals["average"] is not None else None,
        "review_count": review_totals["total"],
        "featured_vehicles": public_vehicle_queryset()
        .filter(Exists(VehicleImage.objects.filter(vehicle=OuterRef("pk"))))
        .annotate(average_rating=Avg("reviews__rating"))
        .order_by("-created_at")[:6],
    }
    return render(request, "core/home.html", context)
