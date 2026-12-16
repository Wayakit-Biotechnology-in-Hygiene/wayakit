from odoo import api, fields, models

from .service_times_logic import totals_by_type


class ProjectTask(models.Model):
    _inherit = "project.task"

    wk_track_service_times = fields.Boolean(
        related="project_id.wk_track_service_times", string="Track Service Times")
    wk_travel_hours = fields.Float(
        "Travel Time", compute="_compute_wk_service_times", store=True, compute_sudo=True)
    wk_work_hours = fields.Float(
        "Work Time", compute="_compute_wk_service_times", store=True, compute_sudo=True)
    wk_waiting_hours = fields.Float(
        "Waiting Time", compute="_compute_wk_service_times", store=True, compute_sudo=True)

    @api.depends("timesheet_ids.unit_amount", "timesheet_ids.wk_time_type")
    def _compute_wk_service_times(self):
        for task in self:
            totals = totals_by_type(
                (line.wk_time_type, line.unit_amount) for line in task.timesheet_ids)
            task.wk_travel_hours = totals["travel"]
            task.wk_work_hours = totals["work"]
            task.wk_waiting_hours = totals["waiting"]
