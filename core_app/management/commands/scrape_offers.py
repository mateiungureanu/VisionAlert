import logging
import time

from django.core.management.base import BaseCommand, CommandError

from core_app.scraping.pipeline import run_pipeline
from core_app.scraping.scrapers.cinemacity import LMStudioUnavailableError


class Command(BaseCommand):
    help = "Ruleaza manual sau automat periodic scraping-ul de oferte"

    def add_arguments(self, parser):
        parser.add_argument(
            "--email-backend",
            choices=("console", "configured"),
            default="console",
            help=(
                "Email delivery backend: print messages in this console by default, "
                "or use EMAIL_BACKEND from settings with 'configured'."
            ),
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=0,
            help=(
                "Interval in minutes for continuous automatic scanning "
                "(0 runs once; >0 repeats automatically every N minutes)."
            ),
        )
        parser.add_argument(
            "--max-runs",
            type=int,
            default=0,
            help="Maximum number of scheduled runs when --interval is set (0 = infinite).",
        )

    def handle(self, *args, **options):
        interval = options.get("interval", 0)
        max_runs = options.get("max_runs", 0)
        if interval < 0:
            raise CommandError("--interval must be 0 or a positive integer.")
        if max_runs < 0:
            raise CommandError("--max-runs must be 0 or a positive integer.")

        logger = logging.getLogger("core_app.scraping")
        handler = logging.StreamHandler(self.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
        )
        previous_level = logger.level
        previous_propagate = logger.propagate
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)

        email_backend = (
            "django.core.mail.backends.console.EmailBackend"
            if options["email_backend"] == "console"
            else None
        )

        runs_completed = 0
        try:
            while True:
                try:
                    summary = run_pipeline(email_backend=email_backend)
                except LMStudioUnavailableError as error:
                    raise CommandError(str(error)) from error

                runs_completed += 1
                self.stdout.write(self.style.SUCCESS(str(summary)))

                if interval == 0 or (max_runs > 0 and runs_completed >= max_runs):
                    break

                logger.info(
                    "Automatic scanner waiting %d minutes until next run",
                    interval,
                )
                time.sleep(interval * 60)
        finally:
            logger.removeHandler(handler)
            handler.close()
            logger.setLevel(previous_level)
            logger.propagate = previous_propagate