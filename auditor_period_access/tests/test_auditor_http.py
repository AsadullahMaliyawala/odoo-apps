import json

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from .common import AuditorCommon


@tagged("post_install", "-at_install")
class TestAuditorHttp(AuditorCommon, HttpCase):

    def test_urls(self):
        for move in self.inv_last + self.inv_after:
            move._portal_ensure_token()
        self.authenticate("auditor_test", "auditor_test")
        with mute_logger("odoo.http", "odoo.addons.base.models.ir_rule", "odoo.addons.base.models.ir_model"):
            for url in (
                f"/my/invoices/{self.inv_last.id}",
                f"/my/invoices/{self.inv_after.id}?access_token={self.inv_after.access_token}",
                f"/report/html/account.report_invoice/{self.inv_last.id}",
                f"/report/pdf/account.report_invoice/{self.inv_after.id}",
                f"/account/download_invoice_documents/{self.inv_after.id}/pdf",
            ):
                res = self.url_open(url)
                body = res.text
                self.assertNotIn(self.inv_after.name, body, url)
                self.assertNotIn("02/10/2026", body, url)
                self.assertFalse(res.content.startswith(b"%PDF"), url)
            messages = self.url_open(
                "/mail/thread/messages", headers={"Content-Type": "application/json"},
                data=json.dumps({"params": {"thread_model": "account.move", "thread_id": self.inv_last.id}})).json()
        found = self.env["mail.message"].browse(messages.get("result", {}).get("messages") or [])
        self.assertFalse(set(found.mapped("model")) - {False, "discuss.channel"})

    def test_menus(self):
        self.authenticate("auditor_test", "auditor_test")
        menus = self.env["ir.ui.menu"].with_user(self.auditor).load_menus(False)
        roots = [menus[i]["name"] for i in menus["root"]["children"]]
        self.assertEqual(roots, ["Audit"])
