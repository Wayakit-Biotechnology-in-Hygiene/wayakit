{
    "name": "Wayakit Service Times",
    "summary": "Field Service (KSA): each timesheet line on a service task gets a Time Type "
               "(Travel / Work / Waiting); totals per task and a Service Times report. "
               "Projects can set a Service Employee so time logged from a shared login "
               "goes to the right person.",
    "category": "Services/Field Service",
    "version": "17.0.1.0.0",
    "author": "Wayakit",
    "website": "https://wayakit.com",
    "license": "LGPL-3",
    "depends": ["industry_fsm", "hr_timesheet", "timesheet_grid"],
    "data": [
        "views/project_project_views.xml",
        "views/project_task_views.xml",
        "views/account_analytic_line_views.xml",
        "wizard/project_task_create_timesheet_views.xml",
    ],
    "application": False,
    "installable": True,
}
