from odoo import _, api, fields, models
from odoo.exceptions import UserError


class AuditorBalance(models.TransientModel):
    _name = "auditor.balance"
    _description = "Account Balance for the Audited Period"
    _order = "company_id, code, id"

    company_id = fields.Many2one("res.company", readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    account_id = fields.Many2one("account.account", "Linked Account", readonly=True)
    code = fields.Char(readonly=True)
    name = fields.Char("Account", readonly=True)
    opening = fields.Monetary("Opening", readonly=True)
    debit = fields.Monetary(readonly=True)
    credit = fields.Monetary(readonly=True)
    closing = fields.Monetary("Closing", readonly=True)

    @api.model
    def _build(self, scope):
        """Create the rows for the current user, one per account and company."""
        Balance = self.sudo()
        Balance.search([("create_uid", "=", self.env.uid)]).unlink()
        Line = self.env["account.move.line"].sudo()
        states = [] if scope.unposted else [("parent_state", "=", "posted")]
        vals_list = []
        for company in self.env["res.company"].sudo().browse(scope.company_ids):
            base = [("company_id", "=", company.id), *states]

            def totals(domain):
                return {
                    account: (debit, credit, balance)
                    for account, debit, credit, balance in Line._read_group(
                        base + domain, ["account_id"], ["debit:sum", "credit:sum", "balance:sum"])
                    if account
                }

            period = totals([("date", ">=", scope.date_from), ("date", "<=", scope.date_to)])
            before, before_year = {}, {}
            if scope.opening:
                year_start = company.compute_fiscalyear_dates(scope.date_from)["date_from"]
                before = totals([("date", "<", scope.date_from)])
                before_year = totals([("date", "<", year_start)])

            undistributed = 0.0
            rows = []
            for account in (period.keys() | before.keys()):
                opening = before.get(account, (0, 0, 0))[2]
                if not account.include_initial_balance:
                    # Income and expenses restart each fiscal year
                    earlier = before_year.get(account, (0, 0, 0))[2]
                    undistributed += earlier
                    opening -= earlier
                debit, credit, balance = period.get(account, (0, 0, 0))
                if company.currency_id.is_zero(opening) and account not in period:
                    continue
                rows.append({
                    "company_id": company.id,
                    "account_id": account.id,
                    "code": account.with_company(company).code,
                    "name": account.name,
                    "opening": opening,
                    "debit": debit,
                    "credit": credit,
                    "closing": opening + balance,
                })
            if not company.currency_id.is_zero(undistributed):
                rows.append({
                    "company_id": company.id,
                    "name": _("Undistributed results of previous years"),
                    "opening": undistributed,
                    "closing": undistributed,
                })
            vals_list += rows
        return Balance.create(vals_list)

    @api.model
    def action_open(self):
        scope = self.env["auditor.access"]._get_valid_scope()
        if not scope:
            raise UserError(_("Your access has ended. Please contact the company."))
        self._build(scope)
        action = self.env["ir.actions.act_window"]._for_xml_id("auditor_period_access.action_auditor_balance")
        lang = self.env["res.lang"]._lang_get(self.env.user.lang or "en_US") or self.env["res.lang"].search([], limit=1)
        action["display_name"] = _(
            "Account Balances %(start)s to %(end)s",
            start=scope.date_from.strftime(lang.date_format), end=scope.date_to.strftime(lang.date_format))
        return action

    def action_view_items(self):
        self.ensure_one()
        if not self.account_id:
            return False  # the row with the results of previous years
        action = self.env["ir.actions.act_window"]._for_xml_id("auditor_period_access.action_auditor_items")
        action["domain"] = [("account_id", "=", self.account_id.id), ("company_id", "=", self.company_id.id)]
        action["display_name"] = " ".join(filter(None, [self.code, self.name]))
        return action
