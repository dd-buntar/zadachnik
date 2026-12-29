import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("work", "0001_initial"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="operation",
            name="work_operation_kind_valid",
        ),
        migrations.AlterField(
            model_name="operation",
            name="kind",
            field=models.TextField(choices=[("issue", "Выдача"), ("check_answer", "Проверка ответа")]),
        ),
        migrations.AddConstraint(
            model_name="operation",
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=["issue", "check_answer"]),
                name="work_operation_kind_valid",
            ),
        ),
        migrations.CreateModel(
            name="Attempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ordinal", models.IntegerField()),
                ("correct", models.BooleanField()),
                ("answer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="work.answer")),
                ("operation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="work.operation")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("answer", "ordinal"), name="work_attempt_unique_ordinal"),
                    models.UniqueConstraint(fields=("answer", "operation"), name="work_attempt_unique_operation"),
                    models.CheckConstraint(
                        condition=models.Q(ordinal__gte=1), name="work_attempt_ordinal_positive",
                    ),
                ],
            },
        ),
    ]
