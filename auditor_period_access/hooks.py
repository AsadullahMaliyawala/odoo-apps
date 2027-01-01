def uninstall_hook(env):
    """Never hand full access back by accident: archive the auditor logins."""
    users = env["auditor.access"].with_context(active_test=False).search([]).user_id
    users.write({"active": False})
