from odoo import api, fields, models

from .service_times_logic import TIME_TYPES, pick_service_employee


class AccountAnalyticLine(models.Model):
    _inherit = "account.analytic.line"

    wk_time_type = fields.Selection(TIME_TYPES, string="Time Type", index=True)
    wk_track_service_times = fields.Boolean(
        related="project_id.wk_track_service_times", string="Track Service Times")

    @api.model
    def default_get(self, field_list):
        result = super().default_get(field_list)
        if "employee_id" not in field_list:
            return result
        project = self._wk_default_project(result)
        if not project:
            return result
        employee_id = pick_service_employee(
            self.env.context.get("default_employee_id"),
            project.wk_track_service_times,
            project.wk_service_employee_id.id,
            result.get("employee_id"),
        )
        if employee_id:
            result["employee_id"] = employee_id
        return result

    def _wk_default_project(self, result):
        project_id = result.get("project_id") or self.env.context.get("default_project_id")
        if not project_id:
            task_id = result.get("task_id") or self.env.context.get("default_task_id")
            if task_id:
                return self.env["project.task"].browse(task_id).exists().project_id
            return self.env["project.project"]
        return self.env["project.project"].browse(project_id).exists()
