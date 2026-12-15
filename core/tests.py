from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class HomePageTests(TestCase):
    def test_home_page_is_available(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RideNest")

    def test_home_page_has_no_favourite_buttons_or_script(self):
        response = self.client.get(reverse("core:home"))
        self.assertNotContains(response, "data-favourite-btn")
        self.assertNotContains(response, "vehicle-fav-btn")
        self.assertNotContains(response, "bi-heart")


class SiteNavigationTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="nav-owner", email="nav.owner@example.com", full_name="Nav Owner",
            password="SafePassword123!", role="owner",
        )
        self.member = user_model.objects.create_user(
            username="nav-member", email="nav.member@example.com", full_name="Nav Member",
            password="SafePassword123!",
        )
        self.manage_link = f'href="{reverse("bookings:manage")}"'

    def test_owner_nav_links_to_booking_requests(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, self.manage_link, count=1)
        self.assertContains(response, "Booking requests")

    def test_member_and_anonymous_nav_have_no_booking_requests_link(self):
        self.client.force_login(self.member)
        self.assertNotContains(self.client.get(reverse("core:home")), self.manage_link)
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("core:home")), self.manage_link)
