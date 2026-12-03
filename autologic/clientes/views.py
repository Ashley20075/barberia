from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from twilio.rest import Client

from barberos.models import Barbero
from citas.models import Cita, Resena, Servicio
from citas.reglas import HORAS_MIN_CANCELACION, puede_cancelar_cliente, puede_marcar_inasistencia
from citas.resenas import registrar_resena
from citas.paginacion import paginar
from clientes.models import Cliente
from inventario.models import Producto
from googlecalendar.models import CuentaGoogle
from inventario.utils import registrar_movimiento
from clientes.verificacion import enviar_correo_confirmacion, leer_token
from notificaciones.models import SuscripcionTurno
from notificaciones.utils import notificar, usuario_de_barbero


class CorreoNoEntregado(Exception):
    """El correo de confirmación no se pudo entregar en esa dirección."""
    pass


@login_required(login_url='login')
def panel_cliente(request):
    cliente, _ = Cliente.objects.get_or_create(
        user=request.user,
        defaults={
            "nombre": f"{request.user.first_name} {request.user.last_name}".strip() or request.user.username,
            "email": request.user.email,
            "telefono": "",
            "cedula": None,
        }
    )

    proximos = Cita.objects.filter(
        cliente=cliente,
        estado__in=["Pendiente", "Confirmada"]
    ).order_by("fecha", "hora")

    historial = Cita.objects.filter(
        cliente=cliente,
        estado__in=["Finalizada", "Cancelada", "NoAsistio"],
        historial_archivado=False
    ).select_related("resena", "servicio", "barbero").order_by("-fecha", "-hora")

    # Citas finalizadas que el cliente aún no ha calificado (es opcional).
    por_calificar = list(
        Cita.objects.filter(
            cliente=cliente, estado="Finalizada",
            historial_archivado=False, resena__isnull=True,
        ).select_related("servicio", "barbero").order_by("-fecha", "-hora")[:3]
    )

    # Cada cita próxima sabe si todavía se puede cancelar (≥ 24 h).
    proximos = list(proximos)
    for c in proximos:
        c.se_puede_cancelar = puede_cancelar_cliente(c)
        c.puede_reportar = puede_marcar_inasistencia(c)

    barberos = Barbero.objects.filter(activo=True, es_barbero=True)
    servicios = Servicio.objects.all()
    productos = Producto.objects.all()

    # ✅ IMPORTANTE: list(...) para que json_script pueda serializarlo.
    # Un QuerySet no es serializable a JSON directamente; una lista de
    # diccionarios sí.
    suscripciones_turnos = list(
        SuscripcionTurno.objects.filter(
            usuario=request.user
        ).values("barbero_id", "fecha", "hora")
    )

    return render(request, "dashboard_cliente.html", {
        "nombre": cliente.nombre,
        "proximos": proximos,
        "por_calificar": por_calificar,
        "horas_cancelacion": HORAS_MIN_CANCELACION,
        "historial": paginar(historial, request, parametro="pagina_historial"),
        "barberos": barberos,
        "servicios": servicios,
        "productos": productos,
        "cliente": cliente,
        "notificaciones_no_leidas": request.user.notificaciones.filter(leida=False).count(),
        "suscripciones_turnos": suscripciones_turnos,
        # Antes solo el admin y el barbero podían conectar su Google
        # Calendar; el cliente no tenía ni el botón. Por eso sus citas
        # nunca le llegaban a SU calendario (sí al del barbero/admin).
        "cuenta_google": CuentaGoogle.objects.filter(usuario=request.user).first(),
    })


@login_required(login_url='login')
def vaciar_historial_cliente(request):
    if request.method == "POST":
        cliente = get_object_or_404(Cliente, user=request.user)
        
        
        citas_archivadas = Cita.objects.filter(
            cliente=cliente,
            estado__in=["Finalizada", "Cancelada", "NoAsistio"],
            historial_archivado=False
        ).update(historial_archivado=True)
        
        
        if citas_archivadas > 0:
            messages.success(
                request, 
                "✅ Tu historial de citas finalizadas y canceladas ha sido vaciado correctamente."
            )
        else:
            messages.warning(
                request, 
                "⚠️ No tienes citas finalizadas ni canceladas para archivar en tu historial. "
                "Las citas pendientes o confirmadas no pueden ser vaciadas."
            )
            
    return redirect("panel_cliente")


