# Salihi Dental Website

A responsive Arabic clinic website built with Flask, HTML, CSS, JavaScript, and SQLite.
It includes a photo carousel, appointment requests, and a password-protected management page.

## Run locally on Windows

Open this folder in VS Code, then run these commands in the integrated PowerShell terminal:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SALIHI_ADMIN_PASSWORD = "Replace-With-A-Strong-Password"
$env:FLASK_SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
python app.py
```

Open `http://127.0.0.1:5000` in your browser. The administration page is at
`http://127.0.0.1:5000/admin/login`.

The database is created automatically at `instance/salihi_dental.sqlite3`.
Appointment requests are requests only; staff should contact the visitor to confirm
availability. The form intentionally does not collect medical history or symptoms.

## Before deploying

- Set a unique, long `SALIHI_ADMIN_PASSWORD` and a persistent random `FLASK_SECRET_KEY`.
- Set `COOKIE_SECURE=true` when serving the site over HTTPS.
- Use a production WSGI server; do not enable Flask debug mode in production.
- Protect and back up the `instance` database file, and agree with the clinic on
  handling and retention of visitor contact details.

The clinic can update opening-hours text and review appointment requests from the
administration page. Hours are not assumed and initially tell visitors to call.
