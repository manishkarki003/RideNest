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
