# -*- coding: utf-8 -*-
"""Pure logic of wayakit_service_times (no Odoo import, tested standalone).

Time types of a service: travel to the customer, real work, waiting on site.
"""

TIME_TYPES = [
    ("travel", "Travel"),
    ("work", "Work"),
    ("waiting", "Waiting"),
]

TIME_TYPE_KEYS = tuple(key for key, _label in TIME_TYPES)


def totals_by_type(lines):
    """Sum hours per time type.

    ``lines`` is an iterable of ``(time_type, hours)``. Lines with no type or an
    unknown type are not counted in any total (they stay visible in the report
    as "None"). Returns ``{"travel": h, "work": h, "waiting": h}``.
    """
    totals = {key: 0.0 for key in TIME_TYPE_KEYS}
    for time_type, hours in lines:
        if time_type in totals:
            totals[time_type] += hours or 0.0
    return totals


def pick_service_employee(context_employee_id, tracked, service_employee_id, user_employee_id):
    """Employee to propose on a new timesheet line.

    An explicit ``default_employee_id`` in the context always wins. On a project
    that tracks service times and has a Service Employee, that employee is
    proposed (shared login case). Otherwise the user's own employee.
    """
    if context_employee_id:
        return context_employee_id
    if tracked and service_employee_id:
        return service_employee_id
    return user_employee_id
