from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes.models import Cliente


class PaginasAdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "admin@example.com", "clave12345")
        self.client.force_login(self.admin)

    def test_agendar_admin_muestra_total_y_ninguno(self):
        r = self.client.get(reverse("administracion:agendar_cita_admin"))
        self.assertContains(r, 'id="totalPagar"')
        self.assertContains(r, "Ninguno")
        self.assertContains(r, "btn-volver-panel")

    def test_navbar_pide_confirmacion_para_cerrar_sesion(self):
        r = self.client.get(reverse("administracion:panel_admin"))
        self.assertContains(r, "Sí, cerrar sesión")

