from django.core.management.base import BaseCommand

from workshop.demo import reset_demo_data


class Command(BaseCommand):
    help = "Delete every vehicle, part and work order, then reseed the demo data. Keeps accounts."

    def handle(self, *args, **options):
        reset_demo_data()
        self.stdout.write(self.style.SUCCESS("Demo data reset."))
