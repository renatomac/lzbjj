from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('crm', '0038_manual_membership_payments')]
    operations = [migrations.AddField(
        model_name='member', name='profile_photo_key',
        field=models.CharField(max_length=255, blank=True, default=''),
    )]
