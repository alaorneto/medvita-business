from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('med_prescription', '0010_record_infrastructure'),
    ]

    operations = [
        migrations.AddField(
            model_name='prescription',
            name='encounter_id',
            field=models.UUIDField(blank=True, null=True),
        ),
    ]
