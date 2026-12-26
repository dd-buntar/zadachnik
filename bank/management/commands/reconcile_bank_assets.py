from django.core.management.base import BaseCommand

from bank.asset_files import reconcile_files


class Command(BaseCommand):
    help = "Показать файлы банка без Asset. Удалять только с --delete."

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="Удалить после повторной проверки.")

    def handle(self, *args, **options):
        delete = options["delete"]
        label = "Удалён" if delete else "Кандидат"
        for key in reconcile_files(delete=delete):
            self.stdout.write(f"{label}: {key}")
