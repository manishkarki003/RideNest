from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from reviews.models import Review
from vehicles.models import Vehicle
from .models import Booking


class BookingTestCase(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(username="owner-booking", email="owner.booking@example.com", full_name="Owner", password="SafePassword123!", role="owner")
        self.renter = user_model.objects.create_user(username="renter", email="renter@example.com", full_name="Renter", password="SafePassword123!")
        self.second_renter = user_model.objects.create_user(username="renter-two", email="renter.two@example.com", full_name="Second Renter", password="SafePassword123!")
        self.other_owner = user_model.objects.create_user(username="other-owner", email="other.owner@example.com", full_name="Other Owner", password="SafePassword123!", role="owner")
        self.vehicle = self.create_vehicle()
        self.pickup_date = timezone.localdate() + timedelta(days=2)
        self.return_date = timezone.localdate() + timedelta(days=5)

    def create_vehicle(self, **overrides):
        data = {
            "owner": self.owner, "name": "Bookable SUV", "brand": "Toyota", "model": "RAV4", "manufacturing_year": 2024,
            "vehicle_type": Vehicle.VehicleType.SUV, "fuel_type": Vehicle.FuelType.PETROL,
            "transmission": Vehicle.Transmission.AUTOMATIC, "seats": 5, "registration_number": "BA 9 PA 1001",
            "color": "Blue", "mileage": 5000, "engine_capacity": 2000, "rental_price_per_day": Decimal("5000.00"),
            "security_deposit": Decimal("12000.00"), "description": "Ready to rent.", "pickup_address": "Kathmandu",
            "approval_status": Vehicle.ApprovalStatus.APPROVED, "availability_status": Vehicle.AvailabilityStatus.AVAILABLE,
            "is_active": True,
        }
        data.update(overrides)
        vehicle = Vehicle(**data)
        vehicle.save()
        return vehicle

    def request_booking(self, user=None, pickup_date=None, return_date=None):
        self.client.force_login(user or self.renter)
        return self.client.post(reverse("bookings:request", kwargs={"vehicle_slug": self.vehicle.slug}), {
            "pickup_date": pickup_date or self.pickup_date,
            "return_date": return_date or self.return_date,
        })


class BookingRequestTests(BookingTestCase):
    def test_successful_booking_uses_server_calculated_prices_and_uuid(self):
        response = self.request_booking()
        booking = Booking.objects.get()
        self.assertRedirects(response, reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}))
        self.assertIsInstance(booking.booking_reference, UUID)
        self.assertEqual(booking.owner, self.owner)
        self.assertEqual(booking.total_days, 3)
        self.assertEqual(booking.rental_price_per_day, Decimal("5000.00"))
        self.assertEqual(booking.subtotal, Decimal("15000.00"))
        self.assertEqual(booking.security_deposit, Decimal("12000.00"))
        self.assertEqual(booking.total_amount, Decimal("27000.00"))
        self.assertEqual(booking.short_reference, str(booking.booking_reference).split("-")[0].upper())
        self.vehicle.rental_price_per_day = Decimal("99999.00")
        self.vehicle.save()
        booking.refresh_from_db()
        self.assertEqual(booking.rental_price_per_day, Decimal("5000.00"))

    def test_overlapping_booking_requests_are_prevented(self):
        self.request_booking()
        response = self.request_booking(self.second_renter, self.pickup_date + timedelta(days=1), self.return_date + timedelta(days=1))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "overlap")
        self.assertEqual(Booking.objects.count(), 1)

    def test_self_booking_and_invalid_dates_are_rejected(self):
        response = self.request_booking(self.owner)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cannot book your own")
        response = self.request_booking(self.renter, self.pickup_date, self.pickup_date)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Return date must be after")

    def test_uuid_references_are_unique_and_integer_urls_do_not_resolve(self):
        first_response = self.request_booking()
        first = Booking.objects.get()
        second_vehicle = self.create_vehicle(name="Second SUV", registration_number="BA 9 PA 1002")
        self.client.force_login(self.second_renter)
        self.client.post(reverse("bookings:request", kwargs={"vehicle_slug": second_vehicle.slug}), {
            "pickup_date": self.pickup_date, "return_date": self.return_date,
        })
        second = Booking.objects.exclude(pk=first.pk).get()
        self.assertNotEqual(first.booking_reference, second.booking_reference)
        self.assertRedirects(
            first_response,
            reverse("bookings:booking_detail", kwargs={"booking_reference": first.booking_reference}),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.get("/bookings/1/").status_code, 404)


