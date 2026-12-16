import re
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from PIL import Image
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from bookings.models import Booking
from reviews.models import Review
from vehicles.models import Vehicle, VehicleImage

TEMP_MEDIA = tempfile.mkdtemp(prefix="ridenest-home-tests-")


def image_upload(name="vehicle.png"):
    image = Image.new("RGB", (20, 20), color="navy")
    content = BytesIO()
    image.save(content, format="PNG")
    return SimpleUploadedFile(name, content.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class HomePageTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="home-owner", email="home.owner@example.com", full_name="Home Owner",
            password="SafePassword123!", role="owner",
        )
        self.member = user_model.objects.create_user(
            username="home-member", email="home.member@example.com", full_name="Home Member",
            password="SafePassword123!",
        )
        self.counter = 0

    def create_vehicle(self, photo=True, **overrides):
        self.counter += 1
        data = {
            "owner": self.owner, "name": f"Home Test Car {self.counter:02d}", "brand": "Toyota",
            "model": "Yaris", "manufacturing_year": 2023, "vehicle_type": Vehicle.VehicleType.CAR,
            "fuel_type": Vehicle.FuelType.PETROL, "transmission": Vehicle.Transmission.MANUAL,
            "seats": 5, "registration_number": f"BA 1 HO {self.counter:04d}", "color": "Red",
            "mileage": 1000, "engine_capacity": 1300, "rental_price_per_day": Decimal("4000.00"),
            "security_deposit": Decimal("10000.00"), "description": "Test vehicle.",
            "pickup_address": "Kathmandu", "approval_status": Vehicle.ApprovalStatus.APPROVED,
            "availability_status": Vehicle.AvailabilityStatus.AVAILABLE, "is_active": True,
        }
        data.update(overrides)
        vehicle = Vehicle(**data)
        vehicle.save()
        if photo:
            VehicleImage.objects.create(vehicle=vehicle, image=image_upload(), is_primary=True)
        return vehicle

    def add_review(self, vehicle, rating):
        self.counter += 1
        start = timezone.localdate() - timedelta(days=200 - self.counter * 4)
        booking = Booking(
            vehicle=vehicle, renter=self.member, pickup_date=start, return_date=start + timedelta(days=2),
            booking_status=Booking.Status.COMPLETED,
        )
        booking.save()
        return Review.objects.create(booking=booking, rating=rating)

    def get_home(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        return response

    def featured(self, response):
        return list(response.context["featured_vehicles"])


class FeaturedVehicleTests(HomePageTestCase):
    def test_no_featured_section_without_vehicles(self):
        response = self.get_home()
        self.assertEqual(self.featured(response), [])
        self.assertNotContains(response, "Recently added")
        self.assertNotContains(response, "home-vehicles")
        self.assertContains(response, "Find your ride in Nepal.")

    def test_vehicle_without_photo_is_never_featured(self):
        no_photo = self.create_vehicle(photo=False, name="Photo Missing Van")
        response = self.get_home()
        self.assertEqual(self.featured(response), [])
        self.assertNotContains(response, "Photo Missing Van")
        with_photo = self.create_vehicle(name="Has Photo Car")
        response = self.get_home()
        self.assertEqual(self.featured(response), [with_photo])
        self.assertNotContains(response, "Photo Missing Van")
        self.assertNotContains(response, reverse("vehicles:public_detail", args=[no_photo.slug]))

    def test_featured_counts_cap_at_six_newest_first(self):
        for expected_total in (1, 3, 7):
            while Vehicle.objects.count() < expected_total:
                self.create_vehicle()
            featured = self.featured(self.get_home())
            self.assertEqual(len(featured), min(expected_total, 6))
            self.assertEqual(featured, list(Vehicle.objects.order_by("-created_at", "-pk")[: min(expected_total, 6)]))
        response = self.get_home()
        self.assertContains(response, "home-vehicles--count-6")
        oldest = Vehicle.objects.order_by("created_at", "pk").first()
        self.assertNotIn(oldest, self.featured(response))

    def test_count_class_matches_number_of_cards(self):
        for _ in range(4):
            self.create_vehicle()
        response = self.get_home()
        self.assertContains(response, "home-vehicles--count-4")
        self.assertContains(response, 'class="home-vehicle"', count=4)

    def test_hidden_vehicles_are_not_featured(self):
        visible = self.create_vehicle(name="Visible Car")
        self.create_vehicle(name="Pending Car", approval_status=Vehicle.ApprovalStatus.PENDING)
        self.create_vehicle(name="Draft Car", approval_status=Vehicle.ApprovalStatus.DRAFT)
        self.create_vehicle(name="Inactive Car", is_active=False)
        self.create_vehicle(name="Unavailable Car", availability_status=Vehicle.AvailabilityStatus.UNAVAILABLE)
        response = self.get_home()
        self.assertEqual(self.featured(response), [visible])
        for name in ("Pending Car", "Draft Car", "Inactive Car", "Unavailable Car"):
            self.assertNotContains(response, name)

    def test_cards_link_to_public_detail_once_each(self):
        vehicles = [self.create_vehicle() for _ in range(3)]
        response = self.get_home()
        self.assertContains(response, ">View details<", count=3)
        for vehicle in vehicles:
            url = reverse("vehicles:public_detail", args=[vehicle.slug])
            self.assertContains(response, f'href="{url}"', count=1)
            self.assertContains(response, f'<img src="{vehicle.primary_image.image.url}"', count=1)

    def test_price_uses_grouped_rupees_and_stored_value_is_unchanged(self):
        vehicle = self.create_vehicle(name="Toyota Hiace Commuter", rental_price_per_day=Decimal("11000.00"))
        response = self.get_home()
        self.assertContains(response, "<strong>Rs. 11,000</strong>", html=False)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.rental_price_per_day, Decimal("11000.00"))

    def test_rating_shows_one_decimal_only_when_reviewed(self):
        rated = self.create_vehicle(name="Rated Car")
        self.create_vehicle(name="Unrated Car")
        self.add_review(rated, 4)
        self.add_review(rated, 5)
        response = self.get_home()
        self.assertContains(response, "home-vehicle__rating", count=1)
        self.assertRegex(response.content.decode(), r"\s4\.5<span class=\"visually-hidden\"> out of 5</span>")

    def test_query_count_stays_constant(self):
        self.create_vehicle()
        with CaptureQueriesContext(connection) as one:
            self.get_home()
        for _ in range(6):
            vehicle = self.create_vehicle()
            VehicleImage.objects.create(vehicle=vehicle, image=image_upload("extra.png"))
        self.add_review(vehicle, 5)
        with CaptureQueriesContext(connection) as six:
            response = self.get_home()
        self.assertEqual(len(self.featured(response)), 6)
        self.assertEqual(len(six), len(one))


