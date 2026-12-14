# -*- coding: utf-8 -*-
import logging
import threading

from odoo import api, fields, models

from . import latin_logic as logic

_logger = logging.getLogger(__name__)

PARAM = "wayakit_name_latin.%s"
# Beta header of server-side refusal fallback; "default" lets Anthropic pick the
# fallback model per refusal category (Claude Haiku 5.5: the refusal simply stands).
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ResPartner(models.Model):
    _inherit = "res.partner"

    name_latin = fields.Char(
        string="Name (Latin letters)", copy=False,
        help="The contact's name written in Latin letters, for B2C packing. Filled by a "
             "scheduled action with the Claude API when the name is in Arabic. A value "
             "typed by hand is never overwritten; clear it to have it generated again.")
    name_latin_manual = fields.Boolean(
        string="Latin name typed by hand", copy=False, readonly=True,
        help="Set when someone typed or corrected the Latin name: the scheduled action "
             "leaves it alone.")
    name_latin_attempts = fields.Integer(
        string="Latin name attempts", copy=False, readonly=True,
        help="Failed attempts of the scheduled action for this name (bad answer or "
             "refusal). It stops trying after the limit in wayakit_name_latin.max_attempts; "
             "editing the name resets it.")

    # ------------------------------------------------------------------ manual wins
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get("name_latin_auto"):
            for vals in vals_list:
                if "name_latin" in vals:
                    latin = logic.clean_name(vals["name_latin"])
                    vals["name_latin"] = latin or False
                    vals["name_latin_manual"] = bool(latin)
        return super().create(vals_list)

    def write(self, vals):
        if self.env.context.get("name_latin_auto"):
            return super().write(vals)
        if "name_latin" in vals:
            # A person (form, import, related field on the order) wrote it: that value
            # wins from now on. Clearing it hands the contact back to the scheduled action.
            vals = dict(vals)
            latin = logic.clean_name(vals["name_latin"])
            vals["name_latin"] = latin or False
            vals["name_latin_manual"] = bool(latin)
            vals["name_latin_attempts"] = 0
            return super().write(vals)
        if "name" in vals:
            # Name changed: an automatic Latin name (or the failure count) belongs to the
            # OLD name, so it is dropped and the scheduled action starts over. A hand-typed
            # one stays.
            new = logic.clean_name(vals["name"])
            stale = self.filtered(lambda p: not p.name_latin_manual
                                  and (p.name_latin or p.name_latin_attempts)
                                  and logic.clean_name(p.name) != new)
            res = super().write(vals)
            if stale:
                super(ResPartner, stale).write({"name_latin": False, "name_latin_attempts": 0})
            if logic.has_arabic(new):
                self._name_latin_trigger()
            return res
        return super().write(vals)

    # ------------------------------------------------------------------ config
    @api.model
    def _name_latin_config(self):
        get = self.env["ir.config_parameter"].sudo().get_param
        d = logic.DEFAULTS
        return {
            "api_key": (get(PARAM % "api_key") or "").strip(),
            "model": (get(PARAM % "model") or d["model"]).strip(),
            # Empty parameter = do not send effort (for a model that does not take it).
            "effort": (get(PARAM % "effort", d["effort"]) or "").strip(),
            "batch_size": logic.to_int(get(PARAM % "batch_size"), d["batch_size"], 1, 100),
            "max_batches": logic.to_int(get(PARAM % "max_batches"), d["max_batches"], 1, 200),
            "max_attempts": logic.to_int(get(PARAM % "max_attempts"), d["max_attempts"], 1, 20),
            "scope": (get(PARAM % "scope") or d["scope"]).strip().lower(),
            "fallbacks": logic.to_bool(get(PARAM % "fallbacks"), d["fallbacks"]),
        }

    @api.model
    def _name_latin_trigger(self):
        """Ask the scheduled action to run soon (a row in ir_cron_trigger, nothing else:
        no API call inside the caller's transaction). Never raises."""
        try:
            cron = self.env.ref("wayakit_name_latin.ir_cron_name_latin",
                                raise_if_not_found=False)
            if cron and cron.active:
                cron.sudo()._trigger()
        except Exception:  # noqa: BLE001 - a trigger must never break the caller
            _logger.warning("wayakit_name_latin: could not trigger the scheduled action",
                            exc_info=True)

    # ------------------------------------------------------------------ candidates
    @api.model
    def _name_latin_companies(self):
        """Companies of the Salla backends (KSA). Empty -> nothing to do."""
        if "salla.backend" not in self.env:
            return self.env["res.company"]
        return self.env["salla.backend"].sudo().with_context(
            active_test=False).search([]).company_id

    @api.model
    def _name_latin_candidate_ids(self, conf, companies, skip_ids, limit):
        """Ids of active contacts with an Arabic name, no Latin name, not typed by hand,
        under the attempt limit, of a Salla company (or no company), newest first.

        scope "salla" (default): only Salla buyers, i.e. a salla_customer_id, or the
        customer / delivery address of a Salla order (origin ilike "Salla", the same test
        salla_connector uses). scope "all": every such contact of those companies."""
        self.env.flush_all()
        has_salla_id = "salla_customer_id" in self._fields
        salla_only = conf["scope"] != "all"
        query = """
            SELECT p.id FROM res_partner p
             WHERE p.active
               AND p.name ~ %(arabic)s
               AND (p.name_latin IS NULL OR p.name_latin = '')
               AND NOT COALESCE(p.name_latin_manual, FALSE)
               AND COALESCE(p.name_latin_attempts, 0) < %(max_attempts)s
               AND p.id != ALL(%(skip)s)
               AND (p.company_id IS NULL OR p.company_id = ANY(%(companies)s))
        """
        if salla_only:
            query += """
               AND ({salla_id} EXISTS (
                    SELECT 1 FROM sale_order so
                     WHERE so.company_id = ANY(%(companies)s)
                       AND so.origin ILIKE '%%Salla%%'
                       AND (so.partner_id = p.id OR so.partner_shipping_id = p.id)))
            """.format(salla_id="COALESCE(p.salla_customer_id, '') != '' OR"
                       if has_salla_id else "")
        query += " ORDER BY p.id DESC LIMIT %(limit)s"
        self.env.cr.execute(query, {
            "arabic": logic.ARABIC_PG_CLASS, "max_attempts": conf["max_attempts"],
            "skip": list(skip_ids) or [0], "companies": companies.ids, "limit": limit,
        })
        return [row[0] for row in self.env.cr.fetchall()]

    # ------------------------------------------------------------------ API
    @api.model
    def _name_latin_call_api(self, client, conf, payload):
        """One Messages API request for `payload`. -> (text or "", reason or "").
        Raises the SDK's errors (handled by the cron)."""
        kwargs = {
            "model": conf["model"],
            "max_tokens": 16000,
            "system": logic.SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": logic.user_message(payload)}],
            "output_config": {"format": {"type": "json_schema",
                                         "schema": logic.OUTPUT_SCHEMA}},
        }
        if conf["effort"]:
            kwargs["output_config"]["effort"] = conf["effort"]
        if conf["fallbacks"]:
            response = client.beta.messages.create(
                betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
        else:
            response = client.messages.create(**kwargs)
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            return "", "refusal (%s)" % (getattr(details, "category", None) or "no category")
        if response.stop_reason == "max_tokens":
            return "", "max_tokens"
        text = "".join(b.text for b in response.content if b.type == "text")
        return text, ""

    @api.model
    def _cron_fill_name_latin(self):
        """Scheduled action: fill name_latin for Arabic-named Salla contacts in batches.

        Commits after each batch (outside tests). An API/network error stops the run
        without counting attempts (the contacts are retried next run); a refusal or an
        unusable answer counts one attempt for the names left without a Latin name.
        Logs ids and counts only, never names."""
        conf = self._name_latin_config()
        if not conf["api_key"]:
            _logger.warning("wayakit_name_latin: system parameter %s is empty, nothing done",
                            PARAM % "api_key")
            return
        try:
            import anthropic
        except ImportError:
            _logger.error("wayakit_name_latin: the Python package 'anthropic' is not "
                          "installed (requirements.txt), nothing done")
            return
        companies = self._name_latin_companies()
        if not companies:
            _logger.info("wayakit_name_latin: no Salla backend, nothing to do")
            return
        # No brotli: odoo.sh ships an old 'brotli' package whose Decompressor.process()
        # does not take the keyword httpx2 passes, so a br-compressed answer fails to
        # decode (APIConnectionError after HTTP 200). gzip works everywhere.
        client = anthropic.Anthropic(
            api_key=conf["api_key"], timeout=120.0, max_retries=2,
            default_headers={"Accept-Encoding": "gzip, deflate"})
        auto_commit = not getattr(threading.current_thread(), "testing", False)
        Partner = self.sudo().with_context(active_test=False)
        done_ids = set()
        counts = {"batches": 0, "filled": 0, "failed": 0}
        for _i in range(conf["max_batches"]):
            ids = self._name_latin_candidate_ids(conf, companies, done_ids,
                                                 conf["batch_size"])
            if not ids:
                break
            done_ids.update(ids)
            partners = Partner.browse(ids)
            payload, index = logic.build_batch(partners.mapped("name"))
            try:
                text, reason = self._name_latin_call_api(client, conf, payload)
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
                _logger.error("wayakit_name_latin: API key rejected (%s), stopping",
                              type(e).__name__)
                break
            except anthropic.BadRequestError as e:
                # Usually configuration: unknown model, effort the model does not take...
                _logger.error("wayakit_name_latin: request rejected (HTTP 400, model %s): "
                              "%s. Check the wayakit_name_latin.* system parameters.",
                              conf["model"], getattr(e, "message", "") or type(e).__name__)
                break
            except anthropic.RateLimitError:
                _logger.warning("wayakit_name_latin: rate limited, the rest waits for the "
                                "next run")
                break
            except anthropic.APIStatusError as e:
                _logger.warning("wayakit_name_latin: API error HTTP %s, stopping this run",
                                e.status_code)
                break
            except anthropic.APIConnectionError as e:
                _logger.warning("wayakit_name_latin: cannot reach the API (%s: %r), "
                                "stopping this run", type(e).__name__, e.__cause__)
                break
            results = logic.parse_response(text, index) if text else {}
            if reason:
                _logger.warning("wayakit_name_latin: batch of %s contacts not answered: %s",
                                len(partners), reason)
            # Someone may have typed a Latin name or changed the name meanwhile.
            partners.invalidate_recordset(["name", "name_latin", "name_latin_manual"])
            for partner in partners:
                if partner.name_latin or partner.name_latin_manual:
                    continue
                latin = results.get(logic.clean_name(partner.name))
                auto = partner.with_context(name_latin_auto=True)
                if latin:
                    auto.write({"name_latin": latin, "name_latin_attempts": 0})
                    counts["filled"] += 1
                else:
                    auto.write({"name_latin_attempts": partner.name_latin_attempts + 1})
                    counts["failed"] += 1
            counts["batches"] += 1
            if auto_commit:
                self.env.cr.commit()  # pylint: disable=invalid-commit
        _logger.info("wayakit_name_latin: %(batches)s batches, %(filled)s contacts filled, "
                     "%(failed)s without a usable answer", counts)
        return counts
