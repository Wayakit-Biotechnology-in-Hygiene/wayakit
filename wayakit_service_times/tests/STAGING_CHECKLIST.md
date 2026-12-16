# wayakit_service_times — staging checklist (odoo.sh)

Staging = mainTest code + a copy of the prod DB. Company: **KSA** (id 1).
Field Service projects: 13 "KAUST Curtains and Furniture Cleaning (FS)", 20 "KAUST Car Wash Service",
21 "KAUST B2B Curtain Care". Fahim = employee 22 "MD Fahim Hossen" (no Odoo user).
Shared login to test with: the one Fahim confirms ("Operations KSA", uid 6, is linked to employee 3).

## A. Install
1. Apps → Update Apps List → install **Wayakit Service Times**. No errors.
2. Field Service → Reporting → **Service Times** is there (pivot, empty).

## B. Project settings
1. Field Service → Configuration → Projects → "KAUST Car Wash Service" → section **Service Times**:
   tick **Track Travel / Work / Waiting Time**; **Service Employee** = MD Fahim Hossen. Save.
2. A project without the tick: the timesheet lines of its tasks show no Time Type column.

## C. Logging time on a task (as the shared login)
1. Log in as the shared login. Open a car wash task (or create one: customer any, project 20).
2. Tab **Timesheets**: the "Service Times" box shows Travel / Work / Waiting = 00:00.
3. Add a line: Employee is **MD Fahim Hossen** without touching it (not the login's own employee).
   Time Type is required: try to save empty → blocked.
4. Add 3 lines: Travel 00:20, Work 01:00, Waiting 00:10. Save.
5. Box shows Travel 00:20, Work 01:00, Waiting 00:10. Changing a line's type or hours updates it.
6. Change the Employee on one line to another employee: saved with that employee.

## D. Timer (phone and desktop)
1. Same task → **Start** → wait 1–2 min → **Stop**.
2. "Confirm Time Spent" dialog shows **Time Type** (Travel / Work / Waiting) and **Employee** (Fahim).
   Time Type is required.
3. Pick Travel → Save: new line with type Travel, employee Fahim; Travel total goes up.
4. Timer on a task of a project WITHOUT the tick: dialog has no Time Type / Employee; line created
   with the login's own employee as before.
5. Phone (Field Service app in the browser): timesheet lines show the Time Type badge.

## E. Report
1. Field Service → Reporting → Service Times: rows = project, columns = Travel / Work / Waiting.
2. Filters Travel / Work / Waiting / **No Time Type**, group by Time Type, Employee, Task, Customer.
3. Old lines (before install) appear under "None" (no type). Nothing else changes for them.
4. Field Service → task list → optional columns Travel Time / Work Time / Waiting Time with totals;
   export to Excel works.

## F. Nothing else changed
1. Timesheets app (grid, list) on other projects: works as before, Time Type column only optional.
2. Mark as done on an FSM task with timesheets: works as before.

## Prod (by hand, Mafer, after staging OK)
- Install the module; tick the option and set Service Employee = MD Fahim Hossen on projects 13, 20, 21.
- If the shared login cannot pick another employee on a line, give it "Timesheets: All timesheets".

## Result 2026-12-16 (staging maintest-44027223, build 92d3f3f, as admin uid 2)
- A OK (installed, no errors). B OK (project 20 ticked, Service Employee = Fahim).
- C OK as data: lines default to Fahim (login's own employee is 1), Time Type required (save blocked),
  Travel 0:20 / Work 1:00 / Waiting 0:10 totals right, employee change kept. **Bug**: the "Service Times"
  box was laid out badly (`col="3"` with plain fields) → fixed in 17.0.1.0.1 (three inner groups,
  checked in staging by editing the view).
- D OK: dialog asks Time Type (required) + Employee = Fahim; Travel line created, total updated.
- E OK: pivot project × Travel/Waiting/Work/None (149 old lines under None), filters, group by,
  optional totals columns in the FSM list.
- F OK: unticked project → login's own employee, no Time Type, as before.
- Not done: logging in as the shared login itself. Fahim uses "Production" = login
  `production@wayakit.com` = user "Operations KSA" (uid 6, employee 3); it already has
  "Timesheets / Approver", so it can log time for Fahim. Phone view not checked.
