from odoo import api, fields, models

from ..models.service_times_logic import TIME_TYPES, pick_service_employee


class ProjectTaskCreateTimesheet(models.TransientModel):
    """Timer "Save time" dialog: ask the Time Type and show who the time is for."""
    _inherit = "project.task.create.timesheet"

    wk_track_service_times = fields.Boolean(related="task_id.project_id.wk_track_service_times")
    wk_time_type = fields.Selection(TIME_TYPES, string="Time Type")
    wk_employee_id = fields.Many2one(
        "hr.employee", string="Employee",
        domain="[('company_id', 'in', (False, company_id))]")
    company_id = fields.Many2one(related="task_id.company_id")

    @api.model
    def default_get(self, field_list):
        result = super().default_get(field_list)
        if "wk_employee_id" in field_list and not result.get("wk_employee_id"):
            task = self.env["project.task"].browse(
                result.get("task_id") or self.env.context.get("active_id")).exists()
            project = task.project_id
            user_employee = self.env["hr.employee"].search([
                ("user_id", "=", self.env.uid),
                ("company_id", "=", (task.company_id or self.env.company).id),
            ], limit=1)
            result["wk_employee_id"] = pick_service_employee(
                False, project.wk_track_service_times, project.wk_service_employee_id.id,
                user_employee.id) or False
        return result

    def save_timesheet(self):
        if not self.wk_track_service_times:
            return super().save_timesheet()
        ctx = {"default_wk_time_type": self.wk_time_type}
        if self.wk_employee_id:
            ctx["default_employee_id"] = self.wk_employee_id.id
        return super(ProjectTaskCreateTimesheet, self.with_context(**ctx)).save_timesheet()
