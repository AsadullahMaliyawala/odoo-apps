from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import AuditorCommon


@tagged("post_install", "-at_install")
class TestAuditorAccess(AuditorCommon):

    def setUp(self):
        super().setUp()
        self.env.flush_all()
        self.env.invalidate_all()
        self.Move = self.env["account.move"].with_user(self.auditor)
        self.Line = self.env["account.move.line"].with_user(self.auditor)

    def _visible(self):
        return self.Move.search([("id", "in", self.all_invoices.ids)])

    def assertDenied(self, func):
        with mute_logger("odoo.addons.base.models.ir_rule", "odoo.addons.base.models.ir_model", "odoo.models"), \
                self.assertRaises(AccessError):
            func()

    # -- the period --------------------------------------------------------

    def test_period_edges(self):
        self.assertEqual(self._visible(), self.inv_first + self.inv_last)
        for move in self.inv_before + self.inv_after + self.inv_draft:
            self.assertDenied(lambda: move.with_user(self.auditor).read(["name"]))
            self.assertDenied(lambda: move.line_ids.with_user(self.auditor).read(["debit"]))

    def test_totals_match_database(self):
        self.env.cr.execute(
            "SELECT count(*), sum(debit) FROM account_move_line WHERE parent_state = 'posted'"
            " AND date BETWEEN '2025-01-01' AND '2025-12-31' AND company_id = %s", [self.env.company.id])
        expected = self.env.cr.fetchone()
        self.assertEqual(self.Line._read_group([], [], ["__count", "debit:sum"])[0], expected)

    def test_drafts_option(self):
        self.access.include_unposted = True
        self.assertIn(self.inv_draft, self._visible())

    def test_extra_groups_do_not_widen(self):
        """Normal date rules fail here, because Odoo joins group rules with OR."""
        for group in ("account.group_account_manager", "account.group_account_user"):
            self.auditor.group_ids += self.env.ref(group)
        self.env.registry.clear_cache()
        self.test_period_edges()
        self.assertDenied(lambda: self.Move.browse(self.inv_first.id).write({"ref": "x"}))
        self.assertDenied(lambda: self.env["account.payment"].with_user(self.auditor).search([]))
        self.assertDenied(lambda: self.env["account.invoice.report"].with_user(self.auditor).search([]))

    def test_other_company(self):
        other = self.setup_other_company()["company"]
        self.auditor.company_ids += other
        move = self.env["account.move"].with_company(other).create({"move_type": "entry", "date": "2025-05-05"})
        self.access.include_unposted = True
        self.assertFalse(self.Move.with_context(
            allowed_company_ids=[self.env.company.id, other.id]).search([("id", "=", move.id)]))

    # -- the end date ------------------------------------------------------

    def test_expiry_revoke_restore(self):
        self.assertTrue(self._visible())
        self.access.valid_until = fields.Date.subtract(fields.Date.today(), days=1)
        self.assertEqual(self.access.state, "expired")
        self.assertFalse(self._visible())
        with self.assertRaises(UserError):
            self.env["auditor.balance"].with_user(self.auditor).action_open()
        self.access.valid_until = fields.Date.today()
        self.assertTrue(self._visible())
        self.access.action_revoke()
        self.assertEqual(self.access.state, "revoked")
        self.assertFalse(self._visible())
        self.access.action_restore()
        self.assertTrue(self._visible())

    def test_expiry_needs_no_cache_reset(self):
        """The day passes without any write, so a cached answer would leak."""
        self.assertTrue(self._visible())
        with self.mock_datetime_and_now(fields.Datetime.add(fields.Datetime.now(), days=10)) \
                if hasattr(self, "mock_datetime_and_now") else self._later():
            self.assertFalse(self._visible())

    def _later(self):
        from freezegun import freeze_time
        return freeze_time(fields.Date.add(fields.Date.today(), days=10))

    def test_deleted_access_stays_locked(self):
        self.access.unlink()
        self.assertFalse(self._visible())

    # -- leaks -------------------------------------------------------------

    def test_later_payment_is_hidden(self):
        move = self.Move.browse(self.inv_last.id)
        self.assertEqual(self.inv_last.amount_residual, 0)
        for field in ("payment_state", "amount_residual", "invoice_payments_widget",
                      "matched_payment_ids", "access_token", "message_ids"):
            self.assertDenied(lambda: move.read([field]))
        self.assertDenied(lambda: self.Move.search([("payment_state", "=", "paid")]))
        self.assertDenied(lambda: self.Move.search([], order="amount_residual"))
        self.assertDenied(lambda: self.Move._read_group([], ["payment_state"]))
        self.assertDenied(lambda: self.Line.search([("full_reconcile_id", "!=", False)]))
        self.assertDenied(lambda: move.export_data(["payment_state"]))
        self.assertEqual(move.export_data(["name"])["datas"], [[self.inv_last.name]])

    def test_partner_balance_is_hidden(self):
        partner = self.partner_x.with_user(self.auditor)
        self.assertEqual(partner.read(["name"])[0]["name"], "Audit Customer")
        for field in ("credit", "debit", "total_invoiced", "invoice_ids"):
            self.assertDenied(lambda: partner.read([field]))
        users = self.env["res.users"].with_user(self.auditor)
        self.assertDenied(lambda: users.browse(self.auditor.id).read(["credit"]))
        for model, domain in (
            (partner, [("credit", ">", 0)]),
            (partner, ["|", ("name", "=", "x"), "!", ("debit", "<", 5)]),
            (self.Move, [("partner_id.credit", ">", 0)]),
            (self.Move, [("partner_id", "any", [("credit", ">", 0)])]),
            (self.Line, [("move_id.payment_state", "=", "paid")]),
            (users, [("partner_id.credit", ">", 0)]),
            (users, [("credit", ">", 0)]),
        ):
            self.assertDenied(lambda: model.search(domain))
            self.assertDenied(lambda: model.search_count(domain))
            self.assertDenied(lambda: model._read_group(domain, [], ["__count"]))

    def test_journal_and_account_totals_are_hidden(self):
        journal = self.company_data["default_journal_sale"].with_user(self.auditor)
        self.assertDenied(lambda: journal.read(["kanban_dashboard"]))
        self.assertDenied(lambda: journal.read(["current_statement_balance"]))
        account = self.company_data["default_account_revenue"].with_user(self.auditor)
        self.assertDenied(lambda: account.read(["current_balance"]))
        self.assertDenied(lambda: account.read(["opening_balance"]))
        revenue = self.company_data["default_account_revenue"]
        for record in (account, account.sudo()):
            self.assertEqual(record.display_name, f"{revenue.code} {revenue.name}")
        self.assertEqual(self.env["kpi.provider"].with_user(self.auditor).get_account_kpi_summary(), [])

    def test_attachments_and_messages(self):
        Att = self.env["ir.attachment"]
        seen, hidden = (
            Att.create({"name": "a.txt", "raw": b"x", "res_model": "account.move", "res_id": move.id})
            for move in (self.inv_first, self.inv_after))
        self.env.invalidate_all()
        self.assertEqual(Att.with_user(self.auditor).search([("id", "in", (seen + hidden).ids)]), seen)
        self.assertDenied(lambda: hidden.with_user(self.auditor).read(["raw"]))
        message = self.inv_first.message_post(body="Paid in February")
        self.assertFalse(self.env["mail.message"].with_user(self.auditor).search([("id", "=", message.id)]))
        self.assertDenied(lambda: message.with_user(self.auditor).read(["body"]))

    def test_contact_notes_and_documents_are_hidden(self):
        partner = self.partner_x
        for record in (partner, self.access):
            note = record.message_post(body="Internal remark")
            self.assertDenied(lambda: note.with_user(self.auditor).read(["body"]))
        contract = self.env["ir.attachment"].create(
            {"name": "contract.pdf", "raw": b"x", "res_model": "res.partner", "res_id": partner.id})
        self.env.invalidate_all()
        Att = self.env["ir.attachment"].with_user(self.auditor)
        self.assertFalse(Att.search([("id", "=", contract.id)]))
        self.assertDenied(lambda: Att.browse(contract.id).read(["raw"]))
        # Images of contacts still load
        partner.image_1920 = b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        self.assertTrue(partner.with_user(self.auditor).read(["image_128"])[0]["image_128"])

    def test_reports_and_writes(self):
        report = self.env["ir.actions.report"].with_user(self.auditor)
        self.assertDenied(lambda: report._render("account.account_invoices", self.inv_last.ids))
        self.assertDenied(lambda: self.Move.create({"move_type": "entry"}))
        self.assertDenied(lambda: self.Move.browse(self.inv_first.id).unlink())
        self.assertDenied(lambda: self.Move.browse(self.inv_first.id).button_draft())
        self.assertDenied(lambda: self.partner_x.with_user(self.auditor).write({"name": "x"}))
        self.assertDenied(lambda: self.access.with_user(self.auditor).write({"date_to": "2030-01-01"}))

    def test_views_load(self):
        for model in ("account.move", "account.move.line", "auditor.access", "auditor.balance"):
            Model = self.env[model].with_user(self.auditor)
            for view_type in ("list", "form", "search"):
                arch = Model.get_view(None, view_type)["arch"]
                self.assertNotIn("payment_state", arch)

    def _spec(self, Model, node):
        """The fields a view asks the server for, as the browser sends them."""
        spec = {}
        for child in node:
            if child.tag == "field":
                name = child.get("name")
                if child.getparent().tag == "groupby":
                    continue
                field = Model._fields[name]
                spec[name] = {}
                if field.type in ("one2many", "many2many"):
                    sub = child.find("list")
                    Comodel = Model.env[field.comodel_name]
                    spec[name] = {"fields": self._spec(Comodel, sub) if sub is not None else {"display_name": {}}}
                elif field.type == "many2one":
                    spec[name] = {"fields": {"display_name": {}}}
            else:
                spec.update(self._spec(Model, child))
        return spec

    def test_screens_load_like_in_browser(self):
        env = self.env(user=self.auditor)
        menu_action = env.ref("auditor_period_access.menu_auditor_balance").sudo().action
        self.assertEqual(env["ir.actions.server"].browse(menu_action.id).run()["res_model"], "auditor.balance")
        self.env["ir.attachment"].create({
            "name": "a.txt", "raw": b"x", "res_model": "account.move", "res_id": self.inv_first.id})
        for xmlid in ("entries", "items", "balance", "my_access"):
            action = env["ir.actions.act_window"]._for_xml_id(f"auditor_period_access.action_auditor_{xmlid}")
            Model = env[action["res_model"]]
            views = [(vid, vtype) for vid, vtype in action["views"]]
            result = Model.get_views(views + [(action["search_view_id"] and action["search_view_id"][0], "search")],
                                     {"load_filters": True, "toolbar": True})
            for vtype in ("list", "form"):
                if vtype not in result["views"]:
                    continue
                spec = self._spec(Model, etree.fromstring(result["views"][vtype]["arch"]))
                env.invalidate_all()
                data = Model.web_search_read([], spec)
                self.assertTrue(data["length"], (xmlid, vtype))
                Model.browse(data["records"][0]["id"]).web_read(spec)
        for groupby in ("account_id", "journal_id", "partner_id", "date:month"):
            self.assertTrue(self.Line.web_read_group([], [groupby], ["debit:sum", "credit:sum"])["groups"])
        row = env["auditor.balance"].search([("account_id", "!=", False)], limit=1)
        self.assertTrue(self.Line.search_count(row.action_view_items()["domain"]))

    # -- balances ----------------------------------------------------------

    def _balances(self):
        self.env["auditor.balance"].with_user(self.auditor).action_open()
        return self.env["auditor.balance"].with_user(self.auditor).search([])

    def test_balances(self):
        self._invoice("2023-03-03", 1000)
        rows = self._balances()
        for field in ("opening", "closing"):
            self.assertAlmostEqual(sum(rows.mapped(field)), 0, msg=field)
        receivable = rows.filtered(lambda r: r.account_id == self.company_data["default_account_receivable"])
        self.assertRecordValues(receivable, [{"opening": 1050, "debit": 300, "credit": 0, "closing": 1350}])
        revenue = rows.filtered(lambda r: r.account_id == self.company_data["default_account_revenue"])
        self.assertRecordValues(revenue, [{"opening": 0, "debit": 0, "credit": 300, "closing": -300}])
        undistributed = rows.filtered(lambda r: not r.account_id)
        self.assertRecordValues(undistributed, [{"opening": -1050, "closing": -1050}])

    def test_balances_without_opening(self):
        self.access.show_opening = False
        rows = self._balances()
        self.assertTrue(rows)
        self.assertEqual(set(rows.mapped("opening")), {0.0})

    # -- setup mistakes ----------------------------------------------------

    def test_wrong_users_refused(self):
        admin = self.env.ref("base.user_admin")
        portal = self.env["res.users"].create({
            "name": "P", "login": "p_test", "group_ids": [Command.set(self.env.ref("base.group_portal").ids)]})
        for user in (admin, portal):
            with self.assertRaises(ValidationError):
                self.env["auditor.access"].create({
                    "user_id": user.id, "date_from": "2025-01-01", "date_to": "2025-12-31"})
        with self.assertRaises(ValidationError):
            self.access.date_to = "2024-01-01"

    def test_normal_users_unaffected(self):
        user = self.env["res.users"].create({
            "name": "Acc", "login": "acc_test", "company_ids": [Command.set(self.env.company.ids)],
            "company_id": self.env.company.id,
            "group_ids": [Command.set(self.env.ref("account.group_account_user").ids)]})
        moves = self.env["account.move"].with_user(user).search([("id", "in", self.all_invoices.ids)])
        self.assertEqual(moves, self.all_invoices.sorted(lambda m: moves.ids.index(m.id)))
        self.assertEqual(moves.browse(self.inv_last.id).read(["amount_residual"])[0]["amount_residual"], 0)
        self.assertEqual(self.partner_x.with_user(user).credit, self.partner_x.credit)
