from odoo import api, models
from odoo.fields import Domain

COMMON = {"id", "display_name", "name", "company_id", "currency_id", "active"}

# Payment status, amount due and links to payments are left out on purpose:
# they change after the period and would reveal later events.
FIELDS = {
    "account.move": COMMON | {
        "ref", "date", "state", "move_type", "journal_id", "company_currency_id",
        "invoice_date", "invoice_date_due", "delivery_date", "partner_id", "commercial_partner_id",
        "invoice_partner_display_name", "invoice_origin", "payment_reference", "narration",
        "amount_untaxed", "amount_tax", "amount_total", "amount_untaxed_signed", "amount_tax_signed",
        "amount_total_signed", "amount_total_in_currency_signed",
        "line_ids", "attachment_ids", "create_uid", "create_date",
        "sequence_prefix", "sequence_number", "inalterable_hash", "secure_sequence_number",
        "invoice_pdf_report_file", "ubl_cii_xml_file",
    },
    "account.move.line": COMMON | {
        "move_id", "move_name", "parent_state", "move_type", "date", "invoice_date", "ref", "sequence",
        "journal_id", "account_id", "account_type", "account_code", "account_name", "company_currency_id",
        "partner_id", "debit", "credit", "balance", "amount_currency", "display_type",
        "quantity", "price_unit", "discount", "price_subtotal", "price_total", "date_maturity",
        "tax_ids", "tax_line_id", "tax_base_amount", "create_uid", "create_date",
    },
    "account.account": COMMON | {
        "code", "code_store", "placeholder_code", "company_ids", "account_type", "internal_group",
        "company_currency_id", "description",
    },
    "account.journal": COMMON | {"code", "type", "sequence"},
    "account.tax": COMMON | {"description", "amount", "amount_type", "type_tax_use", "sequence"},
}
# Contact fields first defined in these modules are plain contact data. Balances, totals
# and counters come from other modules.
PARTNER_MODULES = {"base", "mail", "web", "bus", "phone_validation", "base_geolocalize"}

VIEWS = {
    "account.move": {"list": "view_auditor_move_list", "form": "view_auditor_move_form",
                     "search": "view_auditor_move_search"},
    "account.move.line": {"list": "view_auditor_line_list", "form": "view_auditor_line_form",
                          "search": "view_auditor_line_search", "pivot": "view_auditor_line_pivot"},
}


class Base(models.AbstractModel):
    _inherit = "base"

    def _has_field_access(self, field, operation):
        if self._name in FIELDS and not self.env.su and self.env["auditor.access"]._is_auditor():
            return operation == "read" and field.name in FIELDS[self._name]
        return super()._has_field_access(field, operation)

    @api.model
    def _search(self, domain, *args, **kwargs):
        if not self.env.su and self.env["auditor.access"]._is_auditor():
            self._check_auditor_domain(domain)
        return super()._search(domain, *args, **kwargs)

    @api.model
    def _check_auditor_domain(self, domain):
        """Refuse searches on hidden fields, also through linked records.

        Odoo does not check access on computed fields with their own search
        method. Searching "credit > 100" again and again would reveal the
        exact balance of a customer.
        """
        for condition in Domain(domain).iter_conditions():
            model = self
            for name in condition.field_expr.split("."):
                field = model._fields.get(name)
                if field is None:
                    break
                model._check_field_access(field, "read")
                if not field.relational:
                    break
                model = self.env[field.comodel_name]
            if "any" in condition.operator and isinstance(condition.value, (Domain, list, tuple)):
                model._check_auditor_domain(condition.value)

    @api.model
    def get_view(self, view_id=None, view_type="form", **options):
        if self._name in VIEWS and self.env["auditor.access"]._is_auditor():
            # Odoo's own views need fields an auditor cannot read
            xmlid = VIEWS[self._name].get(view_type)
            view_id = self.env.ref("auditor_period_access." + xmlid).id if xmlid else view_id
        return super().get_view(view_id, view_type, **options)


class AccountMove(models.Model):
    _inherit = "account.move"

    @api.model
    def _get_thread_with_access(self, thread_id, *, mode="read", **kwargs):
        if self.env["auditor.access"]._is_auditor():
            return self.browse()
        return super()._get_thread_with_access(thread_id, mode=mode, **kwargs)


class AccountAccount(models.Model):
    _inherit = "account.account"

    def _compute_display_name(self):
        super()._compute_display_name()
        # Odoo shows account codes only to its own accounting groups.
        # Linked names are read with sudo, so look at the user, not at sudo.
        if self.env.uid and self.env["auditor.access"]._get_scope() is not None:
            for account in self:
                account.display_name = " ".join(filter(None, [account.code, account.name]))


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _has_field_access(self, field, operation):
        if not self.env.su and self.env["auditor.access"]._is_auditor() \
                and (field._modules or ("base",))[0] not in PARTNER_MODULES:
            return False
        return super()._has_field_access(field, operation)


class ResUsers(models.Model):
    _inherit = "res.users"

    def _has_field_access(self, field, operation):
        # Users inherit every contact field, including the balances
        if field.inherited and not self.env.su and self.env["auditor.access"]._is_auditor() \
                and not self.env["res.partner"]._has_field_access(field.related_field, "read"):
            return False
        return super()._has_field_access(field, operation)
