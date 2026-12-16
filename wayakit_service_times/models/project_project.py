from odoo import fields, models


class ProjectProject(models.Model):
    _inherit = "project.project"

    wk_track_service_times = fields.Boolean(
        string="Track Travel / Work / Waiting Time",
        help="Each timesheet line of this project's tasks must say whether it is travel, "
             "work or waiting time.",
    )
    wk_service_employee_id = fields.Many2one(
        "hr.employee",
        string="Service Employee",
        domain="[('company_id', 'in', (company_id, False))]",
        help="Proposed on new timesheet lines of this project instead of the employee of the "
             "logged-in user (for shared logins). It can still be changed on each line.",
    )
