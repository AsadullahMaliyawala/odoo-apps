from odoo import _
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal


class AuditorPortal(CustomerPortal):

    def _document_check_access(self, model_name, document_id, access_token=None):
        # Portal pages run as superuser after this check and would show
        # payments made after the audited period.
        if request.env["auditor.access"]._is_auditor():
            raise AccessError(_("Portal pages are not available to auditors."))
        return super()._document_check_access(model_name, document_id, access_token=access_token)
