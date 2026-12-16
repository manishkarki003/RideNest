from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


def page_region(response, start_tag, end_tag):
    """Return the one start_tag...end_tag region of a page, e.g. its <header>."""
    html = response.content.decode()
    assert html.count(start_tag) == 1, f"expected exactly one {start_tag!r}"
    start = html.index(start_tag)
    end = html.index(end_tag, start) + len(end_tag)
    return html[start:end]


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
        # The site footer also links to Booking requests for owners (see
        # SiteFooterTests), so this check is limited to the site header.
        self.client.force_login(self.owner)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        header = page_region(response, '<header class="site-header">', "</header>")
        self.assertEqual(header.count(self.manage_link), 1)
        self.assertIn("Booking requests", header)

    def test_member_and_anonymous_nav_have_no_booking_requests_link(self):
        self.client.force_login(self.member)
        self.assertNotContains(self.client.get(reverse("core:home")), self.manage_link)
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("core:home")), self.manage_link)


class SiteFooterTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="foot-owner", email="foot.owner@example.com", full_name="Foot Owner",
            password="SafePassword123!", role="owner",
        )
        self.member = user_model.objects.create_user(
            username="foot-member", email="foot.member@example.com", full_name="Foot Member",
            password="SafePassword123!",
        )

    def footer(self, url_name="core:home"):
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        return page_region(response, '<footer class="site-footer">', "</footer>")

    def link(self, url_name):
        return f'href="{reverse(url_name)}"'

    def test_anonymous_footer_links(self):
        footer = self.footer()
        for name in ("vehicles:marketplace", "accounts:register_host", "accounts:login", "accounts:register"):
            self.assertEqual(footer.count(self.link(name)), 1, name)
        self.assertIn(f'href="{reverse("core:home")}#how-it-works"', footer)
        for name in ("bookings:manage", "vehicles:mine", "accounts:profile", "bookings:history"):
            self.assertNotIn(self.link(name), footer)

    def test_member_footer_has_account_links_and_no_host_links(self):
        self.client.force_login(self.member)
        footer = self.footer()
        for name in ("vehicles:marketplace", "accounts:profile", "bookings:history"):
            self.assertEqual(footer.count(self.link(name)), 1, name)
        self.assertNotIn("Hosts", footer)
        for name in ("bookings:manage", "vehicles:mine", "accounts:register_host", "accounts:login"):
            self.assertNotIn(self.link(name), footer)

    def test_owner_footer_links_to_booking_requests_once(self):
        self.client.force_login(self.owner)
        footer = self.footer()
        self.assertEqual(footer.count(self.link("bookings:manage")), 1)
        self.assertEqual(footer.count(self.link("vehicles:mine")), 1)
        self.assertIn("Booking requests", footer)
        self.assertNotIn(self.link("accounts:register_host"), footer)

    def test_footer_credit_links_to_new_site_in_a_new_tab(self):
        footer = self.footer()
        self.assertIn(
            '<a href="https://www.manishk.com.np/" target="_blank" rel="noopener noreferrer">Manish'
            '<span class="visually-hidden"> (opens in a new tab)</span></a>',
            footer,
        )
        self.assertNotIn("portfolio-pearl-nu-78.vercel.app", footer)

    def test_footer_appears_on_other_pages(self):
        self.assertIn("Browse vehicles", self.footer("accounts:login"))
        self.assertIn("Browse vehicles", self.footer("vehicles:marketplace"))
