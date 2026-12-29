import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


ROLE_GUARD = """
CREATE OR REPLACE FUNCTION bank_task_owner_role_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.role IS DISTINCT FROM 'teacher'
       AND (EXISTS (SELECT 1 FROM bank_task WHERE owner_id = OLD.id)
            OR EXISTS (SELECT 1 FROM bank_template WHERE owner_id = OLD.id)) THEN
        RAISE EXCEPTION 'Нельзя менять роль владельца учебных материалов.'
            USING ERRCODE = '23514',
                  CONSTRAINT = 'bank_task_owner_role_guard';
    END IF;
    RETURN NEW;
END;
$$;
"""

TASK_ONLY_ROLE_GUARD = """
CREATE OR REPLACE FUNCTION bank_task_owner_role_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.role IS DISTINCT FROM 'teacher'
       AND EXISTS (SELECT 1 FROM bank_task WHERE owner_id = OLD.id) THEN
        RAISE EXCEPTION 'Нельзя менять роль владельца учебных материалов.'
            USING ERRCODE = '23514',
                  CONSTRAINT = 'bank_task_owner_role_guard';
    END IF;
    RETURN NEW;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("bank", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Template",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.TextField(verbose_name="название")),
                ("description", models.TextField(blank=True, verbose_name="описание")),
                ("direction", models.CharField(
                    choices=[("oge", "ОГЭ"), ("ege", "ЕГЭ")], max_length=3, verbose_name="направление",
                )),
                ("kind", models.CharField(
                    choices=[
                        ("thematic", "Тематическая работа"), ("revision", "Повторение"),
                        ("exam_variant", "Экзаменационный вариант"), ("mixed", "Смешанная работа"),
                    ],
                    max_length=16,
                    verbose_name="вид работы",
                )),
                ("owner", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="owned_templates", to=settings.AUTH_USER_MODEL, verbose_name="владелец",
                )),
            ],
            options={"base_manager_name": "objects"},
        ),
        migrations.CreateModel(
            name="TemplateItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("position", models.IntegerField(verbose_name="позиция")),
                ("task", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="template_items",
                    to="bank.task", verbose_name="задание",
                )),
                ("template", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="items",
                    to="bank.template", verbose_name="шаблон",
                )),
            ],
            options={
                "base_manager_name": "objects",
                "constraints": [
                    models.UniqueConstraint(fields=["template", "task"], name="bank_templateitem_unique_task"),
                    models.UniqueConstraint(fields=["template", "position"], name="bank_templateitem_unique_position"),
                    models.CheckConstraint(
                        condition=models.Q(position__gte=1), name="bank_templateitem_position_positive",
                    ),
                ],
            },
        ),
        migrations.RunSQL(ROLE_GUARD, reverse_sql=TASK_ONLY_ROLE_GUARD),
    ]
