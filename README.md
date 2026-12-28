# Gym & Fitness Manager

Memberships, front desk, classes, personal training, packages, offers and trainer commission for gyms and studios, inside
Odoo. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise. Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_gym` into your addons folder, restart Odoo, update the apps list and install **Gym & Fitness Manager**.
Invoicing and Inventory are installed with it. Set up a chart of accounts before you take money.
The user *Administrator* gets the role *Gym Manager*; give roles to others in their user form.

## Set up

1. **Settings > Branches.** Opening hours, time zone, rooms, house rules.
2. **Front Desk.** On an empty database, *Load Starter List* adds plans, sessions, classes and exercises. Set prices and taxes.
3. **Team > Staff.** Skills, grade, weekly hours, and an Odoo user if the person should see their own day.
4. **Settings > Pay Plans.** Terms, commission, pay per class, monthly steps. Choose the plan and salary on each person.
5. **Classes > Weekly Timetable.** The app plans the coming weeks from it every night.
6. **Plans and Offers.** Packages, top-up plans and offers.

## How it works

- **Front desk.** Scan a card or type a name. The card says if the person may come in, or why not and what to do.
- **Join or renew.** Choose the plan; dates, price and joining fee are filled in. The bill opens for payment.
- **Classes.** A place is paid by the plan, then a package, then a bill. Full classes have a waiting list.
- **Personal training.** The app lists times when somebody with the right skill is free. *Finish* uses up a package session.
- **Bill.** *Finish* posts an Odoo invoice with the same lines and totals, and matches the payments.
- **Pay.** Finished bills, sessions and classes create earnings. A statement adds salary, steps and targets, and takes off
  advances. *Confirm* posts a journal entry.

## Rules worth knowing

| Subject | Rule |
|---|---|
| Double booking | Refused by the server for trainers, rooms and members, across classes and personal sessions |
| Renewing early | The new membership starts the day after the current one ends |
| Freeze | Adds the frozen days at the end, and moves memberships already sold after it |
| Change plan | Unused days are worth their share of the price paid. What the new plan does not need becomes extra days |
| Cancelling | Managers only. The refund is a credit note, paid out or kept as credit, after what is still owed |
| Late payment | Entry stops after the days set on the branch, if you use this |
| Late cancellation | A class session stays used. A manager can forgive it |
| Visit cards | A second entry on the same day is not counted again |
| Member rate and offer | The better one counts, unless the offer may be added |
| Paid credit | A customer advance in your accounts. It never expires and can be refunded |
| Commission | The most exact rule wins. A refund takes back the same share |
| Reopen a bill | Only after its invoice was cancelled or credited |

## Who can do what

| | Trainer | Reception | Manager |
|---|---|---|---|
| Sessions and classes | their own | all | all |
| Members, health, goals, workouts | members they train | all | all |
| Entry, memberships, bills, credit | no | yes | yes |
| Discount | no | up to the limit of the branch | any |
| Plans, prices, offers | no | read | yes |
| Pay | their own earnings and statements | no | yes |
| Cancel memberships, refund credit, reopen bills | no | no | yes |

## Limits to know about

- No member login, online booking, online payment or automatic charge. Staff do this in the app.
- The app does not open gates or turnstiles and does not read biometric devices.
- WhatsApp opens a chat with the text filled in; somebody presses send. Email reminders are sent by Odoo.
- No tax rate is built in. Ask your accountant about tax on advances and gift cards.
- Membership and package income is booked when it is sold, not month by month.
- Pay statements do not work out PF, ESI, income tax or other deductions. Add them as lines, or use a payroll app.
- Health notes are visible to trainers of the member. Ask the member before you store them.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests need no demo data.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Gym & Fitness > Updates & Alerts*. The daily
report contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts
for this app and an alert contact if you entered one. Never members, health notes, bookings, staff, prices or amounts.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
