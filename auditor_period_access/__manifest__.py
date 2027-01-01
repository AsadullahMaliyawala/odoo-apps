{
    "name": "Auditor Period Access",
    "version": "19.0.1.0.1",
    "category": "Accounting/Accounting",
    "summary": "Give an auditor read-only access to one accounting period, and nothing else",
    "author": "Asadullah Maliyawala",
    "license": "LGPL-3",
    "depends": ["account"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/auditor_access_views.xml",
        "views/auditor_app_views.xml",
    ],
    "images": ["static/description/banner.png"],
    "uninstall_hook": "uninstall_hook",
    "application": True,
    "installable": True,
}
