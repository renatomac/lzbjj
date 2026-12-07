from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0005_recurringagreement_source_attempt")]
    operations = [migrations.AddField(model_name="invoice", name="enrollment_amount",
        field=models.DecimalField(max_digits=10, decimal_places=2, default=0))]