@login_required(login_url='login')
def editar_perfil(request):
    cliente = get_object_or_404(Cliente, user=request.user)

    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        apellido = request.POST.get('apellido', '').strip()
        cedula = request.POST.get('cedula', '').strip()
        telefono = request.POST.get('telefono', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password')
        confirm_password = request.POST.get('confirm_password')
        foto_perfil = request.FILES.get('foto_perfil')
        quitar_foto = request.POST.get('quitar_foto') == '1'

        for valor, etiqueta in (
            (nombre, 'tu nombre'), (apellido, 'tu apellido'),
            (cedula, 'tu cédula'), (email, 'tu correo electrónico'),
        ):
            if not valor:
                messages.error(request, f'❌ Debes escribir {etiqueta}.')
                return redirect('editar_perfil')

        try:
            validate_email(email)
        except ValidationError:
            messages.error(request, f'❌ "{email}" no es un correo electrónico válido.')
            return redirect('editar_perfil')

        if email != request.user.email and User.objects.filter(email=email).exists():
            messages.error(request, '❌ Este correo electrónico ya está registrado.')
            return redirect('editar_perfil')

        if cedula and cedula != cliente.cedula and Cliente.objects.filter(cedula=cedula).exists():
            messages.error(request, '❌ Esta cédula ya está registrada.')
            return redirect('editar_perfil')

        try:
            with transaction.atomic():
                user = request.user
                user.first_name = nombre
                user.last_name = apellido
                user.email = email
                user.username = email

                if password:
                    if password != confirm_password:
                        messages.error(request, '❌ Las contraseñas no coinciden.')
                        return redirect('editar_perfil')

                    if len(password) < 6:
                        messages.error(request, '❌ La contraseña debe tener al menos 6 caracteres.')
                        return redirect('editar_perfil')

                    user.set_password(password)
                    update_session_auth_hash(request, user)

                user.save()

                cliente.nombre = f"{nombre} {apellido}".strip()
                cliente.cedula = cedula
                cliente.telefono = telefono
                cliente.email = email

                if quitar_foto and cliente.foto_perfil:
                    cliente.foto_perfil.delete(save=False)
                    cliente.foto_perfil = None
                elif foto_perfil:
                    cliente.foto_perfil = foto_perfil

                cliente.save()

                # Actualizar también los datos si el usuario es un barbero registrado
                Barbero.objects.filter(email=request.user.email).update(
                    nombre=f"{nombre} {apellido}".strip(),
                    cedula=cedula,
                    telefono=telefono,
                    email=email
                )

            messages.success(request, '✅ Perfil actualizado exitosamente.')
            return redirect('panel_cliente')

        except IntegrityError:
            messages.error(
                request,
                '❌ Esa cédula ya está registrada por otra cuenta.'
            )
            return redirect('editar_perfil')

        except Exception:
            messages.error(request, '❌ No se pudo actualizar el perfil. Intentá de nuevo.')
            return redirect('editar_perfil')

    return render(request, 'editar_perfil.html', {'cliente': cliente, 'es_barbero': Barbero.objects.filter(email__iexact=request.user.email, es_barbero=True).exists()})


@login_required(login_url='login')
def agendar_cita(request):
    if request.method == "POST":
        analisis_ia = request.session.get("analisis_ia", {})
        adicionales = request.POST.getlist("adicionales")
        productos_seleccionados = request.POST.getlist("productos")

        adicionales_str = ", ".join(adicionales) if adicionales else "Ninguno"
        productos_str = ", ".join(productos_seleccionados) if productos_seleccionados else "Ninguno"

        # ============================================================
        # AUTOAI
        # Recuperamos el análisis que el cliente realizó anteriormente.
        # Si no existe, simplemente se guarda como un diccionario vacío.
        # ============================================================
        analisis_ia = request.session.get("analisis_ia", {})

        # Copiar explícitamente la conversación de AutoAI a la cita.
        # Esto evita depender de una mutación interna del diccionario de sesión.
        historial_chat = request.session.get("autoai_chat", [])
        if historial_chat:
            analisis_ia = dict(analisis_ia)
            analisis_ia["comentarios_cliente"] = list(historial_chat)

        try:
            cliente = Cliente.objects.get(user=request.user)

            barbero = Barbero.objects.get(
                id=request.POST.get("barbero"),
                activo=True,
                es_barbero=True
            )

            servicio = Servicio.objects.get(
                id=request.POST.get("servicio")
            )

            duracion_total = int(
                request.POST.get("duracion_total", 40)
            )

            fecha = request.POST.get("fecha")
            hora = request.POST.get("hora")

            hora_obj = datetime.strptime(
                hora,
                "%I:%M %p"
            ).time()

            hora_apertura = datetime.strptime(
                "08:00 AM",
                "%I:%M %p"
            ).time()

            hora_cierre = datetime.strptime(
                "05:15 PM",
                "%I:%M %p"
            ).time()

            if hora_obj < hora_apertura or hora_obj > hora_cierre:
                messages.error(
                    request,
                    "❌ Las citas solo pueden agendarse entre las 8:00 AM y las 5:15 PM."
                )
                return redirect("panel_cliente")

        except (
            Cliente.DoesNotExist,
            Barbero.DoesNotExist,
            Servicio.DoesNotExist,
            ValueError
        ):
            messages.error(
                request,
                "❌ Datos inválidos al agendar la cita."
            )
            return redirect("panel_cliente")

        fecha_obj = datetime.strptime(
            fecha,
            "%Y-%m-%d"
        ).date()

        # ============================================================
        # VALIDAR DÍA LABORAL DEL BARBERO
        # ============================================================

        if not barbero.es_dia_laboral(fecha_obj):
            messages.error(
                request,
                f"❌ {barbero.nombre} no trabaja en esa fecha."
            )
            return redirect("panel_cliente")

        if barbero.es_dia_descanso(fecha_obj):
            messages.error(
                request,
                f"❌ {barbero.nombre} tiene descanso en esa fecha."
            )
            return redirect("panel_cliente")

        # ============================================================
        # UN CLIENTE SOLO PUEDE TENER UNA CITA POR DÍA
        # ============================================================

        cita_existente = Cita.objects.filter(
            cliente=cliente,
            fecha=fecha,
            estado__in=["Pendiente", "Confirmada"]
        ).exists()

        if cita_existente:
            messages.error(
                request,
                "❌ Ya tienes una cita programada para este día."
            )
            return redirect("panel_cliente")

        # ============================================================
        # VALIDAR SOLAPAMIENTO DE HORARIOS
        # ============================================================

        inicio_nueva = datetime.strptime(
            hora,
            "%I:%M %p"
        )

        fin_nueva = inicio_nueva + timedelta(
            minutes=duracion_total
        )

        citas_barbero = Cita.objects.filter(
            barbero=barbero,
            fecha=fecha,
            estado__in=["Pendiente", "Confirmada"]
        )

        for cita in citas_barbero:
            inicio = datetime.strptime(
                cita.hora,
                "%I:%M %p"
            )

            fin = inicio + timedelta(
                minutes=cita.duracion_total
            )

            if inicio_nueva < fin and fin_nueva > inicio:
                messages.error(
                    request,
                    "❌ Ese horario se cruza con otra cita reservada."
                )
                return redirect("panel_cliente")

        # ============================================================
        # CREAR CITA
        # ============================================================

        try:
            with transaction.atomic():

                nueva_cita = Cita.objects.create(
                    cliente=cliente,
                    servicio=servicio,
                    barbero=barbero,
                    adicionales=adicionales_str,
                    productos=productos_str,
                    fecha=fecha,
                    hora=hora,
                    duracion_total=duracion_total,
                    estado="Pendiente",
                

                    # ================================================
                    # GUARDAR ANÁLISIS DE AUTOAI EN LA CITA
                    # ================================================
                    analisis_ia=analisis_ia,
                )

                # ====================================================
                # CUPÓN DE CORTE GRATIS (cobro $0)
                # ====================================================
                if request.POST.get("usar_cupon") == "1":
                    from .fidelidad import aplicar_cupon
                    if not aplicar_cupon(nueva_cita):
                        messages.warning(
                            request,
                            "No tienes cupones disponibles; la cita se cobrará normal."
                        )

                # ====================================================
                # DESCONTAR STOCK DE PRODUCTOS
                # ====================================================

                for nombre_producto in productos_seleccionados:

                    producto = Producto.objects.filter(
                        nombre=nombre_producto.strip()
                    ).first()

                    if producto and producto.stock_actual > 0:

                        try:
                            registrar_movimiento(
                                producto=producto,
                                tipo='SALIDA',
                                cantidad=1,
                                usuario=request.user,
                                nota=f'Uso en cita de {cliente.nombre}',
                            )

                        except ValueError:
                            pass

                # ====================================================
                # ELIMINAR SUSCRIPCIÓN AL TURNO
                # ====================================================

                SuscripcionTurno.objects.filter(
                    usuario=request.user,
                    barbero=barbero,
                    fecha=fecha_obj,
                    hora=hora,
                ).delete()
                # ==========================================
                # EL ANÁLISIS YA FUE ASOCIADO A LA CITA
                # ==========================================
                request.session.pop("analisis_ia", None)
                request.session.pop("autoai_chat", None)
                request.session.modified = True

                # ====================================================
                # NOTIFICAR AL BARBERO
                # ====================================================

                usuario_barbero = usuario_de_barbero(barbero)

                if usuario_barbero:

                    mensaje_barbero = (
                        f"🆕 Nueva cita: {cliente.nombre} "
                        f"el {fecha_obj.strftime('%d/%m/%Y')} "
                        f"a las {hora}. "
                        f"Servicio: {servicio.nombre}."
                    )

                    if nueva_cita.corte_gratis:
                        mensaje_barbero += (
                            " 🎟️ CUPÓN DE CORTE GRATIS: cobrar $0."
                        )

                    # Si existe análisis de AutoAI,
                    # se informa al barbero.
                    if analisis_ia:

                        mensaje_barbero += (
                            " El cliente realizó un análisis con AutoAI. "
                            "Puedes consultar el análisis en la cita."
                        )

                    notificar(
                        usuario_barbero,
                        mensaje_barbero,
                        cita=nueva_cita
                    )

            # ========================================================
            # LIMPIAR EL ANÁLISIS DE LA SESIÓN
            # ========================================================
            #
            # Esto evita que el mismo análisis se reutilice
            # accidentalmente para otra cita.
            # ========================================================

            request.session.pop(
                "analisis_ia",
                None
            )
            request.session.pop(
                "autoai_chat",
                None
            )

            request.session.modified = True

            messages.success(
                request,
                f"✅ Cita agendada exitosamente con {barbero.nombre}."
            )

            return redirect("panel_cliente")

        except ValidationError as e:

            messages.error(
                request,
                f"❌ {e.messages[0]}"
            )

            return redirect("panel_cliente")

        except IntegrityError:

            messages.error(
                request,
                "❌ Ese horario ya fue reservado."
            )

            return redirect("panel_cliente")

    return redirect("panel_cliente")


@login_required(login_url='login')
def cancelar_cita_cliente(request, id):
    # Asegura que el cliente solo pueda cancelar sus propias citas
    cita = get_object_or_404(Cita, id=id, cliente__user=request.user)

    if cita.estado not in ("Pendiente", "Confirmada"):
        return redirect("panel_cliente")

    if not puede_cancelar_cliente(cita):
        messages.error(
            request,
            f"❌ Solo puedes cancelar tu cita con al menos {HORAS_MIN_CANCELACION} horas "
            "(1 día) de antelación."
        )
        return redirect("panel_cliente")

    cita.estado = "Cancelada"
    cita.save()
    messages.success(request, "✅ Cita cancelada exitosamente.")

    return redirect("panel_cliente")


@login_required(login_url='login')
def calificar_cita(request, id):
    """El cliente califica (1 a 5 + comentario opcional) una cita finalizada."""
    cita = get_object_or_404(Cita, id=id, cliente__user=request.user)

    if request.method != "POST":
        return redirect("panel_cliente")

    try:
        puntuacion = int(request.POST.get("puntuacion", ""))
    except ValueError:
        puntuacion = 0

    if not 1 <= puntuacion <= 5:
        messages.error(request, "❌ Elige de 1 a 5 estrellas para calificar.")
        return redirect("panel_cliente")

    if cita.estado != "Finalizada":
        messages.error(request, "❌ Solo puedes calificar citas finalizadas.")
        return redirect("panel_cliente")

    if registrar_resena(cita, puntuacion, request.POST.get("comentario", "")) is None:
        messages.warning(request, "Esta cita ya fue calificada.")
    else:
        messages.success(request, "⭐ ¡Gracias por calificar tu servicio!")
    return redirect("panel_cliente")


@login_required(login_url='login')
def reportar_barbero_ausente(request, id):
    """
    El cliente avisa que su barbero no se presentó. No cambia la cita por sí
    solo (para evitar abusos): notifica al administrador, que la revisa y la
    marca. Si se confirma, el cliente recibe un cupón de corte gratis.
    """
    from citas.reglas import puede_marcar_inasistencia
    from notificaciones.utils import notificar_administradores

    cita = get_object_or_404(Cita, id=id, cliente__user=request.user)

    if request.method != "POST":
        return redirect("panel_cliente")

    if cita.estado not in ("Pendiente", "Confirmada") or not puede_marcar_inasistencia(cita):
        messages.error(request, "❌ Solo puedes reportar una cita cuya hora ya pasó y sigue sin cerrarse.")
        return redirect("panel_cliente")

    nombre_b = cita.barbero.nombre if cita.barbero else "el barbero"
    notificar_administradores(
        f"⚠️ {cita.cliente.nombre} reporta que {nombre_b} no asistió a su cita del "
        f"{cita.fecha.strftime('%d/%m/%Y')} a las {cita.hora}. Revisa la cita y, si es cierto, "
        "márcala como «Barbero no asistió».",
        cita=cita,
    )
    messages.success(request, "✅ Reporte enviado al administrador. Te avisaremos cuando lo revise.")
    return redirect("panel_cliente")


def registro(request):
    if request.method == "POST":
        nombre = request.POST.get("nombre", "").strip()
        apellido = request.POST.get("apellido", "").strip()
        cedula = request.POST.get("cedula", "").strip()
        telefono = request.POST.get("telefono", "").strip()
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password")
        confirm_password = request.POST.get("confirm_password")

        datos = {
            "nombre": nombre,
            "apellido": apellido,
            "cedula": cedula,
            "telefono": telefono,
            "email": email,
        }

        # ---- Campos obligatorios: cada uno muestra su propio aviso ----
        if not nombre:
            messages.error(request, "❌ Debes escribir tu nombre.")
            return render(request, "registro.html", datos)

        if not apellido:
            messages.error(request, "❌ Debes escribir tu apellido.")
            return render(request, "registro.html", datos)

        if not cedula:
            messages.error(request, "❌ Debes escribir tu cédula.")
            return render(request, "registro.html", datos)

        if not cedula.isdigit() or not (6 <= len(cedula) <= 10):
            messages.error(
                request,
                "❌ La cédula debe contener solo números (entre 6 y 10 dígitos)."
            )
            return render(request, "registro.html", datos)

        if not email:
            messages.error(request, "❌ Debes escribir tu correo electrónico.")
            return render(request, "registro.html", datos)

        if not password:
            messages.error(request, "❌ Debes escribir una contraseña.")
            return render(request, "registro.html", datos)

        if not confirm_password:
            messages.error(request, "❌ Debes confirmar tu contraseña.")
            return render(request, "registro.html", datos)

        if password != confirm_password:
            messages.error(request, "❌ Las contraseñas no coinciden.")
            return render(request, "registro.html", datos)

        if len(password or "") < 6:
            messages.error(request, "❌ La contraseña debe tener al menos 6 caracteres.")
            return render(request, "registro.html", datos)

        try:
            validate_email(email)
        except ValidationError:
            messages.error(
                request,
                '❌ "%s" no es un correo electrónico válido.' % email
            )
            return render(request, "registro.html", datos)

        if User.objects.filter(email__iexact=email).exists():
            messages.error(request, "❌ Este correo electrónico ya está registrado.")
            return render(request, "registro.html", datos)

        if Cliente.objects.filter(cedula=cedula).exists():
            messages.error(request, "❌ Esta cédula ya está registrada.")
            return render(request, "registro.html", datos)

        try:
            with transaction.atomic():
                # La cuenta nace DESACTIVADA. Solo se activa cuando la
                # persona abre el enlace que le llega a ese correo.
                user = User.objects.create_user(
                    username=email,
                    email=email,
                    password=password,
                    first_name=nombre,
                    last_name=apellido,
                    is_active=False,
                )

                Cliente.objects.create(
                    user=user,
                    nombre=f"{nombre} {apellido}".strip(),
                    cedula=cedula,
                    telefono=telefono,
                    email=email,
                    correo_confirmado=False,
                )

                enviado = enviar_correo_confirmacion(request, user)

                if not enviado:
                    raise CorreoNoEntregado(email)

            messages.success(
                request,
                "✅ Te enviamos un correo a %s. Abre el enlace que "
                "contiene para activar tu cuenta y poder iniciar sesión."
                % email
            )
            return redirect("login")

        except CorreoNoEntregado:
            messages.error(
                request,
                '❌ No pudimos enviar el correo de confirmación a "%s". '
                'Revisa la configuración SMTP y vuelve a intentarlo.' % email
            )
            return render(request, "registro.html", datos)

        except IntegrityError:
            # Pasa si dos envíos del formulario llegan casi al mismo
            # tiempo (doble clic, o el navegador reenvía el POST): la
            # comprobación de "¿ya existe este correo?" de arriba pasa
            # para los dos, y el segundo choca al guardar. Antes esto
            # se mostraba tal cual ("UNIQUE constraint failed..."), un
            # mensaje de base de datos que no le dice nada al usuario.
            messages.error(
                request,
                "❌ Ya existe una cuenta con ese correo o esa cédula. "
                "Si ya te registraste, iniciá sesión en vez de volver a "
                "hacerlo."
            )
            return render(request, "registro.html", datos)

        except Exception as e:
            messages.error(request, "❌ No se pudo crear la cuenta. Intentá de nuevo.")
            return render(request, "registro.html", datos)

    return render(request, "registro.html")


def confirmar_correo(request, token):
    """
    Activa la cuenta cuando la persona abre el enlace que le llegó.
    """
    uid = leer_token(token)

    if uid is None:
        messages.error(
            request,
            "❌ Ese enlace de confirmación no es válido o ya caducó. "
            "Regístrate de nuevo para recibir uno nuevo."
        )
        return redirect("registro")

    user = User.objects.filter(pk=uid).first()

    if user is None:
        messages.error(request, "❌ Esa cuenta ya no existe.")
        return redirect("registro")

    # La confirmación del enlace debe dejar los DOS estados sincronizados:
    # correo_confirmado=True e is_active=True. Esto evita que una cuenta
    # quede en un estado intermedio si fue creada por el administrador.
    cliente = Cliente.objects.filter(user=user).first()

    if cliente is not None and cliente.correo_confirmado and user.is_active:
        messages.info(request, "Tu cuenta ya estaba confirmada. Inicia sesión.")
        return redirect("login")

    user.is_active = True
    user.save(update_fields=["is_active"])

    if cliente is not None:
        cliente.correo_confirmado = True
        cliente.save(update_fields=["correo_confirmado"])

    messages.success(
        request,
        "✅ Correo confirmado correctamente. Tu cuenta ya está habilitada. Ya puedes iniciar sesión con tu correo y contraseña."
    )
    return redirect("login")


def reenviar_confirmacion(request):
    """
    Vuelve a mandar el correo de confirmación a una cuenta que aún no
    lo abrió. Pensada para el botón "Reenviar" que aparece en el login
    cuando alguien intenta entrar con una cuenta sin confirmar.
    """
    if request.method != "POST":
        return redirect("login")

    email = (request.POST.get("email") or "").strip()

    # Se responde igual exista o no la cuenta, para no revelar qué
    # correos están registrados.
    generico = (
        'Si "%s" tiene una cuenta pendiente de confirmar, te '
        'acabamos de reenviar el enlace.' % email
    )

    usuario = User.objects.filter(email__iexact=email, is_active=False).first()

    if usuario is not None and usuario.last_login is None:
        if enviar_correo_confirmacion(request, usuario):
            messages.success(request, "✅ " + generico)
        else:
            messages.error(
                request,
                '❌ No pudimos enviar el correo a "%s". Revisa la configuración SMTP.' % email
            )
    else:
        messages.info(request, generico)

    return redirect("login")


def logout_view(request):
    logout(request)
    messages.info(request, "Sesión cerrada exitosamente.")
    return redirect("login")


@login_required(login_url='login')
def eliminar_cuenta(request):
    if request.method == "POST":
        usuario = request.user
        # Una cuenta con perfil de barbero no puede autoeliminarse desde
        # la pantalla compartida de perfil de cliente.
        if Barbero.objects.filter(email__iexact=usuario.email, es_barbero=True).exists():
            messages.error(request, 'Los barberos no pueden eliminar su cuenta desde el perfil. Solicita el cambio a administración.')
            return redirect('barberos:editar_perfil_barbero')
        usuario.delete()
        return redirect("cuenta_eliminada")

    return redirect("panel_cliente")


def cuenta_eliminada(request):
    return render(request, "cuenta_eliminada.html")


@login_required(login_url="login")
def horarios_disponibles(request):
    """Devuelve todos los bloques de horario, indicando cuáles están libres."""
    fecha = request.GET.get("fecha")
    barbero_id = request.GET.get("barbero")
    adicionales = request.GET.getlist("adicionales")

    if not fecha or not barbero_id:
        return JsonResponse([], safe=False)

    try:
        fecha_obj = datetime.strptime(fecha, "%Y-%m-%d").date()
    except ValueError:
        return JsonResponse([], safe=False)

    barbero = get_object_or_404(Barbero, id=barbero_id, activo=True, es_barbero=True)

    try:
        duracion = int(request.GET.get("duracion_total"))
    except (TypeError, ValueError):
        duracion = 40   # 👈 CAMBIO: antes 35
        if "Arreglo de barba" in adicionales:
            duracion += 5
        if "Cejas" in adicionales:
            duracion += 5
        if "Diseño y líneas" in adicionales:
            duracion += 5

    if not barbero.es_dia_laboral(fecha_obj) or barbero.es_dia_descanso(fecha_obj):
        return JsonResponse([], safe=False)

    import datetime as dt
    from django.utils import timezone

    inicio = dt.datetime.combine(fecha_obj, barbero.jornada_inicio)
    fin = dt.datetime.combine(fecha_obj, barbero.jornada_fin)

    citas = list(Cita.objects.filter(
        barbero=barbero,
        fecha=fecha_obj,
        estado__in=["Pendiente", "Confirmada"],
    ))

    ahora = timezone.localtime()
    resultados = []

    while inicio + dt.timedelta(minutes=duracion) <= fin:
        fin_nueva = inicio + dt.timedelta(minutes=duracion)
        disponible = True

        # Los horarios que ya pasaron hoy tampoco se pueden reservar.
        if fecha_obj == ahora.date() and inicio.time() <= ahora.time():
            disponible = False

        for cita in citas:
            try:
                inicio_cita = dt.datetime.combine(
                    fecha_obj,
                    dt.datetime.strptime(cita.hora, "%I:%M %p").time(),
                )
            except (TypeError, ValueError):
                continue

            # 👈 CAMBIO: antes 35
            fin_cita = inicio_cita + dt.timedelta(minutes=(cita.duracion_total or 40))

            if inicio < fin_cita and fin_nueva > inicio_cita:
                disponible = False
                break

        resultados.append({
            "hora": inicio.strftime("%I:%M %p"),
            "disponible": disponible,
        })
        # Cada opción representa el inicio de una cita. Avanzamos exactamente
        # la duración seleccionada para no marcar el siguiente horario como
        # ocupado cuando una cita dura más de 40 minutos por adicionales.
        inicio += dt.timedelta(minutes=duracion)

    return JsonResponse(resultados, safe=False) 