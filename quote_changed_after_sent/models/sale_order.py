from markupsafe import Markup

from odoo import api, fields, models
from odoo.tools import float_compare, format_amount, format_date, formatLang

ORDER_FIELDS = ("validity_date", "commitment_date", "payment_term_id")


class SaleOrder(models.Model):
    _inherit = "sale.order"

    sent_version = fields.Json(
        string="Version the Customer Has", copy=False, readonly=True, groups="base.group_user"
    )
    sent_version_date = fields.Datetime(
        string="Customer Version From", copy=False, readonly=True, groups="base.group_user"
    )
    sent_version_state = fields.Selection(
        [("same", "As Sent"), ("changed", "Changed After Sent")],
        string="Customer Version",
        compute="_compute_sent_version_state",
        store=True,
        groups="base.group_user",
        help="Compares this document with the version that was last sent to the customer.",
    )
    sent_version_changes = fields.Html(
        string="Changes After Sending", compute="_compute_sent_version_changes", groups="base.group_user"
    )

    # ---------------------------------------------------------------- snapshot
    def _sent_version_lines(self):
        """Down payments and re-invoiced costs are added by Odoo, they are not part of the offer."""
        self.ensure_one()
        return self.order_line.filtered(lambda line: not line.is_downpayment and not line.is_expense)

    def _current_version(self):
        """What the customer can read on the document, as plain values."""
        self.ensure_one()
        lines = {}
        for line in self._sent_version_lines():
            lines[str(line.id)] = {
                "type": line.display_type or "",
                "product": line.product_id.id or 0,
                "title": line.product_id.display_name or (line.name or "").split("\n")[0],
                "name": line.name or "",
                "qty": line.product_uom_qty,
                "uom": line.product_uom_id.id or 0,
                "uom_name": line.product_uom_id.name or "",
                "price": line.price_unit,
                "discount": line.discount,
                "taxes": sorted(line.tax_ids.ids),
                "tax_names": ", ".join(line.tax_ids.mapped("name")),
            }
        return {
            "currency": self.currency_id.id,
            "total": self.amount_total,
            "validity_date": fields.Date.to_string(self.validity_date) or "",
            "commitment_date": fields.Datetime.to_string(self.commitment_date) or "",
            "payment_term_id": self.payment_term_id.id or 0,
            "payment_term_name": self.payment_term_id.name or "",
            "lines": lines,
        }

    def _keep_sent_version(self):
        """Remember the present content as the version the customer has."""
        self.order_line.flush_recordset()
        for order in self.sudo():
            order.write({"sent_version": order._current_version(), "sent_version_date": fields.Datetime.now()})

    # -------------------------------------------------------------- comparison
    def _sent_version_differences(self):
        """List of (subject, what, customer has, now). Empty when nothing changed or never sent."""
        self.ensure_one()
        old = self.sent_version
        if not old:
            return []
        new = self._current_version()
        currency = self.currency_id
        old_currency = self.env["res.currency"].browse(old["currency"]).exists() or currency
        differs = lambda a, b: float_compare(a, b, precision_digits=6) != 0
        number = lambda value: formatLang(self.env, value, digits=2).rstrip("0").rstrip(".,") if value % 1 else str(int(value))
        quantity = lambda line: f"{number(line['qty'])} {line['uom_name']}".strip()
        title = lambda line: (line["title"] or self.env._("Line without text"))[:90]
        # Odoo 20 leaves the description empty when it is only the name of the product
        text = lambda line: (line["name"] if line["title"] in line["name"] else f"{line['title']} {line['name']}".strip())[:200]

        result = []
        for key, line in new["lines"].items():
            before = old["lines"].get(key)
            if not before:
                value = "" if line["type"] else f"{quantity(line)} × {format_amount(self.env, line['price'], currency)}"
                result.append((title(line), self.env._("Added"), "", value or self.env._("Text")))
                continue
            subject = title(line)
            if before["name"] != line["name"] or before["product"] != line["product"]:
                result.append((subject, self.env._("Description"), text(before), text(line)))
            if line["type"]:
                continue
            if differs(before["qty"], line["qty"]) or before["uom"] != line["uom"]:
                result.append((subject, self.env._("Quantity"), quantity(before), quantity(line)))
            if differs(before["price"], line["price"]) or old["currency"] != new["currency"]:
                result.append((
                    subject, self.env._("Unit Price"),
                    format_amount(self.env, before["price"], old_currency), format_amount(self.env, line["price"], currency),
                ))
            if differs(before["discount"], line["discount"]):
                result.append((subject, self.env._("Discount"), f"{number(before['discount'])} %", f"{number(line['discount'])} %"))
            if before["taxes"] != line["taxes"]:
                result.append((subject, self.env._("Taxes"), before["tax_names"], line["tax_names"]))
        for key, line in old["lines"].items():
            if key not in new["lines"]:
                value = "" if line["type"] else f"{quantity(line)} × {format_amount(self.env, line['price'], old_currency)}"
                result.append((title(line), self.env._("Removed"), value or self.env._("Text"), ""))
        for name in ORDER_FIELDS:
            if old[name] == new[name]:
                continue
            if name == "payment_term_id":
                before, now = old["payment_term_name"], new["payment_term_name"]
            else:
                show = lambda value: format_date(self.env, fields.Date.to_date(value[:10])) if value else ""
                before, now = show(old[name]), show(new[name])
            result.append((self.env._("Whole document"), self._fields[name]._description_string(self.env), before, now))
        if result and differs(old["total"], new["total"]):
            result.append((
                self.env._("Total"), "", format_amount(self.env, old["total"], old_currency), format_amount(self.env, new["total"], currency),
            ))
        return result

    @api.depends(
        "sent_version", "currency_id", "validity_date", "commitment_date", "payment_term_id",
        "order_line.product_id", "order_line.name", "order_line.product_uom_qty", "order_line.product_uom_id",
        "order_line.price_unit", "order_line.discount", "order_line.tax_ids",
    )
    def _compute_sent_version_state(self):
        for order in self:
            if not order.sent_version:
                order.sent_version_state = False
            else:
                order.sent_version_state = "changed" if order._sent_version_differences() else "same"

    @api.depends("sent_version_state")
    def _compute_sent_version_changes(self):
        for order in self:
            order.sent_version_changes = order._sent_version_table() if order.sent_version_state == "changed" else False

    def _sent_version_table(self):
        head = Markup("<tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th></tr>") % (
            self.env._("Line"), self.env._("What"), self.env._("Customer Has"), self.env._("Now"))
        rows = Markup("").join(
            Markup("<tr><td>%s</td><td>%s</td><td>%s</td><td><b>%s</b></td></tr>") % row
            for row in self._sent_version_differences()
        )
        return Markup('<table class="table table-sm mb-0"><thead>%s</thead><tbody>%s</tbody></table>') % (head, rows)

    # -------------------------------------------- moments the customer gets it
    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        if self.env.context.get("mark_so_as_sent"):
            self._keep_sent_version()
        return message

    def write(self, vals):
        result = super().write(vals)
        # "Mark as Sent", or the customer signed the version that is online
        if vals.get("state") == "sent" or vals.get("signature"):
            self._keep_sent_version()
        return result

    def _send_order_notification_mail(self, mail_template, allow_deferred_sending=True):
        result = super()._send_order_notification_mail(mail_template, allow_deferred_sending)
        waiting = allow_deferred_sending and self.pending_email_template_id
        if mail_template and mail_template.sudo().report_template_ids and not waiting:
            self._keep_sent_version()
        return result

    def action_sent_version_known(self):
        """The customer was told in another way, for example on the phone."""
        for order in self.filtered(lambda o: o.sent_version_state == "changed"):
            order.message_post(body=Markup("<p>%s</p>%s") % (
                self.env._("The customer knows about these changes:"), order._sent_version_table()))
            order._keep_sent_version()


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def _orders_customer_edits(self):
        """A customer who changes optional products online knows the new version already."""
        if not self.env.user.share:
            return self.env["sale.order"]
        return self.order_id.sudo().filtered(lambda order: order.sent_version_state == "same")

    @api.model_create_multi
    def create(self, vals_list):
        orders = self.env["sale.order"]
        if self.env.user.share:
            orders = self.env["sale.order"].sudo().browse(
                {vals["order_id"] for vals in vals_list if vals.get("order_id")}
            ).filtered(lambda order: order.sent_version_state == "same")
        lines = super().create(vals_list)
        orders._keep_sent_version()
        return lines

    def write(self, vals):
        orders = self._orders_customer_edits()
        result = super().write(vals)
        orders._keep_sent_version()
        return result

    def unlink(self):
        orders = self._orders_customer_edits()
        result = super().unlink()
        orders._keep_sent_version()
        return result
