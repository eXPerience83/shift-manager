"""Run approved visit privacy operations from restricted operator access."""

from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from shift_manager.accounts.models import Organization
from shift_manager.queue import privacy_journal, retention


class Command(BaseCommand):
    help = "Preview visit expiry, apply approved privacy operations, or replay a privacy journal."

    def add_arguments(self, parser):
        verbs = parser.add_subparsers(dest="action", required=True)
        verbs.add_parser("initialize-journal")
        verbs.add_parser("journal-status")
        verbs.add_parser("replay").add_argument("--expected-revision", required=True, type=int)
        expire = verbs.add_parser("expire")
        expire.add_argument("organization", type=int)
        expire.add_argument("--apply", action="store_true")
        expire.add_argument("--expected-months", type=int)
        expire.add_argument("--cutoff")
        for action in ("restrict", "block", "erase"):
            operation = verbs.add_parser(action)
            operation.add_argument("organization", type=int)
            operation.add_argument("entry", type=int)

    def handle(self, *args, **options):
        action = options["action"]
        try:
            if action == "initialize-journal":
                privacy_journal.initialize()
                self.stdout.write("Initialized the independent privacy journal.")
            elif action == "journal-status":
                with privacy_journal.journal() as db:
                    self.stdout.write(
                        f"Current privacy journal revision: {privacy_journal.head(db)[1]}."
                    )
            elif action == "replay":
                revision = retention.replay(options["expected_revision"])
                self.stdout.write(f"Applied privacy journal through revision {revision}.")
            else:
                organization = Organization.objects.get(pk=options["organization"])
                if action == "expire":
                    apply = options["apply"]
                    cutoff = self._cutoff(options["cutoff"])
                    if apply and cutoff is None:
                        raise CommandError(
                            "Use --cutoff from the reviewed preview to apply expiry."
                        )
                    months, cutoff, count = retention.expire(
                        organization,
                        apply=apply,
                        expected_months=options["expected_months"],
                        cutoff=cutoff,
                    )
                    self.stdout.write(
                        f"{'Applied' if apply else 'Preview'}: organization={organization.pk} "
                        f"months={months} cutoff={cutoff.isoformat()} count={count}"
                    )
                else:
                    outcome = retention.protect(organization, options["entry"], action)
                    self.stdout.write(f"{action}: {outcome}")
        except Organization.DoesNotExist as error:
            raise CommandError("No matching organization.") from error
        except privacy_journal.JournalError as error:
            raise CommandError(str(error)) from error

    @staticmethod
    def _cutoff(value):
        if value is None:
            return None
        try:
            cutoff = parse_datetime(value)
        except ValueError:
            cutoff = None
        if cutoff is None:
            raise CommandError("Enter an ISO-8601 cutoff from the preview.")
        return cutoff
