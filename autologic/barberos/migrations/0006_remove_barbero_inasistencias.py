from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("barberos", "0005_barbero_inasistencias"),
    ]

    operations = [
        migrations.RemoveField(model_name="barbero", name="inasistencias"),
    ]
