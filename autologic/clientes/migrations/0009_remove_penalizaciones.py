from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("clientes", "0008_cliente_inasistencias_cliente_penalizado_hasta"),
    ]

    operations = [
        migrations.RemoveField(model_name="cliente", name="inasistencias"),
        migrations.RemoveField(model_name="cliente", name="penalizado_hasta"),
    ]