class BookingWorkflowTests(BookingTestCase):
    def create_booking(self):
        self.request_booking()
        return Booking.objects.get()

    def test_owner_can_confirm_and_cancel_booking_with_vehicle_status_sync(self):
        booking = self.create_booking()
        self.client.force_login(self.owner)
        response = self.client.post(reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}), {"action": "confirm", "owner_notes": "Approved"})
        self.assertRedirects(response, reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}))
        booking.refresh_from_db()
        self.vehicle.refresh_from_db()
        self.assertEqual(booking.booking_status, Booking.Status.CONFIRMED)
        self.assertEqual(self.vehicle.availability_status, Vehicle.AvailabilityStatus.RESERVED)
        self.client.post(reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}), {"action": "cancel", "owner_notes": "Vehicle needed", "cancellation_reason": "Maintenance"})
        booking.refresh_from_db()
        self.vehicle.refresh_from_db()
        self.assertEqual(booking.booking_status, Booking.Status.CANCELLED)
        self.assertEqual(self.vehicle.availability_status, Vehicle.AvailabilityStatus.AVAILABLE)

    def test_owner_and_renter_permissions_and_renter_cancellation(self):
        booking = self.create_booking()
        self.client.force_login(self.other_owner)
        self.assertEqual(self.client.get(reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference})).status_code, 404)
        self.client.force_login(self.renter)
        response = self.client.post(reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}), {"cancellation_reason": "Plans changed"})
        self.assertRedirects(response, reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}))
        booking.refresh_from_db()
        self.assertEqual(booking.booking_status, Booking.Status.CANCELLED)
        self.client.force_login(self.second_renter)
        self.assertEqual(self.client.get(reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference})).status_code, 404)

    def test_owner_can_reject_pending_booking_and_member_cannot_manage_owner_requests(self):
        booking = self.create_booking()
        self.client.force_login(self.renter)
        self.assertEqual(self.client.get(reverse("bookings:manage")).status_code, 403)
        self.client.force_login(self.owner)
        self.client.post(reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference}), {"action": "reject", "owner_notes": "Unavailable for those dates"})
        booking.refresh_from_db()
        self.assertEqual(booking.booking_status, Booking.Status.REJECTED)