class HeroRatingTests(HomePageTestCase):
    def test_site_rating_hidden_below_three_reviews(self):
        vehicle = self.create_vehicle()
        response = self.get_home()
        self.assertNotContains(response, "home-hero__rating")
        self.add_review(vehicle, 5)
        self.add_review(vehicle, 4)
        response = self.get_home()
        self.assertNotContains(response, "home-hero__rating")
        self.assertNotContains(response, "average rating from")

    def test_site_rating_shown_from_three_reviews(self):
        vehicle = self.create_vehicle()
        for rating in (5, 4, 4):
            self.add_review(vehicle, rating)
        response = self.get_home()
        self.assertContains(response, "4.3 average rating from 3 reviews")


class HomePageContentTests(HomePageTestCase):
    def test_hero_search_and_image(self):
        response = self.get_home()
        self.assertContains(response, '<h1 id="home-hero-title" class="home-hero__title">Find your ride in Nepal.</h1>', html=False)
        self.assertContains(response, f'action="{reverse("vehicles:search")}"')
        self.assertContains(response, 'name="q"')
        self.assertContains(response, 'name="vehicle_type"')
        self.assertContains(response, 'fetchpriority="high"')
        self.assertNotContains(response, "ridenest-1365")
        self.assertNotContains(response, "home-hero--photo")

    def test_approved_wording(self):
        response = self.get_home()
        self.assertContains(response, "See the daily rate and security deposit before you request.")
        self.assertContains(response, "Filter by city and vehicle type, then compare daily rates.")
        self.assertContains(response, "You need a valid driving licence for the vehicle you book.")
        self.assertContains(response, "<h3>Driving licence</h3>", html=False)
        self.assertContains(response, "<h3>Identity document</h3>", html=False)
        self.assertContains(response, "<h3>Security deposit</h3>", html=False)

    def test_removed_and_unsupported_wording_is_absent(self):
        self.create_vehicle()
        response = self.get_home()
        html = response.content.decode()
        lowered = html.lower()
        for phrase in (
            "verified", "trusted", "refundable", "faster booking approvals", "quick and secure",
            "testimonial", "21 years", "years old", "minimum age", "to confirm", "data-confirm",
            "international driving permit", "24/7", "insurance",
        ):
            self.assertNotIn(phrase, lowered, phrase)
        self.assertIsNone(re.search(r"\btotals?\b", lowered), "the word 'total' must not appear")

    def test_motorcycle_category_uses_inline_svg_not_bicycle(self):
        response = self.get_home()
        self.assertNotContains(response, "bi-bicycle")
        self.assertContains(response, f'{reverse("vehicles:search")}?vehicle_type=motorcycle')
        self.assertContains(response, '<span class="home-category__icon" aria-hidden="true">', count=1)

    def test_no_homepage_script_block(self):
        response = self.get_home()
        self.assertNotContains(response, "IntersectionObserver")
        self.assertNotContains(response, "data-count")


class ClosingBannerTests(HomePageTestCase):
    def test_anonymous_sees_both_choices(self):
        response = self.get_home()
        self.assertContains(response, "Own a vehicle?")
        self.assertContains(response, f'href="{reverse("accounts:register_host")}"')
        self.assertNotContains(response, "home-cta__grid--single")

    def test_member_sees_one_choice(self):
        self.client.force_login(self.member)
        response = self.get_home()
        self.assertContains(response, "Need a vehicle?")
        self.assertNotContains(response, "Own a vehicle?")
        self.assertNotContains(response, "Have another vehicle?")
        self.assertNotContains(response, f'href="{reverse("accounts:register_host")}"')
        self.assertContains(response, "home-cta__grid--single")

    def test_owner_sees_add_vehicle_choice(self):
        self.client.force_login(self.owner)
        response = self.get_home()
        self.assertContains(response, "Have another vehicle?")
        self.assertContains(response, f'href="{reverse("vehicles:add")}"')
        self.assertNotContains(response, "Own a vehicle?")
        self.assertNotContains(response, "home-cta__grid--single")
