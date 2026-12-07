from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("payments", "0004_paymentoperation_completed_at")]
    operations = [migrations.AlterField(
        model_name="recurringagreement", name="source_attempt",
        field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                related_name="recurring_agreements", to="payments.paymentattempt"),
    )]
