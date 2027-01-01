from collections import namedtuple
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

Scope = namedtuple("Scope", "date_from date_to valid_until company_ids unposted opening")


class AuditorAccess(models.Model):
    _name = "auditor.access"
    _description = "Auditor Access"
    _inherit = ["mail.thread"]
    _order = "valid_until desc, id desc"
    _rec_name = "user_id"

    user_id = fields.Many2one(
        "res.users", string="Auditor", required=True, index=True, ondelete="cascade", tracking=True,
        domain=[("share", "=", False)],
        help="Use a separate login for the auditor. This user loses access to every other app.",
    )
    date_from = fields.Date("Period Start", required=True, tracking=True)
    date_to = fields.Date("Period End", required=True, tracking=True)
    valid_until = fields.Date(
        "Access Ends On", required=True, tracking=True,
        default=lambda self: fields.Date.context_today(self) + timedelta(days=30),
        help="Last day on which the auditor can see the data.",
    )
    company_ids = fields.Many2many(
        "res.company", string="Companies", required=True, default=lambda self: self.env.company,
    )
    include_unposted = fields.Boolean("Include Draft and Cancelled Entries", tracking=True)
    show_opening = fields.Boolean(
        "Show Opening Balances", default=True, tracking=True,
        help="Shows one opening total per account. Entries from before the period stay hidden.",
    )
    active = fields.Boolean(default=True, tracking=True)
    note = fields.Text("Internal Note", groups="base.group_erp_manager")
    state = fields.Selection(
        [("active", "Active"), ("expired", "Expired"), ("revoked", "Revoked")],
        string="Status", compute="_compute_state",
    )
    login_date = fields.Datetime(related="user_id.login_date", string="Last Login")

    _user_uniq = models.Constraint("UNIQUE(user_id)", "This user already has an auditor access. Edit the existing one.")

    @api.depends("active", "valid_until")
    def _compute_state(self):
        today = fields.Date.context_today(self)
        for access in self:
            if not access.active:
                access.state = "revoked"
            elif access.valid_until and access.valid_until < today:
                access.state = "expired"
            else:
                access.state = "active"

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for access in self:
            if access.date_from > access.date_to:
                raise ValidationError(_("The period start must be before the period end."))

    @api.constrains("user_id", "company_ids")
    def _check_user(self):
        for access in self:
            user = access.user_id
            if user.share:
                raise ValidationError(_("The auditor must be an internal user."))
            if user == self.env.user or user.has_group("base.group_erp_manager"):
                raise ValidationError(_(
                    "%s is an administrator. Create a separate login for the auditor.", user.name))
            if access.company_ids - user.company_ids:
                raise ValidationError(_(
                    "%(user)s is not allowed in: %(companies)s. Add the companies on the user first.",
                    user=user.name, companies=", ".join((access.company_ids - user.company_ids).mapped("name"))))

    # -- who is an auditor, and what may they see ---------------------------

    @api.model
    @api.ormcache("self.env.uid")
    def _get_scope(self):
        """None: not an auditor. False: auditor whose access was revoked.
        Otherwise the Scope. Expiry is checked by the caller, as it changes
        without any write."""
        self.env.cr.execute("SELECT id FROM auditor_access WHERE user_id = %s", [self.env.uid])
        row = self.env.cr.fetchone()
        if not row:
            return False if self.env.user.has_group("auditor_period_access.group_auditor") else None
        access = self.sudo().browse(row[0])
        if not access.active:
            return False
        return Scope(
            access.date_from, access.date_to, access.valid_until,
            tuple(access.company_ids.ids), access.include_unposted, access.show_opening,
        )

    @api.model
    def _is_auditor(self):
        return bool(self.env.uid) and not self.env.su and self._get_scope() is not None

    @api.model
    def _get_valid_scope(self):
        """The scope if it is usable today, else None."""
        scope = self._get_scope()
        return scope if scope and scope.valid_until >= fields.Date.today() else None

    # -- keep the user's group and the caches in line -----------------------

    def _sync_group(self):
        group = self.env.ref("auditor_period_access.group_auditor")
        missing = self.user_id.filtered(lambda u: group not in u.group_ids)
        if missing:
            missing.sudo().write({"group_ids": [(4, group.id)]})
        self._clear_scope_cache()

    def _clear_scope_cache(self):
        self.env.flush_all()
        self.env.transaction.invalidate_access_cache()
        self.env.transaction.invalidate_ormcache()

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_group()
        return records

    def write(self, vals):
        if "user_id" in vals and any(a.user_id.id != vals["user_id"] for a in self):
            raise ValidationError(_("Create a new access instead of changing the auditor."))
        res = super().write(vals)
        self._sync_group()
        return res

    def unlink(self):
        # The group stays on the user, so they remain locked out until an
        # administrator removes it on purpose.
        res = super().unlink()
        self._clear_scope_cache()
        return res

    def action_revoke(self):
        self.write({"active": False})

    def action_restore(self):
        self.write({"active": True})
