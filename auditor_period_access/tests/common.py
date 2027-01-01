from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class AuditorCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner_x = cls.env["res.partner"].create({"name": "Audit Customer"})
        cls.inv_before = cls._invoice("2024-12-31", 50)
        cls.inv_first = cls._invoice("2025-01-01", 100)
        cls.inv_last = cls._invoice("2025-12-31", 200)
        cls.inv_after = cls._invoice("2026-01-01", 400)
        cls.inv_draft = cls._invoice("2025-06-15", 800, post=False)
        # Paid after the period: must not be visible
        cls.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=cls.inv_last.ids,
        ).create({"payment_date": "2026-02-10"})._create_payments()
        cls.auditor = cls.env["res.users"].create({
            "name": "Aud Itor", "login": "auditor_test", "password": "auditor_test",
            "company_id": cls.env.company.id, "company_ids": [Command.set(cls.env.company.ids)],
            "group_ids": [Command.set(cls.env.ref("base.group_user").ids)],
        })
        cls.access = cls.env["auditor.access"].create({
            "user_id": cls.auditor.id, "date_from": "2025-01-01", "date_to": "2025-12-31",
            "valid_until": fields.Date.add(fields.Date.today(), days=5),
            "company_ids": [Command.set(cls.env.company.ids)],
        })
        cls.all_invoices = (
            cls.inv_before + cls.inv_first + cls.inv_last + cls.inv_after + cls.inv_draft)

    @classmethod
    def _invoice(cls, date, amount, post=True):
        move = cls.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": cls.partner_x.id,
            "invoice_date": date, "date": date,
            "invoice_line_ids": [Command.create({
                "name": "Work", "price_unit": amount, "tax_ids": [Command.clear()],
                "account_id": cls.company_data["default_account_revenue"].id,
            })],
        })
        if post:
            move.action_post()
        return move