class BookingPageTemplateTests(BookingTestCase):
    """Booking history and booking detail templates."""

    STATUSES = ["pending", "confirmed", "completed", "cancelled", "rejected"]

    def make_booking(self, status, offset=2, vehicle=None):
        booking = Booking(
            vehicle=vehicle or self.vehicle,
            renter=self.renter,
            pickup_date=timezone.localdate() + timedelta(days=offset),
            return_date=timezone.localdate() + timedelta(days=offset + 2),
            booking_status=status,
        )
        booking.save()
        return booking

    def detail_url(self, booking):
        return reverse("bookings:booking_detail", kwargs={"booking_reference": booking.booking_reference})

    def get_history(self):
        self.client.force_login(self.renter)
        return self.client.get(reverse("bookings:history"))

    def test_history_cards_tabs_and_stats_use_booking_status(self):
        for index, status in enumerate(self.STATUSES):
            self.make_booking(status, offset=2 + index * 5)
        response = self.get_history()
        for status in self.STATUSES:
            self.assertContains(response, f'data-status="{status}"', count=1)
            self.assertContains(response, f'data-filter="{status}"', count=1)
        self.assertNotContains(response, 'data-filter="upcoming"')
        self.assertNotContains(response, 'data-filter="current"')
        for label in ("Pending", "Confirmed", "Completed", "Cancelled"):
            self.assertContains(response, f'<span class="stat-label">{label}</span>', count=1)
        self.assertNotContains(response, '<span class="stat-label">Upcoming</span>')
        self.assertNotContains(response, '<span class="stat-label">Current</span>')
        self.assertEqual(response.context["stats"], {"upcoming": 1, "current": 1, "completed": 1, "cancelled": 1})

    def test_history_shows_owner_full_name_and_short_reference(self):
        self.owner.full_name = "Sita Sharma"
        self.owner.save()
        booking = self.make_booking("pending")
        response = self.get_history()
        self.assertContains(response, "Sita Sharma")
        self.assertContains(response, f"Reference {booking.short_reference}")
        self.assertNotContains(response, f"Reference {booking.booking_reference}")

    def test_history_timeline_steps_for_each_status(self):
        # status: (timeline labels, completed steps, completed tracks, stopped steps)
        expected = {
            "pending": (["Requested", "Confirmed", "Completed"], 1, 0, 0),
            "confirmed": (["Requested", "Confirmed", "Completed"], 2, 1, 0),
            "completed": (["Requested", "Confirmed", "Completed"], 3, 2, 0),
            "cancelled": (["Requested", "Cancelled"], 1, 0, 1),
            "rejected": (["Requested", "Rejected"], 1, 0, 1),
        }
        all_labels = {"Requested", "Confirmed", "Completed", "Cancelled", "Rejected"}
        for status, (labels, complete_steps, complete_tracks, stopped_steps) in expected.items():
            with self.subTest(status=status):
                Booking.objects.all().delete()
                self.make_booking(status)
                response = self.get_history()
                for label in labels:
                    self.assertContains(response, f'<span class="timeline-label">{label}</span>', count=1)
                for label in all_labels - set(labels):
                    self.assertNotContains(response, f'<span class="timeline-label">{label}</span>')
                self.assertContains(response, 'class="timeline-step is-complete"', count=complete_steps)
                self.assertContains(response, 'class="timeline-track is-complete"', count=complete_tracks)
                self.assertContains(response, 'class="timeline-step is-cancelled"', count=stopped_steps)

    def test_history_query_count_does_not_grow_with_bookings(self):
        self.make_booking("pending")
        self.client.force_login(self.renter)
        with CaptureQueriesContext(connection) as one_booking:
            self.client.get(reverse("bookings:history"))
        for index in range(3):
            vehicle = self.create_vehicle(name=f"Extra SUV {index}", registration_number=f"BA 9 PA 20{index}")
            self.make_booking("completed", offset=10 + index * 5, vehicle=vehicle)
        with CaptureQueriesContext(connection) as four_bookings:
            self.client.get(reverse("bookings:history"))
        self.assertEqual(len(one_booking), len(four_bookings))

    def test_review_link_only_for_renters_completed_unreviewed_booking(self):
        completed = self.make_booking("completed", offset=-10)
        review_url = reverse("reviews:create_review", kwargs={"booking_reference": completed.booking_reference})
        self.client.force_login(self.renter)
        self.assertContains(self.client.get(self.detail_url(completed)), review_url, count=1)
        self.client.force_login(self.owner)
        self.assertNotContains(self.client.get(self.detail_url(completed)), review_url)
        pending = self.make_booking("pending", offset=20)
        self.client.force_login(self.renter)
        pending_review_url = reverse("reviews:create_review", kwargs={"booking_reference": pending.booking_reference})
        self.assertNotContains(self.client.get(self.detail_url(pending)), pending_review_url)
        Review.objects.create(booking=completed, rating=4)
        self.assertNotContains(self.client.get(self.detail_url(completed)), review_url)

    def test_review_link_leads_to_working_review_flow(self):
        completed = self.make_booking("completed", offset=-10)
        review_url = reverse("reviews:create_review", kwargs={"booking_reference": completed.booking_reference})
        self.client.force_login(self.renter)
        self.assertContains(self.client.get(self.detail_url(completed)), review_url)
        response = self.client.post(review_url, {"rating": "5", "comment": "Smooth pickup."})
        self.assertRedirects(response, self.detail_url(completed))
        self.assertEqual(Review.objects.filter(booking=completed).count(), 1)
        self.assertNotContains(self.client.get(self.detail_url(completed)), review_url)

    def test_view_vehicle_link_only_when_vehicle_is_publicly_visible(self):
        booking = self.make_booking("confirmed")
        public_url = reverse("vehicles:public_detail", kwargs={"slug": self.vehicle.slug})
        link = f'href="{public_url}"'
        self.client.force_login(self.renter)
        self.assertContains(self.client.get(self.detail_url(booking)), link, count=1)
        self.assertEqual(self.client.get(public_url).status_code, 200)
        hidden_states = (
            {"availability_status": Vehicle.AvailabilityStatus.RESERVED},
            {"is_active": False},
            {"approval_status": Vehicle.ApprovalStatus.PENDING},
        )
        for changes in hidden_states:
            with self.subTest(**{key: str(value) for key, value in changes.items()}):
                Vehicle.objects.filter(pk=self.vehicle.pk).update(**changes)
                self.assertNotContains(self.client.get(self.detail_url(booking)), link)
                self.assertEqual(self.client.get(public_url).status_code, 404)
                Vehicle.objects.filter(pk=self.vehicle.pk).update(
                    availability_status=Vehicle.AvailabilityStatus.AVAILABLE,
                    is_active=True,
                    approval_status=Vehicle.ApprovalStatus.APPROVED,
                )

    def test_detail_progress_steps_for_each_status(self):
        # status: (progress labels, completed steps, stopped steps)
        expected = {
            "pending": (["Requested", "Confirmed", "Completed"], 1, 0),
            "confirmed": (["Requested", "Confirmed", "Completed"], 2, 0),
            "completed": (["Requested", "Confirmed", "Completed"], 3, 0),
            "cancelled": (["Requested", "Cancelled"], 1, 1),
            "rejected": (["Requested", "Rejected"], 1, 1),
        }
        all_labels = {"Requested", "Confirmed", "Completed", "Cancelled", "Rejected"}
        self.client.force_login(self.renter)
        for status, (labels, complete_steps, stopped_steps) in expected.items():
            with self.subTest(status=status):
                booking = self.make_booking(status, offset=2 + self.STATUSES.index(status) * 5)
                response = self.client.get(self.detail_url(booking))
                self.assertContains(response, f"booking-progress booking-progress-{status}")
                for label in labels:
                    self.assertContains(response, f'<span class="progress-label">{label}</span>', count=1)
                for label in all_labels - set(labels):
                    self.assertNotContains(response, f'<span class="progress-label">{label}</span>')
                self.assertContains(response, 'class="progress-step is-complete"', count=complete_steps)
                self.assertContains(response, 'class="progress-step is-cancelled"', count=stopped_steps)
