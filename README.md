# RetailSense — Production Foundation

Initial target: Windows 10, one store / one terminal, offline-first.
Hardware: USB thermal receipt printer and USB HID barcode scanner.
Payments: Cash, UPI and Card.

## 1. Prerequisites

- Windows 10 (64-bit)
- Python 3.11 (64-bit)
- Git (recommended)
- USB barcode scanner configured in USB-HID / keyboard-wedge mode
- USB thermal printer with its Windows driver installed

A USB-HID barcode scanner normally types the barcode into the focused input field and sends Enter. The first release does not need a vendor-specific scanner SDK.

## 2. Create the environment (PowerShell)

Open PowerShell in this project directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python -m desktop.main
```

If PowerShell blocks activation for this session:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Alternative without activation:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m desktop.main
```

## 3. Current starter scope

This foundation provides:
- PySide6 desktop application shell
- SQLite database initialization
- Tenant and store identity in the local database
- Product, sale, sale-item, payment, inventory-movement, outbox and audit tables
- Database connection settings with foreign keys and WAL mode
- A basic health check and tests

It is a project foundation, not yet a complete POS. Product CRUD, checkout, tax rules, printer integration, barcode workflow and cloud synchronization are subsequent implementation tasks.

## 4. Data integrity rules

- Store money as integer minor units (paise), never floating-point values.
- Persist a completed sale, its line items, payments, inventory movements and outbox event in one SQLite transaction.
- Never delete a completed sale to correct it. Use a return, cancellation or adjustment workflow with an audit trail.
- Use a globally unique event ID and server-side idempotency for synchronization.
- Do not store card numbers, CVV, UPI PINs or other payment credentials. For the first release, record payment method and amount; actual digital payment collection should use a compliant payment provider / terminal.

## 5. Database location

By default the database is created at:

`%LOCALAPPDATA%\\RetailSense\\retailsense.db`

It is deliberately kept outside the source repository. Back it up before upgrades and never commit production database files.

## 6. Run tests

```powershell
python -m pytest
```

## 7. Next implementation milestone

Task 2: implement and test repository/service operations for product creation, product search, stock adjustment and inventory history. Then build the cashier workflow on top of those services.
