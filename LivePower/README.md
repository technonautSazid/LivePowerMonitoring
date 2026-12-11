# Live Power Monitoring System

A Django-based utility operations platform for managing Palli Bidyut Samiti (PBS) organizational hierarchies, role-based access, employee postings, and future power-network monitoring workflows.

## Implemented Capabilities
- **Accounts & Role Access (`accounts`)**: Custom `User` model with 7 roles, sequential immutable Employee/User IDs (`SA`, `AD`, `EE`, `LM`, `CS`, `EC`, `MT`), public registration requests, and System Administrator review/approval workflow.
- **Organization & Network Hierarchy (`core`)**: `PBSOrganization` → `Headquarters` → `AreaOffice` → `Substation` → `Feeder` with generated immutable hierarchy codes and cascading creation forms.
- **Employee Assignments & Posting History (`core`)**: AGM, DGM, GM, and Electrical Engineer Area Office assignments with filters, conflict detection and signed confirmation, transfers, unassignments, and chronological posting history.
- **Database Management (`core`)**: Restricted, allowlisted model discovery and record management portal for System Administrators and superusers.
- **Upcoming Modules (Placeholder Scaffolding)**: `monitoring`, `faults`, `complaints`, `billing`, `reports`, and `notifications`.

## Local Setup

Requires Python 3.12+ (tested on Python 3.14.4 with Django 6.1.3).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 manage.py migrate
python3 manage.py runserver
```

Default local settings use `DJANGO_DEBUG=True`, `TIME_ZONE=Asia/Dhaka`, SQLite (`db.sqlite3`), and the console email backend.

## Verification

```bash
python3 manage.py check
python3 manage.py makemigrations --check --dry-run
python3 manage.py test
```

## Production Deployment

Never run with `DJANGO_DEBUG=True` or the local development secret key in production. Configure environment variables as documented in `.env.example`, then run:

```bash
python3 manage.py check --deploy
python3 manage.py migrate
python3 manage.py collectstatic --noinput
```

To generate a strong `DJANGO_SECRET_KEY`:

```bash
python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```
