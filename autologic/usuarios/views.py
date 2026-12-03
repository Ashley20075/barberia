from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.models import User
from barberos.models import Barbero
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from clientes.models import Cliente
from administracion.models import Sitio

def login_view(request):
    if request.method == 'POST':
        email = (request.POST.get('email') or '').strip()
        password = request.POST.get('password') or ''

        # Los datos ya escritos se devuelven SIEMPRE a la plantilla, para que
        # el formulario no se vacíe cuando hay un error de validación.
        datos = {'email': email, 'sitio': Sitio.obtener()}

        # ---- 1. El correo no puede venir vacío ----
        if not email:
            messages.error(request, '❌ Debes escribir tu correo electrónico.')
            return render(request, 'login.html', datos)

        # ---- 2. El correo debe tener un formato válido ----
        try:
            validate_email(email)
        except ValidationError:
            messages.error(
                request,
                '❌ "%s" no es un correo electrónico válido. '
                'Revisa que esté bien escrito (ejemplo: nombre@correo.com).' % email
            )
            return render(request, 'login.html', datos)

        if not password:
            messages.error(request, '❌ Debes escribir tu contraseña.')
            return render(request, 'login.html', datos)

        # ---- 3. El correo debe existir realmente en la base de datos ----
        # Se busca sin distinguir mayúsculas/minúsculas: "Ana@Mail.com" y
        # "ana@mail.com" son la misma cuenta.
        usuario = User.objects.filter(email__iexact=email).first()

        if usuario is None:
            messages.error(
                request,
                '❌ No existe ninguna cuenta registrada con el correo "%s". '
                'Verifica que esté bien escrito o regístrate.' % email
            )
            return render(request, 'login.html', datos)

        # La confirmación del correo es la fuente de verdad para las cuentas
        # creadas desde el registro o por el administrador. No usamos
        # last_login para distinguir estados porque una cuenta recién
        # confirmada todavía no ha iniciado sesión y last_login seguirá en None.
        cliente = Cliente.objects.filter(user=usuario).first()
        if not usuario.is_active:
            if cliente is not None and not cliente.correo_confirmado:
                messages.error(
                    request,
                    '❌ Todavía no has confirmado tu correo. Revisa la bandeja '
                    'de "%s" (y la carpeta de spam) o pide que te lo '
                    'reenviemos.' % email
                )
                datos['mostrar_reenvio'] = True
            else:
                messages.error(
                    request,
                    '❌ Esta cuenta está desactivada. Comunícate con la barbería.'
                )
            return render(request, 'login.html', datos)

        # Resolver primero el perfil de barbero. Al convertir una cuenta de
        # cliente en barbero puede quedar un Cliente asociado sin verificar;
        # ese estado no debe hacer que el barbero sea tratado como cliente.
        perfil_barbero = Barbero.objects.filter(email__iexact=usuario.email, es_barbero=True).first()
        if perfil_barbero is not None and not perfil_barbero.activo:
            messages.error(request, 'Tu perfil de barbero está desactivado. Comunícate con la administración.')
            return render(request, 'login.html', datos)

        # La verificación de correo aplica a cuentas que siguen siendo clientes.
        if perfil_barbero is None and cliente is not None and not cliente.correo_confirmado:
            messages.error(
                request,
                '❌ Todavía no has confirmado tu correo. Revisa tu bandeja y abre '
                'el enlace de confirmación.'
            )
            datos['mostrar_reenvio'] = True
            return render(request, 'login.html', datos)

        # Esta cuenta se creó con "Continuar con Google" y nunca tuvo
        # contraseña propia (a propósito, por seguridad). Si intenta
        # entrar aquí con contraseña, avisamos claramente en vez de
        # mostrar un genérico "credenciales inválidas" confuso.
        if not usuario.has_usable_password():
            messages.error(
                request,
                'Esta cuenta se creó con Google. Usa el botón "Continuar con Google" '
                'para iniciar sesión, o entra a tu perfil una vez logueado para crear '
                'una contraseña propia.'
            )
            return render(request, 'login.html', datos)

        # ---- 4. El correo existe: ahora sí se valida la contraseña ----
        # Validamos directamente contra el usuario encontrado por correo.
        # Así no dependemos de que el username coincida exactamente con el
        # correo ni de un backend de autenticación personalizado.
        if not usuario.check_password(password):
            messages.error(
                request,
                '❌ La contraseña es incorrecta. Inténtalo de nuevo o usa '
                '"¿Olvidaste tu contraseña?".'
            )
            return render(request, 'login.html', datos)

        login(request, usuario)
        user = usuario

        # SUPERUSUARIO → Admin
        if user.is_superuser:
            return redirect('administracion:panel_admin')

        # BARBERO (por email en modelo Barbero)
        if perfil_barbero is not None and perfil_barbero.activo:
            return redirect('barberos:panel_barbero')

        # CLIENTE (por defecto)
        return redirect('panel_cliente')

    return render(request, 'login.html', {'sitio': Sitio.obtener()})

def logout_view(request):
    logout(request)
    messages.info(request, 'Sesión cerrada exitosamente')
    return redirect('login')

def registro_view(request):
    return redirect('registro')

def recuperar_contrasena(request):
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip()
        cedula = (request.POST.get("cedula") or "").strip()

        # Se devuelven los datos escritos para no vaciar el formulario.
        datos = {"email": email, "cedula": cedula}

        if not email:
            messages.error(request, "❌ Debes escribir tu correo electrónico.")
            return render(request, "recuperar_contrasena.html", datos)

        if not cedula:
            messages.error(request, "❌ Debes escribir tu cédula.")
            return render(request, "recuperar_contrasena.html", datos)

        try:
            validate_email(email)
        except ValidationError:
            messages.error(request, "❌ Ese correo no tiene un formato válido.")
            return render(request, "recuperar_contrasena.html", datos)

        user = User.objects.filter(email__iexact=email).first()

        if user is None:
            messages.error(
                request,
                '❌ No existe ninguna cuenta registrada con el correo "%s".' % email
            )
            return render(request, "recuperar_contrasena.html", datos)

        cliente = Cliente.objects.filter(
            user=user,
            cedula=cedula
        ).first()

        barbero = Barbero.objects.filter(
            email__iexact=email,
            cedula=cedula,
            activo=True,
            es_barbero=True
        ).first()

        if not cliente and not barbero:
            messages.error(
                request,
                "❌ La cédula no coincide con la registrada para ese correo."
            )
            return render(request, "recuperar_contrasena.html", datos)

        request.session["recuperar_usuario"] = user.id

        return redirect("cambiar_contrasena")

    return render(request, "recuperar_contrasena.html")


def cambiar_contrasena(request):
    usuario_id = request.session.get("recuperar_usuario")

    if not usuario_id:
        return redirect("recuperar_contrasena")

    if request.method == "POST":
        password = request.POST.get("password") or ""
        confirm_password = request.POST.get("confirm_password") or ""

        if not password or not confirm_password:
            messages.error(request, "❌ Debes escribir y confirmar la nueva contraseña.")
            return render(request, "cambiar_contrasena.html")

        if password != confirm_password:
            messages.error(request, "Las contraseñas no coinciden.")
            return render(request, "cambiar_contrasena.html")

        if len(password) < 6:
            messages.error(request, "La contraseña debe tener al menos 6 caracteres.")
            return render(request, "cambiar_contrasena.html")

        user = User.objects.get(id=usuario_id)
        user.set_password(password)
        user.save()

        del request.session["recuperar_usuario"]

        messages.success(request, "Contraseña actualizada correctamente.")
        return redirect("login")

    return render(request, "cambiar_contrasena.html")