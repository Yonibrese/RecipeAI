from io import BytesIO
import tempfile

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Category, Ingredient, Recipe, RecipeIngredient


class RecipePDFTests(TestCase):
    """Tests for PDF generation and download from the recipe detail view."""

    def setUp(self):
        self.author = User.objects.create_user(username='chef', password='password123')
        self.viewer = User.objects.create_user(username='taster', password='password123')
        self.category = Category.objects.create(name='Dinner')
        self.recipe = Recipe.objects.create(
            title='Test Pasta',
            description='Simple pasta recipe for testing.',
            instructions='1. Boil water.\n2. Cook pasta.',
            author=self.author,
            category=self.category,
        )
        self.ingredient = Ingredient.objects.create(name='Spaghetti')
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ingredient,
            quantity='200',
            unit='g',
        )

    def test_recipe_pdf_requires_login(self):
        pdf_url = reverse('recipe_pdf', kwargs={'pk': self.recipe.pk})
        response = self.client.get(pdf_url)
        expected_redirect = f"{reverse('login')}?next={pdf_url}"
        self.assertRedirects(response, expected_redirect)

    def test_recipe_pdf_download_authenticated_without_image(self):
        self.client.force_login(self.viewer)
        pdf_url = reverse('recipe_pdf', kwargs={'pk': self.recipe.pk})
        response = self.client.get(pdf_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(
            response['Content-Disposition'],
            'attachment; filename="test-pasta.pdf"',
        )
        self.assertTrue(response.content.startswith(b'%PDF-'))

    def test_recipe_pdf_download_with_uploaded_image(self):
        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                image_buffer = BytesIO()
                Image.new('RGB', (120, 80), color='tomato').save(image_buffer, format='PNG')
                uploaded = SimpleUploadedFile(
                    'pasta.png',
                    image_buffer.getvalue(),
                    content_type='image/png',
                )
                self.recipe.image = uploaded
                self.recipe.save()

                self.client.force_login(self.author)
                response = self.client.get(
                    reverse('recipe_pdf', kwargs={'pk': self.recipe.pk})
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/pdf')
                self.assertTrue(response.content.startswith(b'%PDF-'))
                self.assertGreater(len(response.content), 1000)

    def test_recipe_pdf_filename_fallback_for_non_ascii_title(self):
        recipe = Recipe.objects.create(
            title='🍜✨',
            description='Symbol title',
            instructions='Mix and serve.',
            author=self.author,
        )
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('recipe_pdf', kwargs={'pk': recipe.pk}))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Disposition'],
            f'attachment; filename="recipe-{recipe.pk}.pdf"',
        )

    def test_recipe_pdf_missing_recipe_returns_404(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('recipe_pdf', kwargs={'pk': 99999}))
        self.assertEqual(response.status_code, 404)

    def test_recipe_detail_shows_pdf_button_only_when_authenticated(self):
        detail_url = reverse('recipe_detail', kwargs={'pk': self.recipe.pk})
        pdf_url = reverse('recipe_pdf', kwargs={'pk': self.recipe.pk})

        anon_response = self.client.get(detail_url)
        self.assertEqual(anon_response.status_code, 200)
        self.assertNotContains(anon_response, pdf_url)

        self.client.force_login(self.viewer)
        auth_response = self.client.get(detail_url)
        self.assertEqual(auth_response.status_code, 200)
        self.assertContains(auth_response, pdf_url)
        self.assertContains(auth_response, 'Download PDF')


class LoginViewTests(TestCase):
    """Tests for login_view authentication and Bootstrap alert error messaging."""

    def setUp(self):
        self.login_url = reverse('login')
        self.recipe_list_url = reverse('recipe_list')
        self.username = 'testchef'
        self.password = 'SecurePass123!'
        self.user = User.objects.create_user(
            username=self.username,
            password=self.password,
        )

    def test_get_login_page_has_no_error_alert(self):
        response = self.client.get(self.login_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'alert-danger')

    def test_post_wrong_password_shows_bootstrap_danger_alert(self):
        response = self.client.post(
            self.login_url,
            {'username': self.username, 'password': 'WrongPassword!'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

        messages_list = list(get_messages(response.wsgi_request))
        self.assertEqual(len(messages_list), 1)
        self.assertEqual(messages_list[0].tags, 'danger')
        self.assertEqual(
            str(messages_list[0]),
            'Invalid username or password. Please try again.',
        )

        self.assertContains(response, 'alert-danger')
        self.assertContains(
            response,
            'Invalid username or password. Please try again.',
        )

        # Message should be consumed and not reappear on a subsequent GET.
        follow_up = self.client.get(self.login_url)
        self.assertNotContains(follow_up, 'alert-danger')

    def test_post_unknown_username_shows_bootstrap_danger_alert(self):
        response = self.client.post(
            self.login_url,
            {'username': 'nonexistent_user', 'password': 'AnyPassword123!'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertContains(response, 'alert-danger')
        self.assertContains(
            response,
            'Invalid username or password. Please try again.',
        )

    def test_post_valid_credentials_logs_in_and_redirects(self):
        response = self.client.post(
            self.login_url,
            {'username': self.username, 'password': self.password},
        )
        self.assertRedirects(response, self.recipe_list_url)
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        messages_list = list(get_messages(response.wsgi_request))
        self.assertEqual(len(messages_list), 0)
