from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestChangedAfterSent(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, mail_notify_force_send=False))
        cls.customer = cls.env["res.partner"].create({"name": "Testhaus", "email": "customer@example.com"})
        cls.seller = new_test_user(cls.env, "quote_seller", groups="sales_team.group_sale_salesman")
        cls.chair, cls.desk = cls.env["product.product"].create([
            {"name": "Chair", "type": "consu", "list_price": 100.0, "taxes_id": [Command.clear()]},
            {"name": "Desk", "type": "consu", "list_price": 400.0, "taxes_id": [Command.clear()]},
        ])

    def quote(self, **values):
        return self.env["sale.order"].with_user(self.seller).create({
            "partner_id": self.customer.id,
            "user_id": self.seller.id,
            "order_line": [
                Command.create({"product_id": self.chair.id, "product_uom_qty": 4}),
                Command.create({"product_id": self.desk.id, "product_uom_qty": 1}),
            ],
            **values,
        })

    def send(self, order):
        action = order.action_quotation_send()
        composer = self.env["mail.compose.message"].with_user(self.seller).with_context(**action["context"]).create({})
        composer._action_send_mail()
        self.env.flush_all()

    def what(self, order):
        return [row[1] for row in order._sent_version_differences()]

    def test_not_sent_is_not_flagged(self):
        order = self.quote()
        order.order_line[0].price_unit = 90
        self.assertFalse(order.sent_version_state)
        self.assertFalse(order.sent_version_changes)

    def test_send_by_email_then_change(self):
        order = self.quote()
        self.send(order)
        self.assertEqual(order.state, "sent")
        self.assertEqual(order.sent_version_state, "same")
        order.order_line[0].write({"price_unit": 80, "product_uom_qty": 6})
        self.assertEqual(order.sent_version_state, "changed")
        self.assertEqual(self.what(order), ["Quantity", "Unit Price", ""])
        total = order._sent_version_differences()[-1]
        self.assertIn("800", total[2])
        self.assertEqual(order.amount_total, 880)
        self.assertIn("880", total[3])

    def test_total_row_only_when_different(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].price_unit = 110
        self.assertEqual(order._sent_version_differences()[-1][0], "Total")
        order.order_line[0].price_unit = 100
        self.assertEqual(order.sent_version_state, "same", "Back to the old value is no change")

    def test_add_remove_and_dates(self):
        order = self.quote()
        order.action_quotation_sent()
        order.write({
            "validity_date": date(2031, 5, 1),
            "order_line": [
                Command.delete(order.order_line[1].id),
                Command.create({"product_id": self.desk.id, "product_uom_qty": 2, "price_unit": 350}),
                Command.create({"display_type": "line_note", "name": "Delivery on Monday"}),
            ],
        })
        self.assertEqual(sorted(self.what(order)), sorted(["Added", "Added", "Removed", "Expiration", ""]))

    def test_discount_tax_description(self):
        tax = self.env["account.tax"].create({"name": "Test 10", "amount": 10, "type_tax_use": "sale"})
        order = self.quote()
        order.action_quotation_sent()
        order.sudo().order_line[0].write({"discount": 7.5, "tax_ids": [Command.set(tax.ids)], "name": "Chair, blue"})
        self.assertEqual(self.what(order), ["Description", "Discount", "Taxes", ""])
        self.assertIn("7.5 %", [row[3] for row in order._sent_version_differences()])

    def test_lines_have_a_readable_title(self):
        order = self.quote()
        order.action_quotation_sent()
        chair, desk = order.order_line
        chair.price_unit = 90
        desk.unlink()
        self.assertEqual([row[0] for row in order._sent_version_differences()], ["Chair", "Desk", "Total"])

    def test_other_product_on_the_same_line(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].write({"product_id": self.desk.id, "price_unit": 100, "product_uom_qty": 4})
        row = next(row for row in order._sent_version_differences() if row[1] == "Description")
        self.assertIn("Chair", row[2])
        self.assertIn("Desk", row[3])

    def test_send_again_resets(self):
        order = self.quote()
        self.send(order)
        order.order_line[0].price_unit = 75
        self.assertEqual(order.sent_version_state, "changed")
        self.send(order)
        self.assertEqual(order.sent_version_state, "same")

    def test_customer_knows(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].price_unit = 75
        order.action_sent_version_known()
        self.assertEqual(order.sent_version_state, "same")
        self.assertIn("Unit Price", order.message_ids[0].body)

    def test_text_is_escaped(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].name = "<script>alert(1)</script>"
        self.assertNotIn("<script>", order.sent_version_changes)

    def test_confirmation_email_is_a_new_version(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].price_unit = 75
        order.with_context(send_email=True).action_confirm()
        order._send_order_notification_mail(order._get_confirmation_template(), False)
        self.assertEqual(order.sent_version_state, "same")
        order.order_line[0].product_uom_qty = 9
        self.assertEqual(order.sent_version_state, "changed", "Also after confirmation")

    def test_confirm_without_email_stays_flagged(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].price_unit = 75
        order.action_confirm()
        self.assertEqual(order.sent_version_state, "changed")

    def test_waiting_email_does_not_count(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].price_unit = 75
        cron = self.env.ref("sale.send_pending_emails_cron")
        cron.sudo().active = True
        self.set_async()
        order._send_order_notification_mail(order._get_confirmation_template())
        self.assertTrue(order.pending_email_template_id)
        self.assertEqual(order.sent_version_state, "changed")

    def set_async(self):
        self.env["ir.config_parameter"].sudo().set_param("sale.async_emails", "True")

    def test_down_payment_is_ignored(self):
        order = self.quote()
        order.action_quotation_sent()
        order.action_confirm()
        self.env["sale.advance.payment.inv"].with_context(active_ids=order.ids, active_model="sale.order").create({
            "advance_payment_method": "percentage", "amount": 20, "sale_order_ids": [Command.set(order.ids)],
        }).create_invoices()
        self.assertTrue(order.order_line.filtered("is_downpayment"))
        self.assertEqual(order.sent_version_state, "same")

    def test_change_by_customer_online(self):
        portal = new_test_user(self.env, "quote_portal", groups="base.group_portal")
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[1].with_user(portal).sudo().write({"product_uom_qty": 3})
        self.assertEqual(order.sent_version_state, "same")
        order.order_line[0].price_unit = 75
        order.order_line[1].with_user(portal).sudo().write({"product_uom_qty": 4})
        self.assertEqual(order.sent_version_state, "changed", "The seller's change stays visible")

    def test_online_signature(self):
        order = self.quote()
        order.action_quotation_sent()
        order.order_line[0].price_unit = 75
        order.sudo().write({
            "signed_by": "Customer", "signed_on": "2031-01-01 10:00:00",
            "signature": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
        })
        self.assertEqual(order.sent_version_state, "same")

    def test_copy_starts_empty(self):
        order = self.quote()
        order.action_quotation_sent()
        self.assertFalse(order.copy().sent_version_state)

    def test_hidden_from_portal_and_public(self):
        portal = new_test_user(self.env, "quote_portal2", groups="base.group_portal")
        order = self.quote()
        order.action_quotation_sent()
        order.message_subscribe(portal.partner_id.ids)
        with self.assertRaises(AccessError):
            order.with_user(portal).read(["sent_version"])

    def test_form_and_filter(self):
        order = self.quote()
        order.action_quotation_sent()
        with Form(order) as form:
            with form.order_line.edit(0) as line:
                line.price_unit = 60
        found = self.env["sale.order"].search([("sent_version_state", "=", "changed")])
        self.assertIn(order, found)
