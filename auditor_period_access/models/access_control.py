"""The lock itself.

Odoo joins group rules with OR, so a date rule on a group stops working as soon
as the user gets another accounting group. The limits below are therefore added
on top of all groups, and everything that is not listed is refused.
"""
from odoo import _, api, models, tools
from odoo.exceptions import AccessError
from odoo.fields import Domain

# What an auditor may read. Anything else, including models added by other
# apps, is refused even if a group grants it.
READ_MODELS = frozenset({
    "account.move", "account.move.line", "account.account", "account.journal", "account.tax",
    "auditor.access", "auditor.balance",
    "res.users", "res.partner", "res.company", "res.currency", "res.currency.rate", "res.country", "res.country.state",
    "res.country.group", "res.lang", "res.groups", "res.groups.privilege", "res.partner.category",
    "decimal.precision",
})
# Needed for the web client itself: login, menus, search filters, exports, chat
READ_PREFIXES = ("ir.", "bus.", "mail.", "discuss.", "web", "res.users.", "res.device", "calendar.")
WRITE_MODELS = frozenset({"ir.filters", "ir.exports", "ir.exports.line", "res.device"})
WRITE_PREFIXES = ("bus.", "mail.", "discuss.", "web", "res.users.", "calendar.")

NO_REPORTS = "Printing is not available to auditors. Use the attached documents or export the list."


class IrModelAccess(models.Model):
    _inherit = "ir.model.access"

    @api.model
    def _get_allowed_models(self, mode="read"):
        if self.env["auditor.access"]._is_auditor():
            return self._get_auditor_models(mode)
        return super()._get_allowed_models(mode)

    @api.model
    @tools.ormcache("self.env.uid", "mode")
    def _get_auditor_models(self, mode):
        names, prefixes = (
            (READ_MODELS, READ_PREFIXES) if mode == "read" else (WRITE_MODELS, WRITE_PREFIXES))
        return frozenset(
            model for model in super()._get_allowed_models(mode)
            if model in names or model.startswith(prefixes)
        )


class IrRule(models.Model):
    _inherit = "ir.rule"

    def _compute_domain(self, model_name, mode="read"):
        domain = super()._compute_domain(model_name, mode)
        Access = self.env["auditor.access"]
        if model_name not in (
            "account.move", "account.move.line", "mail.message", "mail.activity", "ir.attachment",
        ) or not Access._is_auditor():
            return domain
        # Notes and activities on entries tell what happened after the period,
        # and those on contacts are internal. Only the chat stays open.
        if model_name == "mail.message":
            return domain & Domain("model", "in", [False, "discuss.channel"])
        if model_name == "mail.activity":
            return domain & Domain("res_model", "=", False)
        if model_name == "ir.attachment":
            # Documents of entries (checked against the period by Odoo itself),
            # chat files, and technical files such as images and assets
            return domain & (
                Domain("res_model", "in", [False, "account.move", "discuss.channel", "mail.compose.message"])
                | Domain("res_model", "=like", "ir.%")
                | Domain("res_field", "!=", False)
            )
        scope = Access._get_valid_scope()
        if not scope:
            return Domain.FALSE
        limit = (
            Domain("date", ">=", scope.date_from)
            & Domain("date", "<=", scope.date_to)
            & Domain("company_id", "in", list(scope.company_ids))
        )
        if not scope.unposted:
            limit &= Domain("state" if model_name == "account.move" else "parent_state", "=", "posted")
        return domain & limit


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    # Invoice reports print payments made after the period.

    def _check_not_auditor(self):
        if self.env["auditor.access"]._is_auditor():
            raise AccessError(_(NO_REPORTS))

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        self._check_not_auditor()
        return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)

    def _render_qweb_html(self, report_ref, docids, data=None):
        self._check_not_auditor()
        return super()._render_qweb_html(report_ref, docids, data=data)

    def _render_qweb_text(self, report_ref, docids, data=None):
        self._check_not_auditor()
        return super()._render_qweb_text(report_ref, docids, data=data)


class IrActionsActions(models.Model):
    _inherit = "ir.actions.actions"

    @api.model
    def get_bindings(self, model_name):
        if self.env["auditor.access"]._is_auditor():
            return {}
        return super().get_bindings(model_name)


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    def _load_menus_blacklist(self):
        if self.env["auditor.access"]._is_auditor():
            # No super(): other apps read their own records here, which an
            # auditor may not do, and their menus are hidden anyway.
            root = self.env.ref("auditor_period_access.menu_auditor_root")
            Menu = self.sudo()
            return (Menu.search([]) - Menu.search([("id", "child_of", root.id)])).ids
        return super()._load_menus_blacklist()


class KpiProvider(models.AbstractModel):
    _inherit = "kpi.provider"

    @api.model
    def get_account_kpi_summary(self):
        if self.env["auditor.access"]._is_auditor():
            return []
        return super().get_account_kpi_summary()
