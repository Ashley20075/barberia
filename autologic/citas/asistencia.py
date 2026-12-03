"""Ausencia del barbero a una cita y su compensación al cliente."""
from django.db import transaction

from notificaciones.utils import (
    notificar, notificar_administradores, usuario_de_barbero, usuario_de_cliente,
)

from .reglas import puede_marcar_inasistencia


class InasistenciaInvalida(Exception):
    """La cita no se puede marcar como 'no asistió'."""


def _devolver_productos(cita, usuario):
    """Los productos reservados al agendar no se usaron: vuelven al inventario."""
    from inventario.models import Producto
    from inventario.utils import registrar_movimiento

    if not cita.productos or cita.productos == "Ninguno":
        return
    for nombre in cita.productos.split(","):
        producto = Producto.objects.filter(nombre=nombre.strip()).first()
        if producto is None:
            continue
        try:
            registrar_movimiento(
                producto=producto, tipo="ENTRADA", cantidad=1, usuario=usuario,
                nota=f"Devolución por ausencia del barbero en cita de {cita.cliente.nombre}",
                validar_maximo=False,
            )
        except Exception:
            pass


def marcar_no_asistio(cita, falta_de="barbero", por=None):
    """
    Marca la cita como 'No asistió' porque el barbero no se presentó.

    Avisa al administrador y le regala al cliente un cupón de corte gratis
    como compensación.
    """
    from clientes.models import Cliente

    if falta_de != "barbero":
        raise InasistenciaInvalida("Solo se puede registrar la ausencia del barbero.")
    if cita.estado not in ("Pendiente", "Confirmada"):
        raise InasistenciaInvalida("Solo se puede marcar una cita pendiente o confirmada.")
    if not puede_marcar_inasistencia(cita):
        raise InasistenciaInvalida(
            "Todavía no se puede marcar: debe haber pasado la hora de la cita."
        )

    fecha = cita.fecha.strftime("%d/%m/%Y")
    mensaje_cita = f"{fecha} a las {cita.hora}"

    with transaction.atomic():
        cita.estado = "NoAsistio"
        cita.falta_de = "barbero"
        cita.save()
        _devolver_productos(cita, por)

        cliente = Cliente.objects.select_for_update().get(pk=cita.cliente_id)
        usuario_cli = usuario_de_cliente(cliente)
        usuario_bar = usuario_de_barbero(cita.barbero)

        cliente.recompensas_disponibles += 1
        cliente.save(update_fields=["recompensas_disponibles"])
        nombre_b = cita.barbero.nombre if cita.barbero else "el barbero"
        notificar(
            usuario_cli,
            f"⚠️ {nombre_b} no asistió a tu cita del {mensaje_cita}. Lamentamos el inconveniente: "
            "te regalamos un 🎟️ cupón de corte gratis, úsalo al agendar tu próxima cita.",
            cita=cita)
        notificar(usuario_bar, f"Se registró que no asististe a la cita de {cliente.nombre} del {mensaje_cita}.", cita=cita)
        notificar_administradores(
            f"⚠️ {nombre_b} no asistió a la cita de {cliente.nombre} del {mensaje_cita}. "
            "Se compensó al cliente con un cupón de corte gratis.", cita=cita)
    return cita
