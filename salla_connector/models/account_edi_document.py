import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class AccountEdiDocument(models.Model):
    _inherit = "account.edi.document"

    @api.model
    def _process_job(self, job):
        """Wake the Salla upload cron as soon as ZATCA accepts a Salla invoice / credit
        note, instead of waiting for the upload's 10-min recheck or the cron's 30-min
        slot (S02922: accepted 14:40, uploaded 15:12).

        _process_job is the one place every EDI path goes through: the EDI cron, the
        invoice's "Process now" and "Retry" buttons and Send & Print all reach it via
        _process_documents_web_services, posting via _process_documents_no_web_services.
        Hooked here and not on write(): runs once per job, after the job's own
        post-processing, and before _process_documents_web_services commits that job,
        so the wake-up is committed together with the acceptance it reacts to."""
        res = super()._process_job(job)
        self._salla_wake_upload(job.get("documents"))
        return res

    @api.model
    def _salla_wake_upload(self, documents):
        """Move the pending Salla uploads of the documents ZATCA just accepted to now
        and trigger the upload cron once. Nothing of ours raises (the EDI result must
        stand whatever happens here); only the EDI job's own flush errors propagate, as
        they would at its commit. Calls no API: the cron is the only uploader."""
        # Outside the try on purpose: savepoint() would flush the EDI job's own pending
        # writes (e.g. the journal's ZATCA submission hash, which EDI does not lock) and
        # the except below would swallow their errors, leaving an aborted transaction
        # that the job's commit silently rolls back (acceptance lost, gap in the ZATCA
        # chain). Flushed here they raise, or get retried, exactly as at that commit; it
        # is the same flush the commit does a moment later, and nothing is pending for
        # the filter's reads to flush inside the try.
        self.env.cr.flush()
        try:
            # Cheap read-only filter first: every EDI job of the database passes here.
            # A document still "sent" after a job was just accepted (a cancel job ends
            # "cancelled" or stays "to_cancel"); accepted with warnings is "sent" too.
            moves = (documents or self.browse()).sudo().filtered(
                lambda d: d.state == "sent").move_id.filtered(
                lambda m: m.move_type in ("out_invoice", "out_refund")
                and m.salla_upload_state == "pending")
            if not moves:
                return
            now = fields.Datetime.now()
            with self.env.cr.savepoint():
                # Never later: a move already due keeps its place in the cron's queue.
                moves.filtered(
                    lambda m: not m.salla_upload_next_try or m.salla_upload_next_try > now
                ).write({"salla_upload_next_try": now})
                cron = self.env.ref("salla_connector.ir_cron_salla_invoices",
                                    raise_if_not_found=False)
                if cron:
                    cron.sudo()._trigger()
        except Exception:
            _logger.warning("Salla: upload not woken after ZATCA acceptance; the upload "
                            "cron's recheck takes it", exc_info=True)
