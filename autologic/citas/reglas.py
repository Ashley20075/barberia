"""Reglas de negocio de las citas: cancelación con antelación y reporte de ausencia."""
from datetime import timedelta

from django.utils import timezone

# Un cliente solo puede cancelar su cita si faltan al menos estas horas.
HORAS_MIN_CANCELACION = 24

# Minutos que deben pasar desde el inicio de la cita para poder reportar
# o marcar la ausencia del barbero.
MINUTOS_GRACIA_INASISTENCIA = 15


def horas_para_la_cita(cita, ahora=None):
    inicio = cita.inicio
    if inicio is None:
        return None
    ahora = ahora or timezone.now()
    return (inicio - ahora).total_seconds() / 3600


def puede_cancelar_cliente(cita, ahora=None):
    """True si el cliente aún puede cancelar (≥ 24 h de antelación)."""
    horas = horas_para_la_cita(cita, ahora)
    return horas is not None and horas >= HORAS_MIN_CANCELACION


def puede_marcar_inasistencia(cita, ahora=None):
    """Solo se puede marcar cuando la hora de la cita ya pasó (+ gracia)."""
    inicio = cita.inicio
    if inicio is None:
        return False
    ahora = ahora or timezone.now()
    return ahora >= inicio + timedelta(minutes=MINUTOS_GRACIA_INASISTENCIA)
