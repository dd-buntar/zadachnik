from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("work", "0003_draft_operation")]

    operations = [
        migrations.RemoveConstraint(model_name="operation", name="work_operation_kind_valid"),
        migrations.AlterField(
            model_name="operation",
            name="kind",
            field=models.TextField(choices=[
                ("issue", "Выдача"), ("check_answer", "Проверка ответа"),
                ("save_draft", "Сохранение черновика"), ("change_deadline", "Изменение срока"),
            ]),
        ),
        migrations.AddConstraint(
            model_name="operation",
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=["issue", "check_answer", "save_draft", "change_deadline"]),
                name="work_operation_kind_valid",
            ),
        ),
    ]
